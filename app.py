import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from flask import Flask, send_from_directory
from flask_cors import CORS
from flask_apscheduler import APScheduler

import config
from config import FLASK_SECRET_KEY, FLASK_PORT
from models.db import init_db, get_session, User, Source, Episode, EpisodeStatus, SystemMetric, ScheduledRun
from pipeline import progress as prog
from pipeline import enrichment
from pipeline import m5_screen
from pipeline.run_estimate import _estimate_pipeline_duration
from sources.seed import DEFAULT_SOURCES
from routes.helpers import _pipeline_threads, _create_notification
from pipeline.progress import log

# ---- Blueprint imports ----

from routes.users import users_bp
from routes.mcp import mcp_bp
from routes.episodes import episodes_bp
from routes.pipeline import pipeline_bp
from routes.stories import stories_bp
from routes.ratings import ratings_bp
from routes.spotify import spotify_bp
from routes.sources import sources_bp
from routes.topics import topics_bp
from routes.insights import insights_bp
from routes.preferences import preferences_bp
from routes.system import system_bp
from routes.settings import settings_bp
from routes.entities import entities_bp
from routes.prompts import prompts_bp
from routes.feed import feed_bp
from routes.spend import spend_bp
from routes.tts import tts_bp

# ---- App setup ----

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.secret_key = FLASK_SECRET_KEY
CORS(app)

scheduler = APScheduler()

# ---- Register blueprints ----

app.register_blueprint(users_bp)
app.register_blueprint(episodes_bp)
app.register_blueprint(pipeline_bp)
app.register_blueprint(stories_bp)
app.register_blueprint(ratings_bp)
app.register_blueprint(spotify_bp)
app.register_blueprint(sources_bp)
app.register_blueprint(topics_bp)
app.register_blueprint(insights_bp)
app.register_blueprint(mcp_bp)
app.register_blueprint(preferences_bp)
app.register_blueprint(system_bp)
app.register_blueprint(settings_bp)
app.register_blueprint(entities_bp)
app.register_blueprint(prompts_bp)
app.register_blueprint(spend_bp)
app.register_blueprint(feed_bp)
app.register_blueprint(tts_bp)


def _clear_orphaned_optimization_runs():
    """A restart kills the optimizer thread mid-run without unwinding.

    The DB row would otherwise sit at status='running' forever, and its spend was
    never recorded because the accounting lives in a finally block that never ran.
    """
    from models.db import get_session, OptimizationRun
    session = get_session()
    try:
        orphans = session.query(OptimizationRun).filter(
            OptimizationRun.status == "running").all()
        for run in orphans:
            run.status = "failed"
            run.error_message = ("Interrupted by a restart; API spend for this run "
                                 "was not recorded")
            run.completed_at = datetime.now(timezone.utc)
        if orphans:
            session.commit()
            print(f"[startup] Marked {len(orphans)} interrupted optimization run(s) as failed")
    except Exception as e:
        print(f"[startup] Could not clear orphaned optimization runs: {e}")
    finally:
        session.close()


_clear_orphaned_optimization_runs()

# ---- Access control middleware ----

from flask import jsonify, request

REQUIRE_CF_ACCESS = os.getenv("REQUIRE_CF_ACCESS", "").lower() in ("true", "1", "yes")
PRIVATE_RANGES = [
    "127.", "10.", "192.168.", "172.16.", "172.17.", "172.18.", "172.19.",
    "172.20.", "172.21.", "172.22.", "172.23.", "172.24.", "172.25.",
    "172.26.", "172.27.", "172.28.", "172.29.", "172.30.", "172.31.",
    "::1", "fc", "fd",
]


def _is_private_ip(ip):
    if not ip:
        return False
    return any(ip.startswith(prefix) for prefix in PRIVATE_RANGES)


