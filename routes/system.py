import json
from datetime import datetime, timezone
from flask import Blueprint, jsonify, request
from sqlalchemy import func as db_func
import config
from config import DATA_DIR, TOPIC_LABELS
from models.db import (
    get_session, User, Source, Topic, Episode, Story,
    Notification, SystemMetric, ScheduledRun,
)

system_bp = Blueprint('system', __name__)


@system_bp.route("/api/notifications", methods=["GET"])
def list_notifications():
    session = get_session()
    try:
        show_resolved = request.args.get("resolved", "false") == "true"
        q = session.query(Notification)
        if not show_resolved:
            q = q.filter(Notification.resolved == False)
        notifs = q.order_by(Notification.created_at.desc()).limit(50).all()
        return jsonify([{
            "id": n.id,
            "level": n.level,
            "category": n.category,
            "source_id": n.source_id,
            "title": n.title,
            "detail": n.detail,
            "resolved": n.resolved,
            "created_at": n.created_at.isoformat() if n.created_at else None,
        } for n in notifs])
    finally:
        session.close()


@system_bp.route("/api/notifications/count", methods=["GET"])
def notification_count():
    from models.db import EntityAlias, StoryFeedback, Episode, EpisodeStatus, Source, ScheduledRun
    session = get_session()
    try:
        notif_count = session.query(Notification).filter(Notification.resolved == False).count()
        pending_aliases = session.query(EntityAlias).filter(EntityAlias.status == "pending").count()
        flagged_stories = session.query(StoryFeedback).filter(StoryFeedback.flagged == True).count()
        failed_episodes = session.query(Episode).filter(Episode.status == EpisodeStatus.FAILED).count()
        disabled_q = session.query(Source).filter(
            Source.enabled == False, Source.disabled_reason.isnot(None)
        )
        disabled_sources = disabled_q.count()
        disabled_source_names = [s.name for s in disabled_q.order_by(Source.id.desc()).limit(5).all()]
        failed_runs = session.query(ScheduledRun).filter(
            ScheduledRun.status == "failed"
        ).count()

        items = 0
        items += notif_count
        if pending_aliases > 0: items += 1
        if flagged_stories > 0: items += 1
        if failed_episodes > 0: items += 1
        if disabled_sources > 0: items += 1
        if failed_runs > 0: items += 1

        return jsonify({
            "count": items,
            "notifications": notif_count,
            "pending_aliases": pending_aliases,
            "flagged_stories": flagged_stories,
            "failed_episodes": failed_episodes,
            "disabled_sources": disabled_sources,
            "disabled_source_names": disabled_source_names,
            "failed_runs": failed_runs,
        })
    finally:
        session.close()


@system_bp.route("/api/notifications/<int:notif_id>/resolve", methods=["POST"])
def resolve_notification(notif_id):
    session = get_session()
    try:
        n = session.get(Notification, notif_id)
        if n:
            n.resolved = True
            session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@system_bp.route("/api/notifications/resolve-all", methods=["POST"])
def resolve_all_notifications():
    session = get_session()
    try:
        session.query(Notification).filter(Notification.resolved == False).update({"resolved": True})
        session.commit()
        return jsonify({"ok": True})
    finally:
        session.close()


