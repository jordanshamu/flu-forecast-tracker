#!/usr/bin/env bash
# Commit whatever a job changed under the given paths, then push, retrying if another run
# pushed in between. Automated commits are made as github-actions[bot].
#   usage: commit-and-push.sh "message" path [path ...]
set -euo pipefail
message="$1"
shift
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for path in "$@"; do
  if [ -e "$path" ]; then git add -A -- "$path"; fi
done
if git diff --cached --quiet; then
  echo "nothing to commit"
  exit 0
fi
# A committed forecast is only ever added, never changed, deleted or renamed. CI checks the
# whole history, but CI does not run on pushes made by workflows, so check here too.
changed=$(git diff --cached --name-status --diff-filter=MDR -- forecasts shadow rehearsals)
if [ -n "$changed" ]; then
  echo "refusing to commit: these committed forecast files would change:" >&2
  echo "$changed" >&2
  exit 1
fi
git commit -q -m "$message"
for attempt in 1 2 3; do
  if git pull --rebase -q origin main && git push -q origin HEAD:main; then
    git log -1 --format='pushed %H'
    exit 0
  fi
  sleep $((attempt * 10))
done
echo "push failed after 3 attempts" >&2
exit 1