@app.before_request
def _check_access():
    """Basic access control: reject non-local, non-Cloudflare requests.

    When REQUIRE_CF_ACCESS=true, all requests must either:
    1. Come from a private/local IP (LAN access), OR
    2. Have a valid Cf-Access-Jwt-Assertion header (Cloudflare Access)

    This prevents accidental public exposure without requiring user auth.
    Local access has no privacy between users (any user can switch the dropdown).
    """
    if not REQUIRE_CF_ACCESS:
        return None
    remote = request.remote_addr or ""
    if _is_private_ip(remote):
        return None
    cf_jwt = request.headers.get("Cf-Access-Jwt-Assertion")
    if cf_jwt:
        return None
    return jsonify({"error": "Access denied. Use Cloudflare Access or connect from local network."}), 403


# ---- Frontend ----

@app.route("/")
def index():
    return send_from_directory("templates", "index.html")


# ---- DB seed ----

def seed_db():
    """Seed default sources. Additive: adds new sources from seed file on every
    startup without duplicating existing ones. Matches by URL (or name for
    sources without URLs like hackernews)."""
    session = get_session()
    try:
        existing_urls = {s.url for s in session.query(Source).all() if s.url}
        existing_names = {s.name for s in session.query(Source).all()}
        added = 0
        for src in DEFAULT_SOURCES:
            url = src.get("url")
            name = src["name"]
            if url and url in existing_urls:
                continue
            if not url and name in existing_names:
                continue
            if name in existing_names:
                continue
            session.add(Source(
                name=name,
                source_type=src["source_type"],
                url=url,
                topic=src["topic"],
                config=src.get("config", {}),
                enabled=True,
            ))
            added += 1
        if added:
            session.commit()
            log(f"[Seed] Added {added} new sources from seed file")
        else:
            session.commit()
    finally:
        session.close()


# ---- Scheduler ----

# run_id -> user_id for scheduler-launched pipelines. A run's thread lives
# in _pipeline_threads under ("sched", run_id); this map is how the gate
# knows which listener a live scheduled thread belongs to.
_sched_run_users = {}


from pipeline.progress import STALL_ALERT_MINUTES, stalled_minutes

STALL_REALERT_SECONDS = 1800
_stall_alerted = {}


def _generation_running():
    for key, t in list(_pipeline_threads.items()):
        if t.is_alive():
            return True
    return False


def _sched_key(run_id):
    return ("sched", run_id)


def _generation_blocking():
    """Is a live pipeline actually occupying the shared LLM?

    Runs serialise on the model, but a run sleeping in a freshness wait
    (the rounds-loop gap or the late-refresh hold) is not computing - the
    LLM is free and a pending run for the other listener may proceed.
    Measured 2026-10-06: a ~95min hold kept the other listener's run
    pending for hours with the model idle, landing the episode ~3h late.
    """
    from pipeline.run_holds import is_holding
    for key, t in list(_pipeline_threads.items()):
        if not t.is_alive():
            continue
        if (isinstance(key, tuple) and len(key) == 2
                and key[0] == "sched"
                and is_holding(_sched_run_users.get(key[1]))):
            continue  # scheduled run in an LLM-free wait - slot is free
        return True
    return False


def _finalize_run(run_id, status, error=None):
    """Update a ScheduledRun's status. Single place for all run completion."""
    try:
        s = get_session()
        r = s.get(ScheduledRun, run_id)
        if r:
            r.status = status
            r.finished_at = datetime.now(timezone.utc)
            if error:
                r.error_message = str(error)[:500]
            s.commit()
        uid = r.user_id if r else None
        s.close()
        _sched_run_users.pop(run_id, None)
        if uid is not None:
            # A crashed run may have exited mid-hold; release the gate.
            from pipeline.run_holds import release
            release(uid)
    except Exception as e:
        log(f"[Scheduler] Failed to update run {run_id}: {e}")