@system_bp.route("/api/system/container-logs", methods=["GET"])
def system_container_logs():
    """Return recent application log lines."""
    import subprocess, os
    lines = int(request.args.get("lines", "100"))
    lines = min(lines, 500)
    level_filter = request.args.get("level", "all")
    try:
        subprocess.run(
            ["python", "-c", """
import sys
# Read from stderr/stdout captured by Docker
# Since we're inside the container, read from /proc/1/fd/2 or use logging
# Simpler: just return recent print output from the app
import os
log_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')
log_files = []
for f in sorted(os.listdir(os.path.join(log_dir, 'scoring_logs')), reverse=True)[:3] if os.path.isdir(os.path.join(log_dir, 'scoring_logs')) else []:
    log_files.append(os.path.join(log_dir, 'scoring_logs', f))
"""],
            capture_output=True, text=True, timeout=5
        )
    except Exception:
        pass

    # Read scoring logs as a proxy for system activity
    log_dir = os.path.join(DATA_DIR, "scoring_logs")
    log_entries = []
    if os.path.isdir(log_dir):
        for fname in sorted(os.listdir(log_dir), reverse=True)[:3]:
            fpath = os.path.join(log_dir, fname)
            try:
                with open(fpath) as f:
                    for line in f:
                        try:
                            entry = json.loads(line.strip())
                            log_entries.append({
                                "ts": entry.get("ts", ""),
                                "level": "info",
                                "message": f"Scored story {entry.get('story_id', '?')}: {entry.get('title', '')[:60]} -> {entry.get('score', '?')}",
                                "source": fname,
                            })
                        except Exception:
                            pass
            except Exception:
                pass

    # Add notifications as log entries
    session = get_session()
    try:
        notifs = session.query(Notification).order_by(Notification.created_at.desc()).limit(50).all()
        for n in notifs:
            log_entries.append({
                "ts": n.created_at.isoformat() if n.created_at else "",
                "level": n.level,
                "message": f"[{n.category}] {n.title}" + (f" - {n.detail[:80]}" if n.detail else ""),
                "source": "notifications",
            })
    finally:
        session.close()

    log_entries.sort(key=lambda x: x.get("ts", ""), reverse=True)

    if level_filter != "all":
        log_entries = [e for e in log_entries if e["level"] == level_filter]

    return jsonify(log_entries[:lines])


@system_bp.route("/api/health", methods=["GET"])
def health():
    from pipeline.llm import has_llm_key
    return jsonify({
        "status": "ok",
        "llm_available": has_llm_key(),
        "llm_provider": config.LLM_PROVIDER,
        "llm_model": config.LLM_MODEL,
    })


