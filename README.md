# TradingLab cloud alerts

Runs on GitHub Actions every ~10 minutes (even when your laptop is off). Scans the coins and stocks in `config.json` on
live 1-minute prices and sends **STRONG short-term BUY/SELL** alerts to your phone via ntfy. Read-only: no broker, no trading.

## Setup (Claude Code can do this for you: say "set up the cloud alerts")
0. Move the workflow into place: `mkdir -p .github/workflows && mv workflow-scan.yml .github/workflows/scan.yml`
1. `brew install gh` (if missing) → `gh auth login` (log in to GitHub in the browser).
2. From this folder: `git init -b main && git add . && git commit -m "TradingLab cloud alerts"`
3. `gh repo create tradinglab-cloud --public --source . --push`
   (public = unlimited free Actions minutes; your ntfy channel stays secret as a repository secret)
4. `gh secret set NTFY_TOPIC --body "<your topic from code/notify_config.json>"`
5. `gh workflow run scan.yml` → you should get alerts whenever there's a strong signal.

## Change it
- Coins / stocks / timeframes / fee / cooldown → edit `config.json`, commit, push.
- Pause it: GitHub → repo → Actions → TradingLab cloud alerts → ··· → Disable workflow.
- Track record of the cloud signals is kept in `state.json` and quoted in every alert.