def _deadline_for_run(run_id, uid):
    """The listener's desired-by time as a UTC datetime, or None.

    `scheduled_for` is "YYYY-MM-DD HH:MM" in the USER's timezone - it is the
    time the episode is wanted, not the time the run starts. Reading it as UTC
    would move every deadline by four or five hours, which is exactly the class
    of error that turned a normal recording into a diagnosis of nightly data
    loss, so the zone is made explicit here.
    """
    from zoneinfo import ZoneInfo
    s = get_session()
    try:
        run = s.get(ScheduledRun, run_id)
        user = s.get(User, uid)
        if not run or not run.scheduled_for:
            return None
        tz = ZoneInfo(getattr(user, "timezone", None) or "America/New_York")
        naive = datetime.strptime(run.scheduled_for, "%Y-%m-%d %H:%M")
        own = naive.replace(tzinfo=tz).astimezone(timezone.utc)

        # RUNS ARE SERIALISED, so spending this listener's slack delays the
        # next one. That is not hypothetical: 3 of 18 runs to 2026-09-15 were
        # already late, all afternoon, EP413 by 164 minutes. A freshness
        # feature that pushes an already-late episode later is a regression.
        #
        # So the effective deadline is the earlier of this listener's own
        # desired-by and the latest moment that still leaves the NEXT listener
        # enough time to run.
        limit = own
        for other in s.query(User).all():
            if other.id == uid:
                continue
            sched = other.schedule
            if isinstance(sched, str):
                sched = json.loads(sched) if sched else []
            otz = ZoneInfo(getattr(other, "timezone", None) or "America/New_York")
            for idx, slot in enumerate(sched or []):
                if not slot.get("enabled", True):
                    continue
                # Reserve room using THIS slot's own history, not a blend of
                # morning and afternoon.
                est = _estimate_pipeline_duration(other.id, sequence=idx)
                want = naive.replace(hour=slot["hour"], minute=slot["minute"])
                want = want.replace(tzinfo=otz).astimezone(timezone.utc)
                if want <= own:
                    continue           # already served, or ours comes later
                must_finish_by = want - timedelta(minutes=est)
                if must_finish_by < limit:
                    limit = must_finish_by
        if limit < own:
            log(f"[Scheduler] Run {run_id} deadline pulled in from "
                f"{own:%H:%M}Z to {limit:%H:%M}Z to leave room for the next listener")
        return limit
    except Exception as e:
        log(f"[Scheduler] Could not derive deadline for run {run_id}: {e}")
        return None
    finally:
        s.close()


def _run_job(run_id, uid, edate, voice, name):
    """Execute pipeline for a scheduled run. Guarantees status update on exit."""
    from pipeline.orchestrator import run_daily_pipeline
    try:
        deadline = _deadline_for_run(run_id, uid)
        log(f"[Pipeline] Starting for user {name} (run {run_id}, date {edate}, "
            f"desired by {deadline.isoformat() if deadline else 'n/a'})")
        result = run_daily_pipeline(uid, edate, voice=voice, deadline=deadline)
        status = "completed" if result.get("status") in ("ok", "partial") else "failed"
        error = result.get("error")
        if error:
            log(f"[Pipeline] User {name} finished with error: {error}")
        else:
            log(f"[Pipeline] User {name} completed successfully")
        _finalize_run(run_id, status, error)
    except BaseException as e:
        import traceback
        log(f"[Pipeline] FAILED for user {name}: {type(e).__name__}: {e}")
        traceback.print_exc()
        _finalize_run(run_id, "failed", f"{type(e).__name__}: {e}")