@system_bp.route("/api/system/health", methods=["GET"])
def system_health():
    import shutil
    import time
    import httpx

    result = {}

    # CPU from /proc/stat (two samples, 0.5s apart)
    try:
        def read_cpu():
            with open('/proc/stat') as f:
                parts = f.readline().split()
            # user, nice, system, idle, iowait, irq, softirq, steal
            vals = list(map(int, parts[1:9]))
            idle = vals[3] + vals[4]
            total = sum(vals)
            return idle, total

        idle1, total1 = read_cpu()
        time.sleep(0.5)
        idle2, total2 = read_cpu()
        idle_delta = idle2 - idle1
        total_delta = total2 - total1
        result["cpu_percent"] = round((1 - idle_delta / total_delta) * 100, 1) if total_delta > 0 else 0
    except Exception:
        result["cpu_percent"] = None

    # RAM from /proc/meminfo
    try:
        meminfo = {}
        with open('/proc/meminfo') as f:
            for line in f:
                parts = line.split()
                meminfo[parts[0].rstrip(':')] = int(parts[1])
        total_kb = meminfo.get('MemTotal', 0)
        available_kb = meminfo.get('MemAvailable', 0)
        used_kb = total_kb - available_kb
        result["ram_total_gb"] = round(total_kb / 1048576, 1)
        result["ram_used_gb"] = round(used_kb / 1048576, 1)
        result["ram_percent"] = round(used_kb / total_kb * 100, 1) if total_kb > 0 else 0
    except Exception:
        result["ram_total_gb"] = None
        result["ram_used_gb"] = None
        result["ram_percent"] = None

    # Disk via shutil
    try:
        usage = shutil.disk_usage("/")
        result["disk_total_gb"] = round(usage.total / (1024**3))
        result["disk_used_gb"] = round(usage.used / (1024**3))
        result["disk_percent"] = round(usage.used / usage.total * 100, 1)
    except Exception:
        result["disk_total_gb"] = None
        result["disk_used_gb"] = None
        result["disk_percent"] = None

    # Top CPU processes
    try:
        import subprocess
        ps = subprocess.run(
            ["ps", "aux", "--sort=-%cpu"],
            capture_output=True, text=True, timeout=3
        )
        if ps.returncode == 0:
            lines = ps.stdout.strip().split('\n')[1:6]
            result["top_processes"] = []
            for line in lines:
                parts = line.split(None, 10)
                if len(parts) >= 11:
                    result["top_processes"].append({
                        "cpu": float(parts[2]),
                        "mem": float(parts[3]),
                        "cmd": parts[10][:40],
                    })
    except Exception:
        pass

    # LLM status and performance
    result["llm_model"] = config.LLM_MODEL
    result["llm_provider"] = config.LLM_PROVIDER
    result["llm_available"] = False
    try:
        if config.LLM_PROVIDER == "llamacpp":
            resp = httpx.get(f"{config.LLAMACPP_BASE_URL}/health", timeout=3)
            result["llm_status"] = "healthy" if resp.status_code == 200 else "degraded"
            result["llm_available"] = resp.status_code == 200
            try:
                slots_resp = httpx.get(f"{config.LLAMACPP_BASE_URL}/slots", timeout=3)
                if slots_resp.status_code == 200:
                    slots = slots_resp.json()
                    busy = sum(1 for s in slots if s.get("n_past", 0) > 0)
                    result["llm_slots_busy"] = busy
                    result["llm_slots_total"] = len(slots)
            except Exception:
                pass
            try:
                metrics_resp = httpx.get(f"{config.LLAMACPP_BASE_URL}/metrics", timeout=3)
                if metrics_resp.status_code == 200:
                    predicted = gen_secs = 0
                    for line in metrics_resp.text.split("\n"):
                        if line.startswith("llamacpp:tokens_predicted_total"):
                            predicted = float(line.split()[-1])
                        elif line.startswith("llamacpp:tokens_predicted_seconds_total"):
                            gen_secs = float(line.split()[-1])
                    result["llm_tokens_predicted"] = int(predicted)
                    result["llm_generation_seconds"] = round(gen_secs, 1)
                    prev = getattr(system_health, '_llm_prev', None)
                    system_health._llm_prev = (predicted, gen_secs)
                    if prev:
                        d_tokens = predicted - prev[0]
                        d_secs = gen_secs - prev[1]
                        result["llm_tok_per_sec"] = round(d_tokens / d_secs, 1) if d_secs > 0.1 else 0.0
                    elif gen_secs > 0:
                        result["llm_tok_per_sec"] = round(predicted / gen_secs, 1)
            except Exception:
                pass
        elif config.LLM_PROVIDER == "ollama":
            resp = httpx.get(f"{config.OLLAMA_BASE_URL}/api/tags", timeout=3)
            result["llm_status"] = "healthy" if resp.status_code == 200 else "degraded"
            result["llm_available"] = resp.status_code == 200
        else:
            result["llm_status"] = "external"
            result["llm_available"] = True
    except Exception:
        result["llm_status"] = "unreachable"

    # Uptime from /proc/uptime
    try:
        with open('/proc/uptime') as f:
            uptime_secs = float(f.read().split()[0])
        result["uptime_hours"] = round(uptime_secs / 3600, 1)
    except Exception:
        result["uptime_hours"] = None

    return jsonify(result)


@system_bp.route("/api/system/pipeline-history", methods=["GET"])
def system_pipeline_history():
    session = get_session()
    try:
        episodes = session.query(Episode).filter(
            Episode.pipeline_timing.isnot(None),
        ).order_by(Episode.id.desc()).limit(30).all()
        result = []
        for ep in episodes:
            try:
                timing = json.loads(ep.pipeline_timing) if isinstance(ep.pipeline_timing, str) else ep.pipeline_timing
                if not timing:
                    continue
                user = session.get(User, ep.user_id)
                started = timing.get("started", "")
                finished = timing.get("finished", "")
                result.append({
                    "episode_id": ep.id,
                    "date": ep.date,
                    "title": ep.title,
                    "user_name": user.name if user else "?",
                    "status": ep.status.value if ep.status else "?",
                    "started": started,
                    "finished": finished,
                    "fetch_s": timing.get("fetch"),
                    "score_s": timing.get("score"),
                    "script_s": timing.get("script"),
                    "tts_s": timing.get("tts"),
                    "upload_s": timing.get("upload"),
                    "total_s": timing.get("total"),
                })
            except Exception:
                continue
        return jsonify(result)
    finally:
        session.close()


