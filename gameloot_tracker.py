#!/usr/bin/env python3
"""
GameLoot PS4/PS5 price history tracker.

    python gameloot_tracker.py                 # fetch prices, save, send alerts, rebuild dashboard
    python gameloot_tracker.py --build         # only rebuild the dashboard from saved data
    python gameloot_tracker.py --test-alert    # send a test Telegram message

Standard library only. Files:
    data/products.csv   one row per listing (name, platform, condition, link)
    data/changes.csv    price/stock history, one row each time a listing's price or stock changes
    data/runs.csv       times the tracker ran (every 15 minutes)
    data/alerts.csv     last price you were alerted at, per listing (prevents repeat alerts)
    docs/index.html     the dashboard (served by GitHub Pages, or open it locally)
    watchlist.json      what to alert on (edit this)

Telegram: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (GitHub secrets or environment variables).
"""
import argparse
import csv
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
DASH_PATH = os.path.join(HERE, "docs", "index.html")
WATCH_PATH = os.path.join(HERE, "watchlist.json")
TEMPLATE_PATH = os.path.join(HERE, "dashboard_template.html")

API = os.environ.get("GAMELOOT_API", "https://gameloot.in/wp-json/wc/store/v1/products")
PAGE_DELAY = float(os.environ.get("GAMELOOT_PAGE_DELAY", "1"))
CATEGORIES = {"ps5": "PS5", "ps4": "PS4"}
SKIP_CATS = {"ps4-consoles", "ps5-consoles", "ps4-accessories", "ps5-accessories"}
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
ABSENT = -1  # stock value meaning "no longer listed on the site"


# ================================================================ fetching
def http_get(url, retries=3):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read(), {k.lower(): v for k, v in r.headers.items()}
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"GET failed after {retries} tries: {url}: {last}")


def fetch_category(slug):
    out, page, pages = [], 1, 1
    while page <= pages:
        qs = urllib.parse.urlencode({"category": slug, "per_page": 100, "page": page})
        body, headers = http_get(f"{API}?{qs}")
        pages = int(headers.get("x-wp-totalpages") or 1)
        out.extend(json.loads(body))
        page += 1
        time.sleep(PAGE_DELAY)
    return out


def condition_of(p):
    for a in p.get("attributes", []):
        if a.get("name", "").lower() == "condition":
            terms = [t.get("name") for t in a.get("terms", [])]
            if terms:
                return terms[0]
    cats = {c.get("slug") for c in p.get("categories", [])}
    return "Pre-owned" if "pre-owned" in cats else "New" if "new" in cats else "Other"


def to_int(v):
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return None


def fetch_all():
    rows = {}
    for slug, platform in CATEGORIES.items():
        for p in fetch_category(slug):
            if {c.get("slug") for c in p.get("categories", [])} & SKIP_CATS:
                continue
            pr = p.get("prices", {})
            scale = 10 ** int(pr.get("currency_minor_unit") or 0)
            price, regular = to_int(pr.get("price")), to_int(pr.get("regular_price"))
            if price is None:
                continue
            imgs = p.get("images") or []
            rows[p["id"]] = {
                "id": p["id"], "name": p.get("name", "").strip(), "platform": platform,
                "condition": condition_of(p), "url": p.get("permalink", ""),
                "image": (imgs[0].get("thumbnail") or imgs[0].get("src") or "") if imgs else "",
                "price": price // scale, "regular": (regular // scale) if regular else None,
                "in_stock": 1 if p.get("is_in_stock") else 0,
            }
    return list(rows.values())


# ================================================================ storage
# History is kept as change points only: a listing gets a new row when its price,
# MRP or stock changes (or it disappears from the site). This stays small and fast
# no matter how often the tracker runs.
P_COLS = ["id", "name", "platform", "condition", "url", "image", "first_seen", "last_seen"]