def _check_schedules():
    """DB-backed scheduler with desired-by timing.

    Schedule slots represent when the episode should be READY (desired-by),
    not when generation starts. The scheduler calculates start time by
    subtracting estimated pipeline duration from the desired-by time.
    """
    from zoneinfo import ZoneInfo

    session = get_session()
    try:
        users = session.query(User).all()

        # Two passes. First compute every enabled slot's own start from its
        # estimate; then clamp so a later-deadline run can never be created -
        # and so never take the shared LLM - before an earlier-deadline one.
        # The 10-06 run for user 2 was created at 05:05 EDT on an estimate
        # inflated by hold time, while user 1's earlier-deadline run did not exist until
        # 05:16; user 2 took the slot and user 1's episode landed ~3h late.
        candidates = []
        for user in users:
            try:
                tz = ZoneInfo(user.timezone or "America/New_York")
            except Exception:
                tz = ZoneInfo("America/New_York")

            now_local = datetime.now(tz)
            episode_date = now_local.strftime("%Y-%m-%d")

            sched = user.schedule
            if isinstance(sched, str):
                sched = json.loads(sched) if sched else []
            if not sched:
                continue

            for idx, slot in enumerate(sched):
                if not slot.get("enabled", True):
                    continue

                # PER SLOT, not per user. The deadline coupling below already
                # did this; the scheduler itself did not, so one blended number
                # started both runs. Morning and afternoon are different
                # workloads because the afternoon covers a busier publication
                # window - measured 2026-09-16, user 1's seq0 median is 184 min
                # against seq1's 269, and seq1's max is 432. A single estimate
                # is simultaneously too high for the morning and too low for
                # the afternoon.
                #
                # Backtested over the 25 runs since EP396, the regime in which
                # durations grew past the old 300-minute cap:
                #
                #     any seq, cap 300 (old)   5 late, worst 132m, 464 late-min
                #     same seq, cap 300        5 late, worst 132m, 312 late-min
                #     same seq, cap 600        4 late, worst  95m, 171 late-min
                #
                # EP420 is the case in hand: actual 432 min against a capped
                # 300-minute estimate, so it started 132 minutes too late and
                # the episode landed 2h11m after its desired-by. Same-sequence
                # with the higher cap predicts 464 and would have been 32
                # minutes early.
                est_duration = _estimate_pipeline_duration(user.id, sequence=idx)

                desired_by_minutes = slot["hour"] * 60 + slot["minute"]
                start_minutes = max(0, desired_by_minutes - est_duration)
                slot_time = f"{episode_date} {slot['hour']:02d}:{slot['minute']:02d}"

                existing = session.query(ScheduledRun).filter(
                    ScheduledRun.user_id == user.id,
                    ScheduledRun.scheduled_for == slot_time,
                ).first()
                if existing:
                    continue

                day = datetime.strptime(episode_date, "%Y-%m-%d")
                candidates.append({
                    "user": user, "idx": idx, "slot": slot,
                    "slot_time": slot_time, "episode_date": episode_date,
                    "est": est_duration,
                    "deadline": day.replace(
                        hour=slot["hour"], minute=slot["minute"],
                        tzinfo=tz).astimezone(timezone.utc),
                    "start": day.replace(
                        hour=start_minutes // 60, minute=start_minutes % 60,
                        tzinfo=tz).astimezone(timezone.utc),
                })

        from pipeline.run_estimate import clamped_slot_starts
        starts = clamped_slot_starts(candidates)
        now_utc = datetime.now(timezone.utc)
        for c, start in zip(candidates, starts):
            # Same 2-minute creation window as before, applied to the
            # clamped start.
            age = (now_utc - start).total_seconds() / 60
            if not (0 <= age <= 2):
                continue
            user, slot = c["user"], c["slot"]
            log(f"[Scheduler] User {user.name}: episode desired by "
                f"{slot['hour']:02d}:{slot['minute']:02d}, starting now "
                f"(est {c['est']}min pipeline)")
            run = ScheduledRun(
                user_id=user.id,
                scheduled_for=c["slot_time"],
                episode_date=c["episode_date"],
                status="pending",
            )
            session.add(run)
            session.commit()

        # Detect a run whose thread is ALIVE but has stopped making progress.
        # The check below only fires when no thread exists, so a thread blocked
        # on a lock is invisible to it: a logger self-deadlock held the pipeline
        # at 0% CPU for 66 minutes with the run still marked "running", no
        # error, and no log line. Progress carries its own timestamp, so a
        # stalled step is detectable even when the process looks healthy.
        for run in session.query(ScheduledRun).filter(
                ScheduledRun.status == "running").all():
            stalled = stalled_minutes(prog.get(run.user_id, run.episode_date))
            if stalled is not None and stalled >= STALL_ALERT_MINUTES:
                last = _stall_alerted.get(run.id, 0)
                if time.time() - last > STALL_REALERT_SECONDS:
                    _stall_alerted[run.id] = time.time()
                    p = prog.get(run.user_id, run.episode_date)
                    log(f"[Watchdog] Run {run.id} (user {run.user_id}) has made no "
                        f"progress for {stalled:.0f}min at step "
                        f"{p.get('step')!r}: {p.get('detail')!r}")
                    try:
                        _create_notification(
                            "pipeline_stalled",
                            f"Pipeline stalled {stalled:.0f}min: user {run.user_id} "
                            f"({run.episode_date})",
                            detail=(f"Run {run.id} is still marked running but progress "
                                    f"has not advanced since step {p.get('step')!r} "
                                    f"({p.get('detail')!r}). The thread is alive, so the "
                                    f"dead-thread check will not catch it - suspect a lock "
                                    f"or a call with no timeout. Restarting the container "
                                    f"re-queues the run automatically."),
                            level="error")
                    except Exception:
                        pass

        # Detect stale "running" runs where the thread died (OOM, segfault, etc.)
        stale_running = session.query(ScheduledRun).filter(
            ScheduledRun.status == "running",
        ).all()
        for run in stale_running:
            sched_thread = _pipeline_threads.get(_sched_key(run.id))
            is_our_run = sched_thread is not None and sched_thread.is_alive()
            is_manual = any(
                t.is_alive() for k, t in _pipeline_threads.items()
                if not (isinstance(k, tuple) and len(k) == 2
                        and k[0] == "sched"))
            if not is_our_run and not is_manual:
                age_min = 0
                if run.started_at:
                    started = run.started_at.replace(tzinfo=timezone.utc) if run.started_at.tzinfo is None else run.started_at
                    age_min = (datetime.now(timezone.utc) - started).total_seconds() / 60
                if age_min > 5:
                    run.status = "failed"
                    run.finished_at = datetime.now(timezone.utc)
                    run.error_message = f"Pipeline thread died (no active thread after {age_min:.0f}min)"
                    session.commit()
                    log(f"[Scheduler] Marked run {run.id} (user {run.user_id}) as failed: thread died after {age_min:.0f}min")

        # Process pending jobs. Pipelines serialise on the shared LLM, but a
        # run in a freshness hold is not using it - a pending run may start
        # while every live run is waiting. Earliest deadline goes first.
        if not _generation_blocking():
            pending = session.query(ScheduledRun).filter(
                ScheduledRun.status == "pending",
            ).order_by(ScheduledRun.scheduled_for).first()

            if pending:
                # A listener can never have two live pipelines - a later
                # slot's run stays pending while that user's earlier run is
                # alive, hold or not.
                for key, t in _pipeline_threads.items():
                    if (isinstance(key, tuple) and len(key) == 2
                            and key[0] == "sched" and t.is_alive()
                            and _sched_run_users.get(key[1])
                            == pending.user_id):
                        log(f"[Scheduler] Run {pending.id} stays pending - "
                            f"user {pending.user_id} already has a live run")
                        return
                # A shared enrichment tick may be mid-batch. Ask it to yield
                # and come back next minute rather than racing it for the LLM.
                if enrichment.is_running():
                    enrichment.request_stop()
                    log(f"[Scheduler] Run {pending.id} waiting for the shared "
                        f"enrichment tick to yield")
                    return
                enrichment.clear_stop()
                user = session.get(User, pending.user_id)
                if user:
                    pending.status = "running"
                    pending.started_at = datetime.now(timezone.utc)
                    session.commit()

                    _sched_run_users[pending.id] = pending.user_id

                    t = threading.Thread(
                        target=_run_job,
                        args=(pending.id, user.id, pending.episode_date, user.voice, user.name),
                        daemon=True,
                    )
                    _pipeline_threads[_sched_key(pending.id)] = t
                    t.start()

    except Exception as e:
        log(f"[Scheduler] Error: {e}")
    finally:
        session.close()