@system_bp.route("/api/system/source-health", methods=["GET"])
def system_source_health():
    from datetime import date as date_type, timedelta
    session = get_session()
    try:
        user_id = request.args.get("user_id", type=int)
        sources = session.query(Source).order_by(Source.consecutive_failures.desc(), Source.name).all()
        today = date_type.today()
        today_str = today.isoformat()

        # Stories provided per source today
        story_counts = dict(
            session.query(Story.source_id, db_func.count(Story.id)).filter(
                Story.episode_date == today_str,
            ).group_by(Story.source_id).all()
        )

        # Stories selected (used in episodes) per source today, optionally per user
        selected_ids = set()
        ep_query = session.query(Episode).filter(
            Episode.date == today_str,
            Episode.used_story_ids.isnot(None),
        )
        if user_id:
            ep_query = ep_query.filter(Episode.user_id == user_id)
        today_episodes = ep_query.all()
        for ep in today_episodes:
            try:
                ids = json.loads(ep.used_story_ids) if isinstance(ep.used_story_ids, str) else (ep.used_story_ids or [])
                selected_ids.update(ids)
            except Exception:
                pass
        selected_by_source = {}
        if selected_ids:
            for sid, count in session.query(Story.source_id, db_func.count(Story.id)).filter(
                Story.id.in_(selected_ids)
            ).group_by(Story.source_id).all():
                selected_by_source[sid] = count

        # Also get total selected across ALL users for comparison
        all_selected_ids = set()
        for ep in session.query(Episode).filter(Episode.date == today_str, Episode.used_story_ids.isnot(None)).all():
            try:
                ids = json.loads(ep.used_story_ids) if isinstance(ep.used_story_ids, str) else (ep.used_story_ids or [])
                all_selected_ids.update(ids)
            except Exception:
                pass
        all_selected_by_source = {}
        if all_selected_ids:
            for sid, count in session.query(Story.source_id, db_func.count(Story.id)).filter(
                Story.id.in_(all_selected_ids)
            ).group_by(Story.source_id).all():
                all_selected_by_source[sid] = count

        # Historical: avg stories/day and avg selected/day over last 7 days
        recent_dates = [(today - timedelta(days=d)).isoformat() for d in range(1, 8)]
        hist_provided = {}
        for sid, count in session.query(Story.source_id, db_func.count(Story.id)).filter(
            Story.episode_date.in_(recent_dates),
        ).group_by(Story.source_id).all():
            hist_provided[sid] = round(count / 7, 1)

        hist_selected_ids = set()
        hist_ep_q = session.query(Episode).filter(Episode.date.in_(recent_dates), Episode.used_story_ids.isnot(None))
        if user_id:
            hist_ep_q = hist_ep_q.filter(Episode.user_id == user_id)
        for ep in hist_ep_q.all():
            try:
                ids = json.loads(ep.used_story_ids) if isinstance(ep.used_story_ids, str) else (ep.used_story_ids or [])
                hist_selected_ids.update(ids)
            except Exception:
                pass
        hist_selected = {}
        if hist_selected_ids:
            for sid, count in session.query(Story.source_id, db_func.count(Story.id)).filter(
                Story.id.in_(hist_selected_ids)
            ).group_by(Story.source_id).all():
                hist_selected[sid] = round(count / 7, 1)

        topic_labels = {t.key: t.label for t in session.query(Topic).all()}
        topic_labels.update(TOPIC_LABELS)
        return jsonify([{
            "id": s.id,
            "name": s.name,
            "url": s.url,
            "topic": s.topic,
            "topic_label": topic_labels.get(s.topic, s.topic),
            "source_type": s.source_type,
            "enabled": s.enabled,
            "consecutive_failures": s.consecutive_failures or 0,
            "disabled_reason": s.disabled_reason,
            "stories_today": story_counts.get(s.id, 0),
            "selected_today": selected_by_source.get(s.id, 0),
            "selected_all_users": all_selected_by_source.get(s.id, 0),
            "avg_stories_7d": hist_provided.get(s.id, 0),
            "avg_selected_7d": hist_selected.get(s.id, 0),
        } for s in sources])
    finally:
        session.close()


