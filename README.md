# Edge Board

A personal Kalshi picks board. A static web app (index.html, app.js, styles.css) and a daily builder that runs on the Mac mini.

## How it works
- `scripts/build_picks.py` runs at 8:30 AM and 5:30 PM CT and does three things:
  - pulls the DraftKings moneylines from ESPN and removes the bookmaker margin to get the fair price
  - pulls ESPN Analytics win projections (FPI for football, BPI for college basketball) as the model
  - pulls live Kalshi asks and subtracts Kalshi's fee
- A game is a **Lean** when the model beats the price by 2.5 points or more after the fee, and a **Value** at 4 points or more. You can change those thresholds in `config.json`.
- **NHL:** ESPN publishes no hockey model, so NHL games stay Pass unless you add a manual override.
- `scripts/run_daily.sh` commits the new `data/picks.json` and pushes it to GitHub. GitHub Pages then serves the app.

## Manual overrides (goalies, injuries)
Edit `data/overrides.json` in `~/EdgeBoardRun` or on github.com. Each entry is keyed by the ESPN game id, and any field you set wins over the automatic pick:
```json
{"date":"2026-12-14","notes":"Goalies per Edgehalla as of 9 AM.",
 "games":{"401892906":{"modelAway":40,"modelHome":60,"rating":"Lean","pick":"Flames to win","buyAt":36,"note":"Cooley starts."}}}
```

## Files on the Mac
- `~/Documents/EdgeBoard`: the original copy.
- `~/EdgeBoardRun`: the copy the scheduler runs. It lives outside Documents because macOS blocks background jobs from reading Documents. The log is at `~/EdgeBoardRun/logs/run.log`.
- Run it by hand: `bash ~/EdgeBoardRun/scripts/run_daily.sh`
- Stop the schedule: `launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.edgeboard.daily.plist`
