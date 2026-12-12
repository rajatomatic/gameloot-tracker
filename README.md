# GameLoot PS4/PS5 Price Tracker

Every 15 minutes, GitHub Actions records the price and stock status of every PS4 and PS5 game on gameloot.in, about 1,860 new and pre-owned listings. It keeps the full history in this repo, publishes a dashboard on GitHub Pages, and sends you a Telegram message when prices hit new lows.

## One-time setup (about 10 minutes)

**1. Create the repo.** On GitHub, create a new **public** repository (for example `gameloot-tracker`). It has to be public because GitHub Pages is free only for public repos on the free plan. Upload everything in this folder, including the `.github` folder. You can drag the folder contents into "uploading an existing file", or use `git push`.

**2. Create the Telegram bot.** In Telegram, message **@BotFather**, send `/newbot` and follow the prompts. It gives you a **bot token**. Open your new bot and send it any message. Then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy the number at `"chat":{"id": ...}`. That number is your **chat ID**.

**3. Add the secrets.** In the repo, go to **Settings → Secrets and variables → Actions → New repository secret** and add both:
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

**4. Turn on the dashboard.** Go to **Settings → Pages**. Under Source, pick "Deploy from a branch", choose branch `main` and folder `/docs`, then save.

**5. Do the first run.** Go to **Actions → GameLoot price check → Run workflow** and tick "Also send a Telegram test message". The run takes about a minute. You should get the test message on Telegram, and a minute or two later the dashboard goes live at `https://<your-username>.github.io/gameloot-tracker/`.

After this, it runs by itself every 15 minutes. GitHub often delays or skips frequent scheduled runs when its servers are busy, so in practice checks may land every 15–30 minutes. That's harmless; history just has a slightly wider gap.

## How alerts work

Alerts are set in `watchlist.json`, which you can edit directly on GitHub.

- **all_games** (on by default): a digest of any in-stock game that drops at least 5% below its previous lowest price. Alerts start from the second check onward. Set `min_drop_pct` to `0` to be told about every drop, however small.
- **items**: specific games you want to buy, which alert on any new low, with no minimums. For example:
  ```json
  "items": [
    {"match": "Ghost of Yotei", "platform": "PS5", "target": 3500},
    {"match": "Gran Turismo 7", "condition": "Pre-owned"}
  ]
  ```
  `match` is a set of words that must all appear in the title. `target` sends an alert as soon as the in-stock price is at or below that amount. In the dashboard, the **Copy watchlist entry** button on any game copies a ready-made line for you.

You won't be alerted twice for the same price. A listing alerts again only if its price drops further, or if it goes out of stock and comes back at a good price. If a run fails (for example, GameLoot blocks the request or changes its site), you get a Telegram warning and an email from GitHub.

## Reading the dashboard

- **In stock at lowest price** is the "buy now" list: games available today at the lowest price seen since tracking began.
- **Lowest seen** counts only days the game was in stock.
- Click any game to open its price chart. New and pre-owned copies of the same game are plotted together, so you can see which one is cheaper.

The history starts on your first run, because GameLoot doesn't publish past prices. Expect "lowest price" to mean something after a few weeks of data, and to really pay off after a sale cycle such as Republic Day or Days of Play.

## Files

| Path | What it is |
|---|---|
| `gameloot_tracker.py` | The tracker (Python 3, standard library only) |
| `dashboard_template.html` | Dashboard layout; the data is filled in on each run |
| `watchlist.json` | Your alert settings |
| `data/*.csv` | Price history, recorded only when something changes, so the repo stays small |
| `docs/index.html` | The generated dashboard |

## If GitHub gets blocked

The same script also runs on your own PC. Install Python, then run `python gameloot_tracker.py` every 15 minutes using Windows Task Scheduler, after setting `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` as environment variables. To view the dashboard, open `docs/index.html`.