@system_bp.route("/api/system/logs", methods=["GET"])
def system_logs():
    session = get_session()
    try:
        level = request.args.get("level")
        q = session.query(Notification)
        if level and level != "all":
            q = q.filter(Notification.level == level)
        notifs = q.order_by(Notification.created_at.desc()).limit(100).all()
        return jsonify([{
            "id": n.id,
            "level": n.level,
            "category": n.category,
            "source_id": n.source_id,
            "title": n.title,
            "detail": n.detail,
            "resolved": n.resolved,
            "created_at": n.created_at.isoformat() if n.created_at else None,
        } for n in notifs])
    finally:
        session.close()


@system_bp.route("/api/system/metrics-history", methods=["GET"])
def system_metrics_history():
    """Return system metrics for the last N hours."""
    hours = int(request.args.get("hours", "6"))
    hours = min(hours, 24)
    session = get_session()
    try:
        from datetime import timedelta
        cutoff = datetime.now(timezone.utc) - timedelta(hours=hours)
        metrics = session.query(SystemMetric).filter(
            SystemMetric.ts >= cutoff
        ).order_by(SystemMetric.ts).all()
        return jsonify([{
            "ts": m.ts.isoformat() if m.ts else None,
            "cpu": m.cpu_percent,
            "ram_used": m.ram_used_gb,
            "ram_total": m.ram_total_gb,
            "disk_used": m.disk_used_gb,
            "disk_total": m.disk_total_gb,
            "gpu": m.gpu_percent,
            "gpu_mem_used": m.gpu_mem_used_gb,
            "gpu_mem_total": m.gpu_mem_total_gb,
            "llm_tps": getattr(m, 'llm_tok_per_sec', None),
        } for m in metrics])
    finally:
        session.close()


@system_bp.route("/api/schedule/estimate", methods=["GET"])
def schedule_estimate():
    """Get estimated pipeline duration and check for scheduling conflicts."""
    from pipeline.run_estimate import _estimate_pipeline_duration
    session = get_session()
    try:
        users = session.query(User).all()
        result = []
        for user in users:
            est = _estimate_pipeline_duration(user.id)
            sched = user.schedule
            if isinstance(sched, str):
                sched = json.loads(sched) if sched else []

            slots = []
            for slot in (sched or []):
                if not slot.get("enabled", True):
                    continue
                desired_by = slot["hour"] * 60 + slot["minute"]
                start_at = max(0, desired_by - est)
                slots.append({
                    "desired_by": f"{slot['hour']:02d}:{slot['minute']:02d}",
                    "starts_at": f"{start_at // 60:02d}:{start_at % 60:02d}",
                    "est_duration_min": est,
                })
            result.append({
                "user_id": user.id,
                "name": user.name,
                "est_duration_min": est,
                "slots": slots,
            })

        # Detect conflicts: overlapping run windows across users
        conflicts = []
        all_windows = []
        for u in result:
            for slot in u["slots"]:
                sh, sm = map(int, slot["starts_at"].split(":"))
                start = sh * 60 + sm
                end = start + u["est_duration_min"]
                all_windows.append({"user": u["name"], "desired_by": slot["desired_by"], "start": start, "end": end})

        all_windows.sort(key=lambda x: x["start"])
        for i, w1 in enumerate(all_windows):
            for w2 in all_windows[i+1:]:
                if w1["user"] == w2["user"]:
                    continue
                if w1["start"] < w2["end"] and w2["start"] < w1["end"]:
                    w1_start_str = f"{w1['start'] // 60:02d}:{w1['start'] % 60:02d}"
                    w1_end_str = f"{w1['end'] // 60:02d}:{w1['end'] % 60:02d}"
                    w2_start_str = f"{w2['start'] // 60:02d}:{w2['start'] % 60:02d}"
                    conflicts.append(
                        f"{w1['user']} (ready by {w1['desired_by']}, runs {w1_start_str}-{w1_end_str}) "
                        f"may delay {w2['user']} (ready by {w2['desired_by']}, needs to start by {w2_start_str})"
                    )

        return jsonify({"users": result, "conflicts": conflicts})
    finally:
        session.close()


