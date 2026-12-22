#!/usr/bin/env python3
"""Shared engine of the trader-fx-* skills (forex versions of the trader-* skills).

It adds no trading logic of its own where one already exists: prices, news
calendar, strategies, sizing, account rules and paper fills all come from
forexsim.py, the simulator behind the Forex app, so a skill and the app say the
same thing on the same data. What is here: the pairs, the clock helpers, the
files, the exit plan's arithmetic and the paper account of the skills.

The skills keep everything in trader/fx/ in the working folder. They never
write the app's own files (trader/state/forex*.json): Test A and Test B are
not touched by a trade tried from a skill. No broker connection of any kind.

    trader/forex.json          the app's rules, read only (defaults if missing)
    trader/fx/config.json      your changes to those rules, for the skills only
    trader/fx/calendar.json    the news calendar, re-read at most once an hour
    trader/fx/account.json     the skills' own paper account
"""

import datetime
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import forexsim as fx  # noqa: E402

DIR = "trader/fx"
CONFIG = DIR + "/config.json"
CALENDAR = DIR + "/calendar.json"
ACCOUNT = DIR + "/account.json"
WATCHLIST = DIR + "/watchlist.json"
ENTRY = DIR + "/entry.json"
PLAN = DIR + "/plan.json"
ORDER = DIR + "/order.json"
RISK = DIR + "/risk.json"
ALERTS = DIR + "/alerts.json"

# every pair the engine can price in dollars (EURGBP is out: its profit is not in USD)
PAIRS = [p for p in fx.YAHOO if "USD" in p]
CURRENCIES = ("USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD")
STRATEGIES = {"trend": "trend + ritorno alla media", "london": "rottura del range asiatico"}
SKILL_RULES = {
    "enabled": True,                    # the app's pause button does not stop the skills
    "leverage": {"default": 30, "AUDUSD": 20, "NZDUSD": 20},   # EU retail limits (ESMA)
    "margin_max_pct": 50,               # never tie up more than this share of the balance
    "max_lots": None,
    "min_reward_risk": 1.0,
    "max_usd_risk_pct": 1.0,            # summed risk of trades that bet the same way on the dollar
}
STALE_MIN = 15       # a last price older than this is not a price to trade on
MIN_SPREADS = 4      # a stop closer than this many spreads is noise
FMT = "%Y-%m-%dT%H:%M:%SZ"

FxError = fx.FxError


# ---------------------------------------------------------------- small helpers

def run(main):
    """Run a skill's main(): readable errors, no traceback, UTF-8 output also on Windows."""
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    try:
        sys.exit(main() or 0)
    except KeyboardInterrupt:
        sys.exit(130)
    except (FxError, common.alerts().AlertError) as e:
        print("ERRORE: %s" % e, file=sys.stderr)
        sys.exit(1)


def common_args(p, offline="cartella con COPPIA.json e calendar.json salvati"):
    p.add_argument("--json", action="store_true", help="stampa JSON")
    p.add_argument("--now", help="ora di Roma \"2026-12-22 10:15\", oppure ...Z per UTC (per le prove)")
    p.add_argument("--offline", help=offline)


def show(doc):
    print(json.dumps(doc, indent=2, ensure_ascii=False))


def pair(text):
    """"eur/usd", "EURUSD=X", "usdjpy" -> "EURUSD"..."""
    p = re.sub(r"[^A-Z]", "", str(text).upper().replace("=X", ""))
    if p in PAIRS:
        return p
    if p[3:] + p[:3] in PAIRS:
        raise FxError("%s si scrive %s: comprare uno è vendere l'altro" % (p, p[3:] + p[:3]))
    raise FxError("coppia non gestita: %s (uso %s)" % (text, ", ".join(PAIRS)))


def side(text):
    t = str(text).lower()
    if t in ("long", "buy", "compra"):
        return "long"
    if t in ("short", "sell", "vendi"):
        return "short"
    raise FxError("direzione non valida: %s (long o short)" % text)


def dec(p):
    return 3 if p.endswith("JPY") else 5


def price_str(p, x):
    return "%.*f" % (dec(p), x)


def rome_to_utc(local):
    for off in (2, 1):
        utc = local - datetime.timedelta(hours=off)
        if fx.rome(utc) == local:
            return utc
    return local - datetime.timedelta(hours=1)   # the hour that does not exist in March


