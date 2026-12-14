#!/bin/bash
# One-time setup on the Mac mini. Usage:
#   cd ~/Documents/EdgeBoard && bash install.sh https://github.com/YOURNAME/edgeboard.git
set -e
REPO="$1"
SRC="$(cd "$(dirname "$0")" && pwd)"
RUN="$HOME/EdgeBoardRun"          # outside Documents so the background job isn't blocked by macOS privacy rules
PLIST="$HOME/Library/LaunchAgents/com.edgeboard.daily.plist"

if [ -z "$REPO" ]; then echo "Give your GitHub repo URL:  bash install.sh https://github.com/YOU/edgeboard.git"; exit 1; fi
command -v git >/dev/null || { echo "Installing Apple's command line tools (git + python3). Re-run this after it finishes."; xcode-select --install; exit 1; }
/usr/bin/python3 -c "import zoneinfo" || { echo "python3 too old"; exit 1; }

echo "1/4  Pushing the app to GitHub (a sign-in window or token prompt may appear the first time)"
cd "$SRC"
if [ ! -d .git ]; then git init -q -b main; fi
git add -A
git -c user.name="Edge Board" -c user.email="edgeboard@localhost" commit -q -m "Edge Board" || true
git remote remove origin 2>/dev/null || true
git remote add origin "$REPO"
git push -u origin main

echo "2/4  Making the run copy at $RUN"
[ -d "$RUN/.git" ] || git clone -q "$REPO" "$RUN"
git -C "$RUN" config user.name "Edge Board"
git -C "$RUN" config user.email "edgeboard@localhost"

echo "3/4  Scheduling 8:30 AM and 5:30 PM daily"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
 <key>Label</key><string>com.edgeboard.daily</string>
 <key>ProgramArguments</key><array><string>/bin/bash</string><string>$RUN/scripts/run_daily.sh</string></array>
 <key>StartCalendarInterval</key><array>
  <dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>30</integer></dict>
  <dict><key>Hour</key><integer>17</integer><key>Minute</key><integer>30</integer></dict>
 </array>
 <key>StandardOutPath</key><string>$RUN/logs/launchd.log</string>
 <key>StandardErrorPath</key><string>$RUN/logs/launchd.log</string>
</dict></plist>
PL
mkdir -p "$RUN/logs"
launchctl bootout gui/$(id -u) "$PLIST" 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$PLIST"

echo "4/4  First run now"
/bin/bash "$RUN/scripts/run_daily.sh"
tail -n 12 "$RUN/logs/run.log"
echo
echo "Done. Turn on GitHub Pages: repo Settings > Pages > Branch: main / root."
echo "Your app will be at https://<your-github-name>.github.io/<repo-name>/"
