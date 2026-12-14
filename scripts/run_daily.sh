#!/bin/bash
# Run by launchd at 8:30 AM and 5:30 PM CT. Rebuilds picks and pushes them to GitHub Pages.
cd "$(dirname "$0")/.." || exit 1
mkdir -p logs
exec >> logs/run.log 2>&1
echo "==== $(date)"
git pull --rebase --autostash -q || echo "git pull failed (continuing with local copy)"
/usr/bin/python3 scripts/build_picks.py || { echo "BUILD FAILED"; exit 1; }
git add data
if git diff --cached --quiet; then echo "no changes"; exit 0; fi
git commit -q -m "picks $(date +%F\ %H:%M)"
git push -q && echo "pushed" || echo "PUSH FAILED"