def parse_now(text=None):
    """ISO time -> naive UTC. Without an offset it is Rome time."""
    if not text:
        return common.utcnow()
    try:
        t = datetime.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        raise FxError("ora non valida: %s (esempio \"2026-12-22 10:15\")" % text)
    return (t - t.utcoffset()).replace(tzinfo=None) if t.tzinfo else rome_to_utc(t)


def stamp(text):
    return datetime.datetime.strptime(text, FMT)


def rome_str(utc):
    return fx.rome(utc).strftime("%d/%m %H:%M")


def read(path, what):
    doc = common.read_json(path)
    if doc is None:
        raise FxError("manca %s: %s" % (path, what))
    return doc


# ---------------------------------------------------------------- rules, calendar, prices

def rules():
    r = fx.load_rules()
    r.update(SKILL_RULES)
    r["name"] = "Conto di prova delle skill forex"
    r.update(common.read_json(CONFIG, {}) or {})
    return r


def calendar(now, offline=None):
    """The week's calendar through forexsim. cal["ok"] is False when it could not be read:
    then nobody can say that no news is coming, and trader-fx-risk blocks."""
    state = {"calendar": common.read_json(CALENDAR, {"events": [], "fetched": None})}
    if state["calendar"].get("error"):
        state["calendar"]["fetched"] = None      # the last try failed: try again now
    cal = fx.refresh_calendar(state, now, offline)
    cal["ok"] = bool(cal.get("events")) and not cal.get("error")
    if not offline:
        common.write_json(CALENDAR, cal)
    return cal


def upcoming(cal, now, hours, curs=CURRENCIES, impacts=("High",), back_hours=0):
    lo, hi = now - datetime.timedelta(hours=back_hours), now + datetime.timedelta(hours=hours)
    return [e for e in cal.get("events", [])
            if e["cur"] in curs and e["impact"] in impacts and lo <= stamp(e["utc"]) <= hi]


def bars(p, offline=None, days=5, interval="5m"):
    """Yahoo bars. 5 days of 5-minute bars go through forexsim; longer ranges ask the same endpoint."""
    if days == 5 and interval == "5m":
        out = fx.fetch_bars(p, offline)
    elif offline:
        name = "%s-%s-%dd.json" % (p, interval, days)
        try:
            with open(os.path.join(offline, name), encoding="utf-8") as fh:
                out = fx.parse_bars(fh.read())
        except FileNotFoundError:
            raise FxError("offline: manca %s" % name)
    else:
        al, out, last = common.alerts(), None, None
        for host in al.YAHOO_HOSTS:
            code, text = al._get("https://%s/v8/finance/chart/%s?range=%dd&interval=%s" % (
                host, fx.YAHOO[p], days, interval))
            if code == 200:
                out = fx.parse_bars(text)
                break
            last = code
        if out is None:
            raise FxError("Yahoo ha risposto HTTP %s per %s" % (last, p))
    if not out:
        raise FxError("nessun prezzo per %s" % p)
    return out


def known(bs, now):
    """The bars that had started by `now` (so --now on saved data can't see the future)."""
    return [b for b in bs if b["t"] <= now]


def last_price(p, bs, now):
    """The latest price, refused when the market is closed or the data is old."""
    if not fx.fx_open(now):
        raise FxError("il mercato forex è chiuso (riapre domenica alle 23:00, ora di Roma)")
    bs = known(bs, now)
    if not bs:
        raise FxError("nessun prezzo per %s" % p)
    age = (now - bs[-1]["t"]).total_seconds() / 60
    if age > STALE_MIN:
        raise FxError("l'ultimo prezzo di %s è di %d minuti fa: troppo vecchio per decidere" % (p, age))
    return bs[-1]["c"]


def signals(p, bs, now, cal, r):
    """Both strategies of the app on one pair, with the news filter on top."""
    bs = known(bs, now)
    b15 = fx.completed(fx.resample(bs), now)
    ev = fx.news_near(cal, p, now, r["news_block_min"], r["news_block_min"], r["news_impacts"])
    out = {}
    for name in STRATEGIES:
        s = fx.signal_trend(p, b15) if name == "trend" else fx.signal_london(p, bs, b15, now)
        if s.get("status") == "segnale":
            if ev:
                s = dict(s, status="bloccato dalla notizia: %s %s" % (ev["cur"], ev["title"]))
            elif not fx.can_enter(now, r):
                s = dict(s, status="segnale fuori orario (%s-%s)" % (r["trade_from"], r["trade_to"]))
        out[name] = s
    return out


# ---------------------------------------------------------------- the exit plan