def _read(name):
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _write(name, header, rows):
    os.makedirs(DATA, exist_ok=True)
    tmp = os.path.join(DATA, name + ".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    os.replace(tmp, os.path.join(DATA, name))


def _n(v):
    return None if v in ("", None) else int(v)


class Store:
    def __init__(self):
        self.products = {}  # id -> dict of P_COLS
        self.hist = {}      # id -> [[t, price, regular, stock], ...] change points, oldest first
        self.runs = []      # snapshot keys, "YYYY-MM-DD HH:MM" (IST)
        self.alerts = {}    # id -> (price, t) last price we alerted at

    @classmethod
    def load(cls):
        s = cls()
        for r in _read("products.csv"):
            s.products[int(r["id"])] = {**r, "id": int(r["id"])}
        for r in _read("changes.csv"):  # file is sorted by time
            s.hist.setdefault(int(r["id"]), []).append(
                [r["date"], _n(r["price"]), _n(r["regular"]), int(r["in_stock"])])
        s.runs = sorted(r["date"] for r in _read("runs.csv"))
        for r in _read("alerts.csv"):
            s.alerts[int(r["id"])] = (int(r["price"]), r["date"])
        return s

    def save(self):
        _write("products.csv", P_COLS, ([p[c] for c in P_COLS] for p in
                                        sorted(self.products.values(), key=lambda p: p["id"])))
        rows = [(pt[0], pid, *("" if v is None else v for v in pt[1:]))
                for pid, pts in self.hist.items() for pt in pts]
        rows.sort(key=lambda x: (x[0], x[1]))  # time order: new rows land at the end, git diffs stay small
        _write("changes.csv", ["date", "id", "price", "regular", "in_stock"], rows)
        _write("runs.csv", ["date"], ([r] for r in self.runs))
        _write("alerts.csv", ["id", "price", "date"],
               ((pid, p, t) for pid, (p, t) in sorted(self.alerts.items())))

    def snapshot(self, rows, now):
        if now in self.runs:  # re-running the same slot replaces it
            for pts in self.hist.values():
                while pts and pts[-1][0] == now:
                    pts.pop()
        seen = set()
        for r in rows:
            pid = r["id"]
            seen.add(pid)
            meta = self.products.get(pid)
            self.products[pid] = {"id": pid, "name": r["name"], "platform": r["platform"],
                                  "condition": r["condition"], "url": r["url"], "image": r["image"],
                                  "first_seen": meta["first_seen"] if meta else now, "last_seen": now}
            state = [r["price"], r["regular"], r["in_stock"]]
            pts = self.hist.setdefault(pid, [])
            if not pts or pts[-1][1:] != state:
                pts.append([now, *state])
        for pid, pts in self.hist.items():  # listings that vanished from the site
            if pid not in seen and pts and pts[-1][3] != ABSENT:
                pts.append([now, None, None, ABSENT])
        if now not in self.runs:
            self.runs.append(now)
            self.runs.sort()


# ================================================================ analysis
def base_title(name):
    return re.sub(r"\s+", " ", re.sub(r"\((pre-?owned|used)\)", "", name, flags=re.I)).strip()


def stats(store, pid):
    pts = [x for x in store.hist.get(pid, []) if x[3] != ABSENT]
    if not pts:
        return None
    meta = store.products[pid]
    cur = pts[-1]
    instock = [x for x in pts if x[3] == 1]
    pool = instock or pts
    low, high = min(x[1] for x in pool), max(x[1] for x in pool)
    changed = prev_price = None
    for a, b in zip(pts, pts[1:]):
        if b[1] != a[1]:
            changed, prev_price = b[0], a[1]
    d0 = dt.date.fromisoformat(meta["first_seen"][:10])
    d1 = dt.date.fromisoformat(meta["last_seen"][:10])
    return dict(price=cur[1], regular=cur[2], in_stock=cur[3], low=low, high=high,
                low_date=max(x[0] for x in pool if x[1] == low), days=(d1 - d0).days + 1,
                changed=changed, prev_price=prev_price)
DEFAULT_WATCHLIST = {
    "_help": [
        "all_games: a digest of any in-stock PS4/PS5 listing that hits a new all-time low.",
        "  min_drop_pct = how far below its previous low it must fall.",
        "items: specific games. 'match' = words that must all be in the title (case-insensitive),",
        "  or 'id' = exact GameLoot product id. Optional: platform (PS4/PS5), condition (New/Pre-owned),",
        "  target = alert when in-stock price <= target. Items alert on any new low, with no minimums.",
    ],
    "all_games": {"enabled": True, "min_drop_pct": 5, "platforms": ["PS4", "PS5"]},
    "items": [],
}


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def ensure_watchlist():
    if not os.path.exists(WATCH_PATH):
        with open(WATCH_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_WATCHLIST, f, indent=2)


def matches(item, p):
    if "id" not in item and "match" not in item:
        return False
    if "id" in item and int(item["id"]) != p["id"]:
        return False
    if "match" in item and not all(w in p["name"].lower() for w in item["match"].lower().split()):
        return False
    if item.get("platform") and item["platform"].upper() != p["platform"].upper():
        return False
    if item.get("condition") and item["condition"].lower() != p["condition"].lower():
        return False
    return True


def watched_ids(products, watch):
    ids = {}
    for item in watch.get("items", []):
        for p in products.values():
            if matches(item, p):
                ids.setdefault(p["id"], item)
    return ids


def check_alerts(store, now):
    watch = load_json(WATCH_PATH, DEFAULT_WATCHLIST)
    wids = watched_ids(store.products, watch)
    allg = watch.get("all_games") or {}
    all_on = allg.get("enabled", False)
    min_drop = float(allg.get("min_drop_pct", 5))
    plats = {x.upper() for x in allg.get("platforms", ["PS4", "PS5"])}

    watched, general = [], []
    for pid, p in store.products.items():
        item = wids.get(pid)
        if item is None and not all_on:
            continue
        pts = store.hist.get(pid, [])
        if not pts or p["last_seen"] != now or pts[-1][3] != 1:
            # not listed or out of stock now: reset, so coming back at a good price alerts again
            store.alerts.pop(pid, None)
            continue
        price = pts[-1][1]
        earlier = [x[1] for x in pts[:-1] if x[3] == 1]
        prev_low = min(earlier) if earlier else None
        reasons = []
        if item is not None:
            t = item.get("target")
            if t is not None and price <= int(t):
                reasons.append(f"at/below your target Rs.{int(t):,}")
            if prev_low and price < prev_low:
                reasons.append(f"new all-time low (was Rs.{prev_low:,})")
        elif p["platform"].upper() in plats and prev_low and price <= prev_low * (1 - min_drop / 100):
            reasons.append(f"new low, {round((1 - price / prev_low) * 100)}% under previous low Rs.{prev_low:,}")
        if not reasons:
            store.alerts.pop(pid, None)
            continue
        sent = store.alerts.get(pid)
        if sent and price >= sent[0]:
            continue  # already alerted at this price or lower; only re-alert on a further drop
        store.alerts[pid] = (price, now)
        drop = (1 - price / prev_low) if prev_low else 0
        (watched if item is not None else general).append((p, price, reasons, drop))
    general.sort(key=lambda a: -a[3])
    return watched, general


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def telegram(text):
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return False
    ok = True
    chunks, cur = [], ""
    for block in text.split("\n\n"):  # Telegram caps messages at 4096 chars
        if len(cur) + len(block) > 3800:
            chunks.append(cur)
            cur = ""
        cur += block + "\n\n"
    chunks.append(cur)
    for c in chunks:
        if not c.strip():
            continue
        data = urllib.parse.urlencode({"chat_id": chat, "text": c.strip(), "parse_mode": "HTML",
                                       "disable_web_page_preview": "true"}).encode()
        try:
            urllib.request.urlopen(urllib.request.Request(
                f"https://api.telegram.org/bot{token}/sendMessage", data=data), timeout=30).read()
        except Exception as e:  # noqa: BLE001
            print(f"Telegram send failed: {e}", file=sys.stderr)
            ok = False
    return ok


def line(p, price, reasons):
    label = p["name"] if p["condition"].lower() in p["name"].lower() else f"{p['name']} ({p['condition']})"
    return f"<b>{esc(label)}</b>: Rs.{price:,}\n{'; '.join(reasons)}\n{p['url']}"


def send_alerts(watched, general):
    if not watched and not general:
        print("No alerts this run.")
        return
    parts = []
    if watched:
        parts.append("<b>🎯 Watchlist</b>")
        parts += [line(*a[:3]) for a in watched]
    if general:
        cap = 25
        parts.append(f"<b>📉 New lows across PS4/PS5 ({len(general)})</b>")
        parts += [line(*a[:3]) for a in general[:cap]]
        if len(general) > cap:
            parts.append(f"+{len(general) - cap} more on the dashboard.")
    url = os.environ.get("DASHBOARD_URL")
    if url:
        parts.append(f"Dashboard: {url}")
    msg = "\n\n".join(parts)
    print(re.sub(r"<[^>]+>", "", msg))
    if not telegram(msg):
        print("(Telegram not configured or failed; alert printed only.)")


# ================================================================ dashboard
def build_dashboard(store):
    wids = watched_ids(store.products, load_json(WATCH_PATH, DEFAULT_WATCHLIST))
    t0 = dt.datetime.fromisoformat(store.runs[0]) if store.runs else None

    def slot(t):  # compact time: number of 15-minute steps since the first check
        return int((dt.datetime.fromisoformat(t) - t0).total_seconds() // 900)
    out = []
    for pid, p in store.products.items():
        s = stats(store, pid)
        if not s:
            continue
        item = wids.get(pid)
        out.append({"id": pid, "n": p["name"], "b": base_title(p["name"]), "pl": p["platform"],
                    "c": p["condition"], "u": p["url"], "img": p["image"], "fs": p["first_seen"],
                    "ls": p["last_seen"], "w": 1 if item else 0, "t": (item or {}).get("target"),
                    "h": [[slot(x[0]), x[1], x[3]] for x in store.hist[pid]], **s})
    runs = store.runs
    payload = {"generated": dt.datetime.now(IST).strftime("%d %b %Y, %H:%M IST"),
               "first": runs[0] if runs else "", "last": runs[-1] if runs else "",
               "ndays": len({r[:10] for r in runs}), "products": out}
    with open(TEMPLATE_PATH, encoding="utf-8") as f:
        html = f.read()
    html = html.replace("const D=__DATA__;", "const D=" + json.dumps(payload, separators=(",", ":")).replace("</", "<\\/") + ";")
    os.makedirs(os.path.dirname(DASH_PATH), exist_ok=True)
    with open(DASH_PATH, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"Dashboard written: {DASH_PATH} ({len(out)} listings, {len(runs)} checks over "
          f"{payload['ndays']} day(s))")


# ================================================================ main
def slot_now():
    """Current IST time rounded down to the 15-minute slot, e.g. '2026-12-12 13:45'."""
    n = dt.datetime.now(IST)
    return n.strftime("%Y-%m-%d %H:") + f"{n.minute // 15 * 15:02d}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build", action="store_true", help="only rebuild the dashboard")
    ap.add_argument("--test-alert", action="store_true", help="send a test Telegram message")
    ap.add_argument("--date", help="override snapshot time ('YYYY-MM-DD HH:MM'), for testing")
    a = ap.parse_args()

    ensure_watchlist()
    if a.test_alert:
        print("Sent." if telegram("✅ GameLoot tracker: test alert works.") else "Telegram not configured or failed.")
        return
    store = Store.load()
    if not a.build:
        now = a.date or slot_now()
        t0 = time.time()
        try:
            rows = fetch_all()
            if len(rows) < 200:
                raise RuntimeError(f"only {len(rows)} listings fetched; the site may have changed")
        except Exception as e:  # noqa: BLE001
            # warn on the first failed run, then once a day, so a blocked site doesn't spam you
            clock = dt.datetime.now(IST).replace(tzinfo=None)
            last = store.runs[-1] if store.runs else None
            first_fail = last and clock - dt.datetime.fromisoformat(last) <= dt.timedelta(minutes=40)
            if first_fail or (clock.hour == 10 and clock.minute < 15):
                telegram(f"⚠️ GameLoot tracker failed: {esc(str(e))[:500]}")
            raise SystemExit(f"Fetch failed: {e}")
        store.snapshot(rows, now)
        print(f"Saved {len(rows)} listings for {now} in {time.time() - t0:.0f}s")
        send_alerts(*check_alerts(store, now))
        store.save()
    build_dashboard(store)


if __name__ == "__main__":
    main()