@system_bp.route("/api/scheduled-runs", methods=["GET"])
def list_scheduled_runs():
    session = get_session()
    try:
        runs = session.query(ScheduledRun).order_by(
            ScheduledRun.created_at.desc()
        ).limit(50).all()
        return jsonify([{
            "id": r.id,
            "user_id": r.user_id,
            "scheduled_for": r.scheduled_for,
            "episode_date": r.episode_date,
            "status": r.status,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            "error_message": r.error_message,
        } for r in runs])
    finally:
        session.close()


@system_bp.route("/api/system/llm-usage", methods=["GET"])
def llm_usage():
    """Every LLM call in the system: where it ran, for what, and why.

    Three endpoints are in play and until now only the Anthropic ones were
    recorded anywhere. Local inference is free but it IS the pipeline's critical
    path - scoring alone is ~360s per 20-story batch - so volume and latency per
    stage are the numbers that matter, not just dollars.

    `live` answers "what is running right now and why", which previously had to
    be inferred by reading logs on the server.
    """
    from datetime import timedelta

    from models.db import LLMSpend
    days = max(1, min(int(request.args.get("days", 14)), 90))
    since = datetime.utcnow() - timedelta(days=days)
    session = get_session()
    try:
        rows = session.query(LLMSpend).filter(LLMSpend.created_at >= since).all()
        by_day, by_endpoint, by_source = {}, {}, {}
        for r in rows:
            day = (r.created_at or datetime.utcnow()).strftime("%Y-%m-%d")
            ep = r.endpoint or ("api.anthropic.com" if r.provider == "anthropic"
                                else "unknown")
            calls = r.calls or 0
            d = by_day.setdefault(day, {"day": day, "calls": 0, "input_tokens": 0,
                                        "output_tokens": 0, "cost_usd": 0.0,
                                        "duration_ms": 0, "errors": 0})
            for k, v in (("calls", calls), ("input_tokens", r.input_tokens or 0),
                         ("output_tokens", r.output_tokens or 0),
                         ("duration_ms", getattr(r, "duration_ms", 0) or 0),
                         ("errors", getattr(r, "errors", 0) or 0)):
                d[k] += v
            d["cost_usd"] += float(r.cost_usd or 0)

            e = by_endpoint.setdefault(ep, {"endpoint": ep, "calls": 0,
                                            "duration_ms": 0, "cost_usd": 0.0,
                                            "errors": 0})
            e["calls"] += calls
            e["duration_ms"] += getattr(r, "duration_ms", 0) or 0
            e["errors"] += getattr(r, "errors", 0) or 0
            e["cost_usd"] += float(r.cost_usd or 0)

            key = r.source or "unattributed"
            b = by_source.setdefault(key, {"source": key, "prompt_key": r.prompt_key,
                                           "calls": 0, "duration_ms": 0,
                                           "cost_usd": 0.0})
            b["calls"] += calls
            b["duration_ms"] += getattr(r, "duration_ms", 0) or 0
            b["cost_usd"] += float(r.cost_usd or 0)

        # WHAT IS RUNNING NOW, AND WHY.
        live = []
        for r in session.query(ScheduledRun).filter(
                ScheduledRun.status == "running").all():
            u = session.get(User, r.user_id)
            live.append({
                "what": "pipeline",
                "detail": f"episode for {u.name if u else r.user_id}",
                "where": config.LLAMACPP_BASE_URL,
                "why": f"scheduled run for {r.episode_date}",
            })
    finally:
        session.close()

    try:
        from pipeline.dspy_optimize import get_optimization_status
        st = get_optimization_status()
        if st.get("running"):
            import os
            live.append({
                "what": "dspy optimization",
                "detail": (st.get("live") or {}).get("prompt_key") or "?",
                "where": (os.getenv("DSPY_TASK_LM_BASE_URL") or "").split(",")[0]
                         or "task model",
                "why": "auto-optimizer trigger or manual run",
            })
    except Exception:
        pass

    def _fmt(d):
        d = dict(d)
        d["mean_ms"] = round(d["duration_ms"] / d["calls"]) if d.get("calls") else 0
        return d

    return jsonify({
        "days": days,
        "daily": [_fmt(v) for v in sorted(by_day.values(), key=lambda x: x["day"])],
        "by_endpoint": sorted((_fmt(v) for v in by_endpoint.values()),
                              key=lambda x: -x["calls"]),
        "by_source": sorted((_fmt(v) for v in by_source.values()),
                            key=lambda x: -x["calls"]),
        "live": live,
        "endpoints": {
            "pipeline": config.LLAMACPP_BASE_URL,
            "dspy_task_model": (__import__("os").getenv("DSPY_TASK_LM_BASE_URL") or ""),
        },
    })


