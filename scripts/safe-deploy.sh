#!/usr/bin/env bash
# Deploy files and restart, but ONLY when nothing is mid-flight.
#
# Restarting kills an in-progress pipeline (orphaning the episode, which then
# needs recovery) and silently kills a running DSPy optimization. Printing the
# status before deploying is not enough - it has to GATE. This exists because
# checking by eye failed repeatedly.
#
#   DEPLOY_HOST=192.0.2.10 DEPLOY_REMOTE=/opt/podbrief ./scripts/safe-deploy.sh pipeline/segments.py
#   DEPLOY_HOST=192.0.2.10 DEPLOY_REMOTE=/opt/podbrief ./scripts/safe-deploy.sh --recreate
#   DEPLOY_HOST=192.0.2.10 DEPLOY_REMOTE=/opt/podbrief ./scripts/safe-deploy.sh --update-llm
#   FORCE=1 ./scripts/safe-deploy.sh ...     # deploy anyway
#
# --recreate exists because `docker compose up -d --force-recreate` walked
# straight past this gate. On 2026-09-08 I printed the pipeline status and then
# recreated in the SAME && chain - the chain does not stop on a bad status, which
# is the exact failure this script was written for - and killed user 2's run at
# "fetching 47%" (recorded as "Interrupted 2x by container restart"). A compose
# change must go through the same gate as a file deploy.
set -euo pipefail

# Per-install deploy target lives in a gitignored .deploy.env so the public
# scripts carry no host. Copy .deploy.env.example to .deploy.env and fill in.
[ -f "$(dirname "$0")/../.deploy.env" ] && . "$(dirname "$0")/../.deploy.env"
HOST="${DEPLOY_HOST:?set DEPLOY_HOST}"
REMOTE="${DEPLOY_REMOTE:?set DEPLOY_REMOTE}"
[ $# -gt 0 ] || { echo "usage: $0 <file>... | --all | --recreate | --update-llm"; exit 2; }

busy=""

# AUTHORITATIVE: a ScheduledRun row still marked running. Date-independent, so a
# run that crosses midnight is still visible.
#
# The progress endpoint alone was NOT enough and let two interrupts through on
# 2026-09-08. It is keyed by episode_date, and the gate asked for
# $(date +%Y-%m-%d) - which after 00:00 UTC is TOMORROW relative to the episode
# still being generated. The 2026-09-08 run for user 2 was at "fetching"
# past midnight, the gate asked about 2026-09-09, got "idle", and let a
# force-recreate through.
# Twice. The run is recorded as "Interrupted 3x by container restart".
#
# AND EVERY PROBE BELOW FAILS CLOSED. Each used to end in `|| running=""`,
# `|| echo idle` or `|| echo False`, so an SSH hiccup, a 403, a renamed field or
# a container that was still booting all read as "nothing is running" and the
# deploy went ahead. A gate that answers "proceed" when it cannot tell is not a
# gate - it is a gate-shaped thing that is most likely to wave you through
# exactly when the system is unhealthy. An unreadable probe is now itself a
# reason to refuse; FORCE=1 still overrides.
if ! running=$(ssh "$HOST" "cd $REMOTE && docker compose -p podbrief exec -T podbrief python3 -c \
  \"from models.db import get_session, ScheduledRun
s=get_session()
print(','.join(f'user{r.user_id}:running' for r in s.query(ScheduledRun).filter(ScheduledRun.status=='running').all()))\"" 2>/dev/null | tr -d '\r'); then
  busy="$busy scheduled-runs:UNREADABLE"
  running=""
fi
[ -n "$running" ] && busy="$busy $running"

# Belt and braces: the live progress endpoint for today AND yesterday, since a
# run spans at most one midnight.
for u in 1 2; do
  for d in "\$(date -u +%Y-%m-%d)" "\$(date -u -d yesterday +%Y-%m-%d)"; do
    if ! step=$(ssh "$HOST" "curl -s http://localhost:5124/api/pipeline/progress/$u/$d" \
           | python3 -c 'import sys,json;print((json.load(sys.stdin) or {}).get("step") or "idle")' 2>/dev/null); then
      step="UNREADABLE"
    fi
    case "$step" in idle|done|error) ;; *) busy="$busy user$u:$step" ;; esac
  done
