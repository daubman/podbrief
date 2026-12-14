#!/usr/bin/env bash
# Compare every local source file against production.
#
# Deploys are per-file scp (see safe-deploy.sh), so a file nobody remembers to
# send simply never ships - silently, with no error. That is how
# sources/seed.py and pipeline/feed_generator.py ended up running versions from
# 2026-07-27 and 2026-08-18 while the working tree had moved on. Both happened
# to be inert; the next one might not be.
#
# Usage: DEPLOY_HOST=192.0.2.10 DEPLOY_REMOTE=/opt/podbrief scripts/check-drift.sh [host]
set -uo pipefail

# Per-install deploy target lives in a gitignored .deploy.env so the public
# scripts carry no host. Copy .deploy.env.example to .deploy.env and fill in.
[ -f "$(dirname "$0")/../.deploy.env" ] && . "$(dirname "$0")/../.deploy.env"
if [ $# -gt 0 ]; then
  HOST="$1"
else
  HOST="${DEPLOY_HOST:?set DEPLOY_HOST or pass a host}"
fi
REMOTE="${DEPLOY_REMOTE:?set DEPLOY_REMOTE}"

echo "Comparing working tree against ${HOST}:${REMOTE}"
drift=0; missing=0; total=0

# Every source file we would ever deploy, tracked or not - most of this pipeline
# is untracked, so a git-only sweep would miss it.
# .json matters too: sources/entity_bootstrap.json carries the alias, blocked
# and relationship tables. Leaving it out meant an alias change reported
# "nothing to deploy" - the checker silently exempting a file it should watch.
files=$(find . -type f \( -name '*.py' -o -name '*.html' -o -name '*.json' \) \
        -not -path './.venv/*' -not -path './.git/*' -not -path './tests/*' \
        -not -path './node_modules/*' -not -path './data/*' \
        -not -name 'package-lock.json' -not -name 'package.json' | sed 's|^\./||' | sort)

# ONE ssh call for every checksum. Doing it per file meant 54 round trips and
# well over two minutes, and safe-deploy runs this after every deploy.
remote_sums=$(printf '%s\n' $files \
  | ssh "$HOST" "cd ${REMOTE} && xargs -d '\n' md5sum 2>/dev/null" \
  | awk '{sum=$1; $1=""; sub(/^ +/,""); print $0"\t"sum}')

for f in $files; do
  total=$((total+1))
  local_sum=$(md5 -q "$f" 2>/dev/null || md5sum "$f" 2>/dev/null | cut -d' ' -f1)
  remote_sum=$(printf '%s\n' "$remote_sums" | awk -F'\t' -v k="$f" '$1==k {print $2; exit}')
  if [ -z "$remote_sum" ]; then
    echo "  NOT DEPLOYED  $f"
    missing=$((missing+1))
  elif [ "$local_sum" != "$remote_sum" ]; then
    echo "  DIFFERS       $f"
    drift=$((drift+1))
  fi
done

echo
echo "  $total files checked - $drift differ, $missing never deployed"
[ $((drift+missing)) -eq 0 ] && echo "  production matches the working tree"
exit 0