@system_bp.route("/api/system/pipeline-timing", methods=["GET"])

def pipeline_timing_trend():
    """Per-run stage timings, their INPUTS, and how accurate the reserve was.

    Stage durations cannot explain themselves: a 127-minute scoring stage is
    only interpretable next to the 316 stories that caused it. And a reserve
    nobody scores drifts - the units bug on 2026-09-15 survived a whole run
    because nothing compared the prediction to the outcome.
    """
    import json as _json

    from models.db import Episode, get_readonly_session
    session = get_readonly_session()
    try:
        rows = (session.query(Episode)
                .filter(Episode.pipeline_timing.isnot(None))
                .order_by(Episode.id.desc()).limit(60).all())
        out = []
        for ep in rows:
            t = ep.pipeline_timing
            if isinstance(t, str):
                try:
                    t = _json.loads(t)
                except Exception:
                    continue
            if not t or not t.get("total"):
                continue
            ids = ep.used_story_ids
            if isinstance(ids, str):
                try:
                    ids = _json.loads(ids) if ids.strip() else []
                except Exception:
                    ids = []
            m = lambda k: round(float(t.get(k) or 0) / 60.0, 1)  # noqa: E731
            out.append({
                "episode_id": ep.id, "user_id": ep.user_id,
                "date": ep.date, "sequence": ep.sequence,
                "fetch_min": m("fetch"), "score_min": m("score"),
                "script_min": m("script"), "tts_min": m("tts"),
                "upload_min": m("upload"), "total_min": m("total"),
                # inputs - what makes the durations explicable
                "stories_scored": t.get("stories_scored"),
                "new_per_round": t.get("new_per_round"),
                "used_stories": len(ids or []),
                "rounds": t.get("rounds"),
                "waited_min": t.get("waited_min"),
                # reserve accuracy - the number the constants get re-tuned from
                "reserve_predicted": t.get("reserve_predicted"),
                "reserve_actual": t.get("reserve_actual"),
                "reserve_error": t.get("reserve_error"),
            })
        errs = [r["reserve_error"] for r in out if r["reserve_error"] is not None]
        summary = {
            "runs": len(out),
            "runs_with_a_reserve": len(errs),
            "reserve_under_predicted": sum(1 for e in errs if e < 0),
            "reserve_worst_error_min": min(errs) if errs else None,
            "reserve_mean_error_min": (round(sum(errs) / len(errs), 1)
                                       if errs else None),
        }
        return jsonify({"runs": out, "summary": summary})
    finally:
        session.close()