done
# A DSPy run is a background THREAD, so a restart kills it mid-trial and leaves
# the row as "Interrupted by a restart" - run 48 (scorer) lost 2h15m that way on
# 2026-09-14. `running` must be a real boolean: a missing key means the endpoint
# changed or refused us, which is not evidence that nothing is running.
if ! dspy=$(ssh "$HOST" "curl -s -H 'X-Admin-User-Id: 1' http://localhost:5124/api/prompts/status" \
       | python3 -c 'import sys,json
d = json.load(sys.stdin)
r = d.get("running")
print("True" if r is True else ("False" if r is False else "UNKNOWN"))' 2>/dev/null); then
  dspy="UNREADABLE"
fi
[ "$dspy" = "False" ] || busy="$busy dspy:$dspy"

if [ -n "$busy" ] && [ "${FORCE:-0}" != "1" ]; then
  echo "REFUSING TO DEPLOY - in flight:$busy"
  echo "  a DSPy run can be stopped cleanly:  curl -X POST -H 'X-Admin-User-Id: 1' .../api/prompts/cancel"
  echo "  otherwise wait, or re-run with FORCE=1"
  exit 1
fi

# Updating llama.cpp restarts the model server every pipeline stage depends on,
# and the model takes about a minute to mmap+mlock back into RAM. Gated for the
# same reason a deploy is. Measured run windows (UTC) over the last week:
# 05:30-10:30 and 13:00-21:00, with the long afternoon runs sometimes spilling
# past midnight - so the reliably free window is roughly 03:00-05:30 UTC.
if [ "${1:-}" = "--update-llm" ]; then
  echo "pulling and recreating the llama.cpp server"
  ssh "$HOST" "cd $REMOTE && docker compose -p podbrief pull llm && \
      docker compose -p podbrief up -d --force-recreate llm" >/dev/null
  echo "waiting for the model to load..."
  for i in $(seq 1 40); do
    if ssh "$HOST" "curl -sf -m 5 http://localhost:8080/health >/dev/null"; then
      echo "llm healthy after ~$((i * 15))s"; exit 0
    fi
    sleep 15
  done
  echo "LLM DID NOT COME BACK HEALTHY - check: docker compose -p podbrief logs llm"
  exit 1
fi

# A compose.yaml change needs up -d --force-recreate; `restart` silently ignores
# it. Gated exactly like a deploy, because it is strictly more disruptive.
if [ "${1:-}" = "--recreate" ]; then
  echo "recreating podbrief container (compose changes apply)"
  ssh "$HOST" "cd $REMOTE && docker compose -p podbrief up -d --force-recreate podbrief" >/dev/null
  sleep 15
  ssh "$HOST" "cd $REMOTE && docker compose -p podbrief exec -T podbrief python3 -c 'import app' " >/dev/null 2>&1 \
    && echo "recreated, app imports cleanly" || echo "recreated, but app import check failed - CHECK LOGS"
  exit 0
fi

# --all deploys everything that DIFFERS, instead of a list someone has to
# remember. Naming files by hand is the whole reason sources/seed.py ran a
# 2026-08-18 build for weeks: a forgotten file fails silently.
if [ "${1:-}" = "--all" ]; then
  shift
  set -- $("$(dirname "$0")/check-drift.sh" "$HOST" \
            | awk '/^  (DIFFERS|NOT DEPLOYED)/ {print $NF}')
  if [ "$#" -eq 0 ]; then
    echo "nothing to deploy - production already matches the working tree"
    exit 0
  fi
  echo "deploying $# drifted file(s)"
fi

# Create the remote directory first, and REPORT a failed copy. `scp -q "$f" ...
# && echo sent` printed nothing when scp failed, so a file whose directory did
# not exist on the remote was silently never deployed while the run reported
# success - the exact "a forgotten file produces no error" failure this script
# exists to prevent, reintroduced by a missing mkdir. Found 2026-09-14 when
# docs/experiments/*.json reported NOT DEPLOYED on three consecutive --all runs.
failed=""
for f in "$@"; do
  d=$(dirname "$f")
  [ "$d" = "." ] || ssh "$HOST" "mkdir -p $REMOTE/$d" || true
  if scp -q "$f" "$HOST:$REMOTE/$f" 2>/dev/null; then
    echo "  sent $f"
  else
    echo "  FAILED $f"
    failed="$failed $f"
  fi
done
if [ -n "$failed" ]; then
  echo "DEPLOY INCOMPLETE - these did not copy:$failed"
  exit 1
fi
ssh "$HOST" "cd $REMOTE && docker compose -p podbrief restart podbrief" >/dev/null 2>&1
echo "restarted"

# Deploys are per-file, so a file nobody names simply never ships - silently,
# with no error. sources/seed.py ran a version from 2026-08-18 and
# pipeline/feed_generator.py one from 2026-07-27 for weeks that way. Report what
# is STILL stale after every deploy so drift cannot accumulate unseen.
if [ -x "$(dirname "$0")/check-drift.sh" ]; then
  echo
  "$(dirname "$0")/check-drift.sh" "$HOST" | tail -n +2
fi
