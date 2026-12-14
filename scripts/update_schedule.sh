#!/bin/bash
# Rewrites the Mac's schedule: 8:30 AM, then every 30 min from 10:00 AM to 11:30 PM CT.
RUN="$HOME/EdgeBoardRun"
PLIST="$HOME/Library/LaunchAgents/com.edgeboard.daily.plist"
TIMES='  <dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>30</integer></dict>'
for h in $(seq 10 23); do for m in 0 30; do
  TIMES="$TIMES
  <dict><key>Hour</key><integer>$h</integer><key>Minute</key><integer>$m</integer></dict>"
done; done
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
 <key>Label</key><string>com.edgeboard.daily</string>
 <key>ProgramArguments</key><array><string>/bin/bash</string><string>$RUN/scripts/run_daily.sh</string></array>
 <key>StartCalendarInterval</key><array>
$TIMES
 </array>
 <key>StandardOutPath</key><string>$RUN/logs/launchd.log</string>
 <key>StandardErrorPath</key><string>$RUN/logs/launchd.log</string>
</dict></plist>
PL
plutil -lint "$PLIST" && launchctl bootout gui/$(id -u) "$PLIST" 2>/dev/null; launchctl bootstrap gui/$(id -u) "$PLIST" && echo "Schedule updated: 8:30 AM, then every 30 min 10 AM-11:30 PM"