def plan(p, sd, price, r, stop_dist=None, stop=None, target_r=None, target=None):
    """Entry, stop and target exactly as forexsim opens a trade: the spread is paid on the way in,
    the stop is `stop_dist` from the mid price, the target is R times the whole risk."""
    sgn = 1 if sd == "long" else -1
    sp, d = fx.spread(p, r), dec(p)
    if stop is not None:
        stop_dist = (price - stop) * sgn
    if stop_dist is None or stop_dist <= 0:
        raise FxError("lo stop deve stare %s l'entrata" % ("sotto" if sgn > 0 else "sopra"))
    if stop_dist < MIN_SPREADS * sp:
        raise FxError("stop troppo vicino: %.1f pip con uno spread di %.1f (servono almeno %.1f pip)" % (
            stop_dist / fx.pip(p), sp / fx.pip(p), MIN_SPREADS * sp / fx.pip(p)))
    entry, dist = price + sgn * sp, stop_dist + sp
    if target is not None:
        target_r = (target - entry) * sgn / dist
        if target_r <= 0:
            raise FxError("il target deve stare %s l'entrata" % ("sopra" if sgn > 0 else "sotto"))
    elif target_r is None:
        target_r = fx.target_r(r)
    if target_r <= 0:
        raise FxError("il target deve essere maggiore di 0R")
    return {"pair": p, "side": sd, "price": round(price, d), "entry": round(entry, d),
            "stop": round(entry - sgn * dist, d), "target": round(entry + sgn * target_r * dist, d),
            "stop_dist": stop_dist, "target_r": round(target_r, 4),
            "stop_pips": round(dist / fx.pip(p), 1), "target_pips": round(target_r * dist / fx.pip(p), 1),
            "spread_pips": round(sp / fx.pip(p), 1)}


def check_age(doc, now, minutes, what):
    age = (now - stamp(doc["created"])).total_seconds() / 60
    if age > minutes or age < 0:
        return "%s è di %d minuti fa (valgono %d minuti)" % (what, age, minutes)
    return None


def order_id(o):
    """Fingerprint of exactly what would be traded: change a number and the risk check is void."""
    key = [o["pair"], o["side"], o["units"], o["entry"], o["stop"], o["target"], o["created"]]
    return hashlib.sha256(json.dumps(key).encode()).hexdigest()[:12]


def margin(p, units, price, r):
    lev = r["leverage"] if isinstance(r["leverage"], dict) else {"default": r["leverage"]}
    usd = units * price if p.endswith("USD") else units
    return usd / float(lev.get(p, lev.get("default", 30)))


def loss_at(p, sd, units, entry, exit_, r):
    """Dollars lost (positive) from entry to exit_, commission included."""
    return -fx.pnl_usd(p, sd, units, entry, exit_) + r["commission_per_lot"] * units / 100000


# ---------------------------------------------------------------- the skills' paper account

def account(r, now):
    return common.read_json(ACCOUNT) or fx.new_state(r, now)


def update_account(state, r, bars_by_pair, cal, now):
    """Bring the paper account up to `now`. The skills run only when asked, so the time since the last
    look is replayed in 5-minute steps through forexsim.tick: stops, targets, news exits, the evening
    flat and the daily brake happen when they would have happened, not when somebody looks."""
    only = dict(r, pairs=[])       # manage what is open, never look for new entries
    closed = []
    t = stamp(state.get("checked") or common.iso_z(now))
    step = datetime.timedelta(minutes=5)
    while state["positions"] and t + step < now:
        t += step
        seen = {p: [b for b in bs if b["t"] + step <= t] for p, bs in bars_by_pair.items()}
        closed += fx.tick(state, only, seen, cal, t)["closed"]
    closed += fx.tick(state, only, {p: known(bs, now) for p, bs in bars_by_pair.items()}, cal, now)["closed"]
    return closed


def refresh_account(r, cal, now, offline=None):
    """Load, bring up to date and save. Returns (state, closed)."""
    state = account(r, now)
    old = [stamp(p["checked"]) for p in state["positions"]]
    days = 60 if old and now - min(old) > datetime.timedelta(days=3) else 5
    bs = {p["pair"]: bars(p["pair"], offline, days) for p in state["positions"]}
    closed = update_account(state, r, bs, cal, now)
    common.write_json(ACCOUNT, state)
    return state, closed


def usd_side(p, sd):
    """+1 when the trade wins with a stronger dollar, -1 when it wins with a weaker one."""
    return (1 if sd == "long" else -1) * (1 if p.startswith("USD") else -1)
