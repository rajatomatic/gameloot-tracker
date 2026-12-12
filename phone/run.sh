#!/data/data/com.termux/files/usr/bin/bash
# Runs every 15 minutes from cron on the phone: fetch prices, alert, save to GitHub.
cd "$HOME/gameloot-tracker" || exit 1
[ -f "$HOME/.gameloot.env" ] && . "$HOME/.gameloot.env"
echo "== $(date '+%F %T')"
git pull --rebase --autostash -q || echo "git pull failed"
python gameloot_tracker.py || exit 1
git add data docs watchlist.json
git diff --cached --quiet || git commit -qm "Prices $(date '+%F %H:%M')"
git push -q || echo "git push failed"