scheduler.add_job(
    id="schedule_checker",
    func=_check_schedules,
    trigger="cron",
    minute="*",
)


_watchdog_failures = 0


def _llm_watchdog():
    """Check if LLM server is responsive."""
    global _watchdog_failures
    import httpx
    try:
        if _generation_running():
            _watchdog_failures = 0
            return

        try:
            if config.LLM_PROVIDER == "llamacpp":
                resp = httpx.get(f"{config.LLAMACPP_BASE_URL}/health", timeout=5)
            elif config.LLM_PROVIDER == "ollama":
                resp = httpx.get(f"{config.OLLAMA_BASE_URL}/api/tags", timeout=5)
            else:
                _watchdog_failures = 0
                return

            if resp.status_code == 200:
                _watchdog_failures = 0
                return
        except Exception:
            pass

        _watchdog_failures += 1
        log(f"[Watchdog] LLM server unresponsive (failure {_watchdog_failures})")

    except Exception as e:
        log(f"[Watchdog] Error: {e}")


scheduler.add_job(
    id="llm_watchdog",
    func=_llm_watchdog,
    trigger="cron",
    minute="*/5",
)


def _collect_metrics():
    """Record system metrics every minute for trend display."""
    try:
        import shutil
        cpu = None
        ram_used = ram_total = None
        gpu_pct = gpu_used = gpu_total = None

        # CPU from /proc/stat
        try:
            with open("/proc/stat") as f:
                parts = f.readline().split()
            idle = int(parts[4])
            total = sum(int(p) for p in parts[1:])
            if hasattr(_collect_metrics, '_prev'):
                prev_idle, prev_total = _collect_metrics._prev
                delta_idle = idle - prev_idle
                delta_total = total - prev_total
                cpu = round((1 - delta_idle / max(delta_total, 1)) * 100, 1)
            _collect_metrics._prev = (idle, total)
        except Exception:
            pass

        # RAM from /proc/meminfo
        try:
            mem = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 2:
                        mem[parts[0].rstrip(":")] = int(parts[1])
            ram_total = round(mem.get("MemTotal", 0) / 1048576, 1)
            available = mem.get("MemAvailable", mem.get("MemFree", 0))
            ram_used = round((mem.get("MemTotal", 0) - available) / 1048576, 1)
        except Exception:
            pass

        # Disk
        disk_used = disk_total = None
        try:
            usage = shutil.disk_usage("/app/data")
            disk_total = round(usage.total / 1073741824, 0)
            disk_used = round(usage.used / 1073741824, 0)
        except Exception:
            pass

        # GPU detection: try NVIDIA, then Intel, then AMD
        import subprocess as _sp
        # NVIDIA
        try:
            r = _sp.run(["nvidia-smi", "--query-gpu=utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=5)
            if r.returncode == 0 and r.stdout.strip():
                parts = r.stdout.strip().split(",")
                gpu_pct = float(parts[0].strip())
                gpu_used = round(float(parts[1].strip()) / 1024, 1)
                gpu_total = round(float(parts[2].strip()) / 1024, 1)
        except Exception:
            pass
        # Intel (if NVIDIA not found)
        if gpu_pct is None:
            try:
                r = _sp.run(["intel_gpu_top", "-J", "-s", "100", "-o", "-"],
                    capture_output=True, text=True, timeout=2)
                if r.returncode == 0 and r.stdout.strip():
                    import json as _gj
                    data = _gj.loads(r.stdout)
                    engines = data.get("engines", {})
                    busy = sum(e.get("busy", 0) for e in engines.values())
                    gpu_pct = round(min(busy, 100), 1)
            except Exception:
                pass
        # AMD
        if gpu_pct is None:
            try:
                r = _sp.run(["rocm-smi", "--showuse", "--csv"],
                    capture_output=True, text=True, timeout=5)
                if r.returncode == 0 and "%" in r.stdout:
                    for line in r.stdout.split('\n'):
                        if '%' in line:
                            gpu_pct = float(line.split(',')[1].strip().rstrip('%'))
                            break
            except Exception:
                pass

        # LLM tok/s from Prometheus metrics endpoint (delta between polls)
        llm_tps = None
        try:
            import httpx as _httpx_metrics
            if config.LLM_PROVIDER == "llamacpp":
                mr = _httpx_metrics.get(f"{config.LLAMACPP_BASE_URL}/metrics", timeout=3)
                if mr.status_code == 200:
                    predicted = gen_secs = 0
                    for line in mr.text.split("\n"):
                        if line.startswith("llamacpp:tokens_predicted_total"):
                            predicted = float(line.split()[-1])
                        elif line.startswith("llamacpp:tokens_predicted_seconds_total"):
                            gen_secs = float(line.split()[-1])
                    prev = getattr(_collect_metrics, '_llm_prev', None)
                    _collect_metrics._llm_prev = (predicted, gen_secs)
                    if prev:
                        d_tokens = predicted - prev[0]
                        d_secs = gen_secs - prev[1]
                        if d_secs > 0.1:
                            llm_tps = round(d_tokens / d_secs, 1)
                        else:
                            llm_tps = 0.0
        except Exception:
            pass

        def _write_metrics():
            session = get_session()
            try:
                session.add(SystemMetric(
                    cpu_percent=cpu, ram_used_gb=ram_used, ram_total_gb=ram_total,
                    disk_used_gb=disk_used, disk_total_gb=disk_total,
                    gpu_percent=gpu_pct, gpu_mem_used_gb=gpu_used, gpu_mem_total_gb=gpu_total,
                    llm_tok_per_sec=llm_tps,
                ))
                # Prune old metrics (keep last 24 hours)
                from datetime import timedelta
                cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
                session.query(SystemMetric).filter(SystemMetric.ts < cutoff).delete()
                session.commit()
            finally:
                session.close()
        from models.db import run_with_lock_retry
        run_with_lock_retry(_write_metrics)
    except Exception as e:
        log(f"[Metrics] Error: {e}")


scheduler.add_job(
    id="collect_metrics",
    func=_collect_metrics,
    trigger="cron",
    second="0",  # every minute at :00
)

from pipeline.auto_optimizer import run_auto_optimization_check

scheduler.add_job(
    id="auto_optimizer_weekly",
    func=run_auto_optimization_check,
    trigger="cron",
    day_of_week="sun",
    hour=22,
    minute=0,
)

if enrichment.ENABLED:
    scheduler.add_job(
        id="shared_enrichment",
        func=enrichment.maybe_start_tick,
        trigger="interval",
        minutes=enrichment.INTERVAL_MIN,
    )
    scheduler.add_job(
        id="shared_enrichment_health",
        func=enrichment.check_health,
        trigger="cron",
        minute="*",
    )
log(f"[Enrichment] Shared enrichment {'enabled' if enrichment.ENABLED else 'disabled'}"
    f" (interval {enrichment.INTERVAL_MIN}min)")

# M5 pre-run pool screen. OPTIONAL by construction: m5_screen.ENABLED requires
# M5_BASE_URL, every M5 call fails open, and the pass runs on its own thread.
# A laptop that is asleep simply means no screen - never a blocked run.
if m5_screen.ENABLED:
    scheduler.add_job(
        id="m5_screen",
        func=m5_screen.maybe_start_screen,
        trigger="cron",
        minute="*",
    )
log(f"[M5 screen] {'enabled' if m5_screen.ENABLED else 'disabled'}"
    f"{(' -> ' + ','.join(m5_screen.BASE_URLS)) if m5_screen.BASE_URLS else ''}")

scheduler.add_job(
    id="auto_optimizer_event_check",
    func=run_auto_optimization_check,
    trigger="cron",
    hour="*/6",
    minute=15,
)


def _recover_orphaned_runs():
    """On startup, recover ScheduledRuns stuck in 'running' from a previous crash.

    All 'running' runs at startup are orphaned by definition - no pipeline threads
    survive a container restart. Re-queue recent ones, fail old ones, skip already-done.
    """
    session = get_session()
    try:
        orphaned = session.query(ScheduledRun).filter(
            ScheduledRun.status == "running",
        ).all()
        if not orphaned:
            return

        now = datetime.now(timezone.utc)
        recovered = 0
        for run in orphaned:
            age_hours = 999
            if run.started_at:
                started = run.started_at.replace(tzinfo=timezone.utc) if run.started_at.tzinfo is None else run.started_at
                age_hours = (now - started).total_seconds() / 3600

            if age_hours > 4:
                run.status = "failed"
                run.finished_at = now
                run.error_message = "Orphaned by container restart (too old to recover)"
                log(f"[Recovery] Marked run {run.id} (user {run.user_id}, {run.episode_date}) as failed (age: {age_hours:.1f}h)")
                continue

            completed_runs = session.query(ScheduledRun).filter(
                ScheduledRun.user_id == run.user_id,
                ScheduledRun.episode_date == run.episode_date,
                ScheduledRun.status == "completed",
            ).count()
            uploaded_eps = session.query(Episode).filter(
                Episode.user_id == run.user_id,
                Episode.date == run.episode_date,
                Episode.status == EpisodeStatus.UPLOADED,
            ).count()

            if uploaded_eps > completed_runs:
                run.status = "completed"
                run.finished_at = now
                log(f"[Recovery] Run {run.id} (user {run.user_id}, {run.episode_date}) already uploaded, marking completed")
                continue

            # Track how many times this run has been interrupted
            # Always re-queue (the episode should eventually complete),
            # but alert after repeated interruptions so an admin can investigate
            interrupt_count = getattr(run, '_interrupt_count', 0)
            if run.error_message and run.error_message.startswith("Interrupted"):
                try:
                    interrupt_count = int(run.error_message.split("x")[0].split()[-1])
                except Exception:
                    interrupt_count = 1
            interrupt_count += 1

            run.status = "pending"
            run.started_at = None
            run.finished_at = None
            run.error_message = f"Interrupted {interrupt_count}x by container restart"
            recovered += 1
            log(f"[Recovery] Re-queuing run {run.id} (user {run.user_id}, {run.episode_date}) - interrupt #{interrupt_count}")

            if interrupt_count == 3:
                try:
                    _create_notification("pipeline_error",
                        f"Pipeline interrupted {interrupt_count}x: user {run.user_id} ({run.episode_date})",
                        detail=f"Run {run.id} has been interrupted {interrupt_count} times by container restarts. "
                               f"Episode will be late. Check for external processes restarting containers.",
                        level="warning")
                except Exception:
                    pass

        session.commit()
        if recovered:
            log(f"[Recovery] {recovered} orphaned run(s) re-queued for processing")
    except Exception as e:
        log(f"[Recovery] Error: {e}")
    finally:
        session.close()


if __name__ == "__main__":
    init_db()
    seed_db()
    _recover_orphaned_runs()
    scheduler.init_app(app)
    scheduler.start()
    app.run(host="0.0.0.0", port=FLASK_PORT, debug=False)  # nosec B104
