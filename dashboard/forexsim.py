#!/usr/bin/env python3
"""Automatic forex paper trading (forexsim), with a news filter.

A simulated forex account with prop-firm style rules (FTMO-like: 10 % target,
5 % daily loss, 10 % max loss). Every 5 minutes it reads free Yahoo 5-minute
bars for the major pairs and the ForexFactory economic calendar, then:

  * strategy "trend"  (A): 15-minute trend + pullback to the 20 EMA,
                           stop 1.5 ATR, target 2R;
  * strategy "london" (B): breakout of the Asian range (01:00-08:00 Rome)
                           between 08:00 and 11:00 Rome, stop at the middle
                           of the range, target 2R;
  * the news filter: no new trade on a pair from 30 minutes before to 30
    minutes after a high-impact release for one of its two currencies
    (central banks, CPI, NFP, GDP...), and open trades on that pair are
    closed 5 minutes before it;
  * every trade is flat by 21:30 Rome; nothing is held over the weekend.

With "confirm" on (the default) each signal becomes an order in MT5 terms
(BUY/SELL, lots, SL, TP) that waits 10 minutes for you to press Autorizza on
the dashboard, as you would on a manual MT5 account; with it off the
simulation enters by itself. Stops, targets and exits are always automatic.
It is paper money only and has no broker connection of any kind. Fills are approximate (free delayed
mid prices plus a fixed spread and commission).

    python3 dashboard/forexsim.py tick --json       # what the scheduler runs
    python3 dashboard/forexsim.py status
    python3 dashboard/forexsim.py approve --id 3    # authorize a waiting order
    python3 dashboard/forexsim.py reject --id 3
    python3 dashboard/forexsim.py test              # a practice order: same buttons, doesn't count
    python3 dashboard/forexsim.py report            # the trade diary: what worked and what did not
    python3 dashboard/forexsim.py pause | resume
    python3 dashboard/forexsim.py reset             # archive and start over

Two paper accounts run side by side on the same signals and the same news filter (--account a|b,
default a): Test A as above (target 2R, at most 2 open, 4 a day) and Test B, more trades with a closer
target (1R, at most 3 open, 8 a day), to see which pays better. Each has its own balance, trades,
days and brake; the pause button pauses both.

Files (in the working folder):
    trader/forex.json             the rules (edit freely)
    trader/state/forex.json       account, positions, trades, signals, calendar
    trader/forex-b.json           what Test B changes in those rules (edit freely)
    trader/state/forex-b.json     Test B's account
"""

import argparse
import contextlib
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

RULES_PATH = "trader/forex.json"
STATE_PATH = "trader/state/forex.json"
CALENDAR_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
YAHOO = {"EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "JPY=X", "AUDUSD": "AUDUSD=X",
         "USDCAD": "CAD=X", "USDCHF": "CHF=X", "NZDUSD": "NZDUSD=X", "EURGBP": "EURGBP=X"}

DEFAULT_RULES = {
    "name": "Forex automatico (simulato, regole tipo FTMO 10.000 $)",
    "enabled": True,
    "account_size": 10000, "profit_target_pct": 10, "daily_loss_pct": 5, "max_loss_pct": 10,
    "own_daily_stop_pct": 2.5,          # our own brake: stop for the day at half the firm's limit
    "risk_per_trade_pct": 0.5,
    "target_r": 2,                      # target at 2 times the risk
    "pairs": ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD"],
    "strategies": ["trend", "london"],
    "spread_pips": {"default": 1.2, "EURUSD": 0.8, "USDJPY": 1.0, "GBPUSD": 1.4},
    "commission_per_lot": 5.0,          # round trip, USD per 100,000 units
    "trade_from": "08:00", "trade_to": "18:00", "flat_at": "21:30",   # Rome time
    "max_open": 2, "max_trades_per_day": 4,
    "news_block_min": 30, "news_close_min": 5, "news_impacts": ["High"],
    # like a manual MT5 account: each signal becomes an order that waits for your "Autorizza"
    "confirm": True, "order_valid_min": 10,
    # one strategy per week (Rome dates, inclusive); outside these weeks "strategies" are all used
    "schedule": [{"from": "2026-12-21", "to": "2026-12-27", "strategies": ["trend"]},
                 {"from": "2026-12-28", "to": "2027-01-03", "strategies": ["london"]}],
    "note": ("Simulazione: nessun collegamento a broker. Regole ispirate a FTMO (dicembre 2026): "
             "verificale sul loro sito prima di comprare una sfida vera."),
}
# Test B: the same rules with these changes (trader/forex-b.json can change them again)
B_RULES = {"name": "Test B: più operazioni, target più vicino (1R)", "target_r": 1,
           "max_open": 3, "max_trades_per_day": 8}
# Test C: signals to place BY HAND on a Maven Instant Funding 5,000 $ account on MT5 (rules read on
# maventrading.com/challenges/instant, December 2026: no profit target; daily loss 2 % of equity, reset at
# 00:00 UTC; max loss 3 % trailing under the highest equity, open profit included; best day at most 20 % of
# the profit for a payout; news trading allowed; 1 % max risk open at once; no bots or copying: manual only).
# The paper account takes every signal by itself, so its numbers are the strategy's own; nothing is ever sent
# to Maven or to any broker.
C_RULES = {"name": "Test C · segnali da mettere a mano su Maven Instant 5.000 $",
           "account_size": 5000, "profit_target_pct": None, "daily_loss_pct": 2, "max_loss_pct": 3,
           "trailing_max_loss": True, "daily_reset": "utc", "own_daily_stop_pct": 1.5,
           "risk_per_trade_pct": 0.25, "risk_on_size": True,      # 0.25 % of 5,000 = 12.50 $ every trade
           "max_open_risk_pct": 1,                                # all open trades together risk at most 50 $
           "min_buffer_risk": 2,                                  # no signal when the limits are under 2 trades away
           "consistency_pct": 20, "target_r": 1, "strategies": ["maven"], "schedule": [],
           "trade_from": "08:00", "trade_to": "17:00", "max_open": 2, "max_trades_per_day": 3,
           "max_hold_min": 90,                                    # time stop: closed by hand after 90 minutes
           "news_ahead_min": 105,                                 # our own filter: no big release until 15 min after
           "confirm": False, "manual": True, "order_valid_min": 10,
           "note": ("Simulazione: i segnali vanno messi a mano su Maven. Regole Maven Instant lette sul loro sito "
                    "(dicembre 2026): ricontrollale prima di comprare.")}
# Candidate rule for Maven alerts: NOT an account, so the scheduler never runs it. forexbacktest.py tries it on
# the past; it may only become an account (and send notifications) if the numbers there are clearly positive.
PULLBACK_RULES = dict(C_RULES, **{
    "name": "Pullback M5 nel trend H1 (candidata per Maven)", "strategies": ["pullback"], "target_r": 1.3,
    "fixed_units": 1000,                                   # 0.01 lots: about 2 $ with a 20-pip stop
    "stop_pips_min": 10, "stop_pips_max": 25,
    "news_block_min": 60, "news_ahead_min": 60,
    "no_opposite_usd": True, "max_hold_min": 240})
ACCOUNTS = {"a": {"label": "Test A", "rules": RULES_PATH, "state": STATE_PATH},
            "b": {"label": "Test B", "rules": "trader/forex-b.json", "state": "trader/state/forex-b.json"},
            "c": {"label": "Test C", "rules": "trader/forex-c.json", "state": "trader/state/forex-c.json"}}


def state_path(acct="a"):
    if acct not in ACCOUNTS:
        raise FxError("conto sconosciuto: %s" % acct)
    return ACCOUNTS[acct]["state"]


NO_TRADE_DAYS = {"12-24", "12-25", "12-26", "12-31", "01-01"}   # thin holiday markets: no new trades


class FxError(Exception):
    pass


@contextlib.contextmanager
def locked(acct="a"):
    """One writer at a time on the account file: the scheduler's tick and the dashboard's Autorizza."""
    path = state_path(acct)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a") as fh:
        try:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX)
        except ImportError:   # Windows: no lock (the VPS is Linux)
            pass
        yield


def active_strategies(rules, now):
    day = rome(now).date().isoformat()
    for w in rules.get("schedule") or []:
        if w["from"] <= day <= w["to"]:
            return [x for x in w["strategies"] if x in rules["strategies"]]
    return list(rules["strategies"])


# ---------------------------------------------------------------- clock (Rome)

def _last_sunday(year, month):
    d = datetime.date(year, month, 31 if month in (3, 10) else 30)
    return d - datetime.timedelta(days=(d.weekday() + 1) % 7)


def rome(utc):
    """naive UTC -> naive Rome wall clock (EU summer time rule)."""
    y = utc.year
    start = datetime.datetime.combine(_last_sunday(y, 3), datetime.time(1))
    end = datetime.datetime.combine(_last_sunday(y, 10), datetime.time(1))
    return utc + datetime.timedelta(hours=2 if start <= utc < end else 1)


def _hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def _mins(local):
    return local.hour * 60 + local.minute


def fx_open(utc):
    """Forex trades from Sunday 23:00 to Friday 23:00 Rome (22:00 UTC in winter)."""
    r = rome(utc)
    wd = r.weekday()
    if wd == 5:
        return False
    if wd == 6:
        return _mins(r) >= 23 * 60
    if wd == 4:
        return _mins(r) < 23 * 60
    return True


def can_enter(utc, rules):
    r = rome(utc)
    if r.strftime("%m-%d") in NO_TRADE_DAYS or r.weekday() >= 5:
        return False
    return _hm(rules["trade_from"]) <= _mins(r) < _hm(rules["trade_to"])


def must_be_flat(utc, rules):
    r = rome(utc)
    return not fx_open(utc) or _mins(r) >= _hm(rules["flat_at"]) or r.weekday() >= 5


# ---------------------------------------------------------------- files

def load_rules(path=RULES_PATH, acct="a"):
    """The rules of Test A; for Test B the same rules with B_RULES and trader/forex-b.json on top."""
    r = dict(DEFAULT_RULES)
    r.update(common.read_json(path, {}) or {})
    if acct in ("b", "c"):
        r.update(B_RULES if acct == "b" else C_RULES)
        r.update(common.read_json(ACCOUNTS[acct]["rules"], {}) or {})
    r["account"] = acct
    return r


def target_r(rules):
    return float(rules.get("target_r") or 2)


def new_state(rules, now):
    return {"started": common.iso_z(now), "balance": float(rules["account_size"]), "status": "attiva",
            "status_reason": "", "positions": [], "closed": [], "curve": [[common.iso_z(now), rules["account_size"]]],
            "events": [], "days": {}, "signals": {}, "pending": [], "orders_log": [], "seen_bars": {}, "calendar": {"events": [], "fetched": None},
            "next_id": 1}


def load_state(rules, now, path=None):
    st = common.read_json(path or state_path(rules.get("account", "a")))
    return st if st else new_state(rules, now)


def _event(state, now, text):
    state["events"] = (state["events"] + [{"at": common.iso_z(now), "text": text}])[-200:]


def _r2(x):
    return round(float(x) + 0.0, 2)


# ---------------------------------------------------------------- data

def parse_bars(text):
    """Yahoo chart JSON -> [{t: naive UTC, o, h, l, c}] (bars with gaps dropped)."""
    doc = json.loads(text)
    res = ((doc.get("chart") or {}).get("result") or [None])[0]
    if not res:
        raise FxError("Yahoo: nessun dato")
    q = res["indicators"]["quote"][0]
    out = []
    for i, ts in enumerate(res.get("timestamp") or []):
        o, h, l, c = (q[k][i] for k in ("open", "high", "low", "close"))
        if None in (o, h, l, c):
            continue
        out.append({"t": datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).replace(tzinfo=None),
                    "o": o, "h": h, "l": l, "c": c})
    return out


def fetch_bars(pair, offline=None):
    if offline:
        with open(os.path.join(offline, pair + ".json"), encoding="utf-8") as fh:
            return parse_bars(fh.read())
    sym = YAHOO[pair]
    al = common.alerts()
    last = None
    for host in al.YAHOO_HOSTS:
        url = "https://%s/v8/finance/chart/%s?range=5d&interval=5m" % (host, sym)
        code, text = al._get(url)
        if code == 200:
            return parse_bars(text)
        last = code
    raise FxError("Yahoo ha risposto HTTP %s per %s" % (last, pair))


def parse_calendar(text):
    out = []
    for e in json.loads(text):
        try:
            t = datetime.datetime.fromisoformat(e["date"])
        except (KeyError, ValueError):
            continue
        utc = (t - t.utcoffset()).replace(tzinfo=None) if t.utcoffset() is not None else t
        out.append({"utc": common.iso_z(utc), "cur": e.get("country", ""), "title": e.get("title", ""),
                    "impact": e.get("impact", ""), "forecast": e.get("forecast", ""), "previous": e.get("previous", "")})
    out.sort(key=lambda e: e["utc"])
    return out


def refresh_calendar(state, now, offline=None):
    """Re-read the calendar at most once an hour; a failure keeps the old one (and says so)."""
    cal = state.setdefault("calendar", {"events": [], "fetched": None})
    if offline:
        path = os.path.join(offline, "calendar.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                cal.update(events=parse_calendar(fh.read()), fetched=common.iso_z(now), error=None)
        return cal
    if cal.get("fetched"):
        age = now - datetime.datetime.strptime(cal["fetched"], "%Y-%m-%dT%H:%M:%SZ")
        if age < datetime.timedelta(hours=1):
            return cal
    try:
        cal.update(events=parse_calendar(common.alerts().fetch(CALENDAR_URL)), fetched=common.iso_z(now), error=None)
    except Exception as e:  # the news filter then works on the last calendar it has
        cal["error"] = str(e)[:200]
        cal["fetched"] = common.iso_z(now)
    return cal


def news_near(cal, pair, now, before_min, after_min, impacts):
    """The first calendar event on one of the pair's currencies in [now-after, now+before]."""
    curs = {pair[:3], pair[3:]}
    for e in cal.get("events", []):
        if e["cur"] not in curs or e["impact"] not in impacts:
            continue
        t = datetime.datetime.strptime(e["utc"], "%Y-%m-%dT%H:%M:%SZ")
        if now - datetime.timedelta(minutes=after_min) <= t <= now + datetime.timedelta(minutes=before_min):
            return e
    return None


# ---------------------------------------------------------------- indicators

def pip(pair):
    return 0.01 if pair.endswith("JPY") else 0.0001


def resample(bars, minutes=15):
    """5-minute bars -> completed `minutes` bars (the last, still forming one is dropped)."""
    out, cur = [], None
    for b in bars:
        start = b["t"].replace(minute=b["t"].minute - b["t"].minute % minutes, second=0)
        if cur and cur["t"] == start:
            cur.update(h=max(cur["h"], b["h"]), l=min(cur["l"], b["l"]), c=b["c"], n=cur["n"] + 1)
        else:
            cur = dict(b, t=start, n=1)
            out.append(cur)
    return out


def ema(vals, n):
    k, out = 2 / (n + 1), []
    for v in vals:
        out.append(v if not out else out[-1] + k * (v - out[-1]))
    return out


def atr(bars, n=14):
    trs = [bars[0]["h"] - bars[0]["l"]]
    for p, b in zip(bars, bars[1:]):
        trs.append(max(b["h"] - b["l"], abs(b["h"] - p["c"]), abs(b["l"] - p["c"])))
    out = []
    for i, tr in enumerate(trs):
        out.append(tr if i == 0 else (out[-1] * (n - 1) + tr) / n)
    return out


def completed(bars15, now, minutes=15):
    return [b for b in bars15 if b["t"] + datetime.timedelta(minutes=minutes) <= now]


# ---------------------------------------------------------------- strategies

def signal_trend(pair, bars15):
    """A: the 20 EMA over the 50 EMA and both rising; the last bar dipped to the 20 EMA and
    closed back above it, bullish (mirror for shorts). Stop 1.5 ATR, target 2R."""
    if len(bars15) < 60:
        return {"status": "dati insufficienti"}
    closes = [b["c"] for b in bars15]
    e20, e50, a = ema(closes, 20), ema(closes, 50), atr(bars15)
    b, i = bars15[-1], len(bars15) - 1
    up = e20[i] > e50[i] and e50[i] > e50[i - 4] and b["c"] > e50[i]
    down = e20[i] < e50[i] and e50[i] < e50[i - 4] and b["c"] < e50[i]
    info = {"bar": common.iso_z(b["t"]), "trend": "rialzo" if up else "ribasso" if down else "laterale",
            "ema20": round(e20[i], 5), "ema50": round(e50[i], 5), "atr_pips": round(a[i] / pip(pair), 1)}
    if up and b["l"] <= e20[i] < b["c"] and b["c"] > b["o"]:
        return dict(info, status="segnale", side="long", stop_dist=1.5 * a[i])
    if down and b["h"] >= e20[i] > b["c"] and b["c"] < b["o"]:
        return dict(info, status="segnale", side="short", stop_dist=1.5 * a[i])
    return dict(info, status="in attesa")


def signal_maven(pair, bars15, bars60, rules):
    """C: short trades (15 to 90 minutes), only the cleanest pullbacks. The 1-hour trend (20 EMA over the
    50 EMA, price over the 20) and the 15-minute trend (20 EMA over a rising 50 EMA) must agree; the last
    15-minute bar dipped to the 20 EMA, closed back beyond it in the trend's direction, in the best 40 % of
    its range and not stretched more than half an ATR from the EMA. Stop 1.2 ATR, target 1R. Skipped when
    the market is too quiet to reach the target in time or the spread eats too much of the stop."""
    if len(bars15) < 60 or len(bars60) < 55:
        return {"status": "dati insufficienti"}
    closes = [b["c"] for b in bars15]
    e20, e50, a = ema(closes, 20), ema(closes, 50), atr(bars15)
    h = [b["c"] for b in bars60]
    h20, h50 = ema(h, 20), ema(h, 50)
    b, i = bars15[-1], len(bars15) - 1
    up = h20[-1] > h50[-1] and h[-1] > h20[-1] and e20[i] > e50[i] and e50[i] > e50[i - 4]
    down = h20[-1] < h50[-1] and h[-1] < h20[-1] and e20[i] < e50[i] and e50[i] < e50[i - 4]
    info = {"bar": common.iso_z(b["t"]), "trend": "rialzo" if up else "ribasso" if down else "non d'accordo",
            "ema20": round(e20[i], 5), "atr_pips": round(a[i] / pip(pair), 1)}
    rng = b["h"] - b["l"]
    long_ = up and b["l"] <= e20[i] < b["c"] and b["c"] > b["o"] and rng > 0 and b["c"] - b["l"] >= 0.6 * rng
    short = down and b["h"] >= e20[i] > b["c"] and b["c"] < b["o"] and rng > 0 and b["h"] - b["c"] >= 0.6 * rng
    if not (long_ or short):
        return dict(info, status="in attesa")
    if abs(b["c"] - e20[i]) > 0.5 * a[i]:
        return dict(info, status="in attesa (troppo lontano dalla media)")
    dist = 1.2 * a[i]
    if a[i] / pip(pair) < rules.get("min_atr_pips", 3):
        return dict(info, status="in attesa (mercato troppo fermo)")
    if spread(pair, rules) > 0.15 * dist:
        return dict(info, status="in attesa (spread alto rispetto allo stop)")
    return dict(info, status="segnale", side="long" if long_ else "short", stop_dist=dist)


def signal_pullback(pair, bars5, bars60, rules):
    """A clean 5-minute pullback in the 1-hour trend. On H1 the 20 EMA is over a rising 50 EMA with the price over
    the 20; on M5 the 20 EMA is over the 50 EMA, the last bar dipped to the 20 EMA and closed back above it in the
    best 40 % of its range, and no bar of the last hour closed under the 50 EMA (mirror for shorts). No entry in
    the middle fifth of the last 24 hours' range. Stop one pip beyond the swing of the last two hours."""
    if len(bars5) < 60 or len(bars60) < 55:
        return {"status": "dati insufficienti"}
    h = [b["c"] for b in bars60]
    h20, h50 = ema(h, 20), ema(h, 50)
    closes = [b["c"] for b in bars5]
    e20, e50 = ema(closes, 20), ema(closes, 50)
    b, last12 = bars5[-1], list(zip(bars5, e50))[-12:]
    up = h20[-1] > h50[-1] > h50[-5] and h[-1] > h20[-1]
    down = h20[-1] < h50[-1] < h50[-5] and h[-1] < h20[-1]
    info = {"bar": common.iso_z(b["t"]), "trend": "rialzo" if up else "ribasso" if down else "laterale"}
    rng = b["h"] - b["l"]
    long_ = (up and e20[-1] > e50[-1] and b["l"] <= e20[-1] < b["c"] and b["c"] > b["o"]
             and b["c"] - b["l"] >= 0.6 * rng and all(x["c"] > e for x, e in last12))
    short = (down and e20[-1] < e50[-1] and b["h"] >= e20[-1] > b["c"] and b["c"] < b["o"]
             and b["h"] - b["c"] >= 0.6 * rng and all(x["c"] < e for x, e in last12))
    if not (long_ or short):
        return dict(info, status="in attesa")
    hi, lo = max(x["h"] for x in bars60[-24:]), min(x["l"] for x in bars60[-24:])
    if hi > lo and 0.4 < (b["c"] - lo) / (hi - lo) < 0.6:
        return dict(info, status="in attesa (a metà del range)")
    swing = bars5[-24:]
    dist = (b["c"] - min(x["l"] for x in swing) if long_ else max(x["h"] for x in swing) - b["c"]) + pip(pair)
    dist = max(dist, rules["stop_pips_min"] * pip(pair))
    if dist > rules["stop_pips_max"] * pip(pair):
        return dict(info, status="in attesa (stop troppo largo)")
    return dict(info, status="segnale", side="long" if long_ else "short", stop_dist=dist)


def usd_side(pair, side):
    """+1 when the trade wins with a stronger dollar, -1 when it wins with a weaker one."""
    return (1 if side == "long" else -1) * (1 if pair.startswith("USD") else -1)


def asian_range(pair, bars, now):
    """High and low of the 5-minute bars between 01:00 and 08:00 Rome today."""
    today = rome(now).date()
    rng = [b for b in bars if rome(b["t"]).date() == today and 60 <= _mins(rome(b["t"])) < 480]
    if len(rng) < 60:
        return None
    return max(b["h"] for b in rng), min(b["l"] for b in rng)


def signal_london(pair, bars, bars15, now):
    """B: the first completed 15-minute close outside the Asian range, 08:00-11:00 Rome.
    Range between 15 and 80 pips (narrower is noise, wider has already moved).
    Stop at the middle of the range, target 2R."""
    r = rome(now)
    rng = asian_range(pair, bars, now)
    if not rng:
        return {"status": "range asiatico non pronto"}
    hi, lo = rng
    width = (hi - lo) / pip(pair)
    info = {"range_high": round(hi, 5), "range_low": round(lo, 5), "range_pips": round(width, 1)}
    if not 480 <= _mins(r) < 660:
        return dict(info, status="fuori orario (8-11)")
    if not 15 <= width <= 80:
        return dict(info, status="range troppo %s (serve 15-80 pip)" % ("stretto" if width < 15 else "largo"))
    today = [b for b in bars15 if rome(b["t"]).date() == r.date() and _mins(rome(b["t"])) >= 480]
    if not today:
        return dict(info, status="in attesa")
    b = today[-1]
    if any(x["c"] > hi or x["c"] < lo for x in today[:-1]):
        return dict(info, status="rottura già avvenuta oggi")
    mid = (hi + lo) / 2
    info["bar"] = common.iso_z(b["t"])
    if b["c"] > hi:
        return dict(info, status="segnale", side="long", stop_dist=b["c"] - mid)
    if b["c"] < lo:
        return dict(info, status="segnale", side="short", stop_dist=mid - b["c"])
    return dict(info, status="in attesa")


# ---------------------------------------------------------------- account

def trade_risk(state, rules):
    base = rules["account_size"] if rules.get("risk_on_size") else state["balance"]
    return base * rules["risk_per_trade_pct"] / 100


def pnl_usd(pair, side, units, entry, exit_):
    move = (exit_ - entry) * (1 if side == "long" else -1) * units
    if pair.endswith("USD"):
        return move
    if pair.startswith("USD"):
        return move / exit_
    raise FxError("coppia senza USD non gestita: %s" % pair)


def units_for(pair, risk_usd, stop_dist, price):
    """Units (multiples of 1,000) so that the stop loses about risk_usd."""
    per_unit = stop_dist if pair.endswith("USD") else stop_dist / price
    return int(risk_usd / per_unit / 1000) * 1000 if per_unit > 0 else 0


def spread(pair, rules):
    sp = rules["spread_pips"]
    return sp.get(pair, sp.get("default", 1.0)) * pip(pair)


def open_pnl(state, last):
    return sum(pnl_usd(p["pair"], p["side"], p["units"], p["entry"], last[p["pair"]])
               for p in state["positions"] if p["pair"] in last and not p.get("test"))


def day_row(state, day, balance):
    return state["days"].setdefault(day, {"start_balance": _r2(balance), "pnl": 0.0, "trades": 0, "paused": False})


def consistency(state, rules):
    """Maven's consistency rule: the best day may be at most 20 % of the profit when a payout is asked."""
    profit = state["balance"] - rules["account_size"]
    days = [d["pnl"] for d in (state.get("days") or {}).values() if d.get("pnl", 0) > 0]
    if profit <= 0 or not days:
        return None
    share = round(max(days) / profit * 100)
    return {"best_day": _r2(max(days)), "share": share, "ok": share <= rules.get("consistency_pct", 100)}


def summary(state, rules, last=None):
    size = rules["account_size"]
    eq = state["balance"] + (open_pnl(state, last) if last else 0.0)
    closed = state["closed"]
    by = {}
    for s in rules["strategies"]:
        t = [c for c in closed if c["strategy"] == s]
        w = [c for c in t if c["pnl"] > 0]
        by[s] = {"trades": len(t), "wins": len(w), "pnl": _r2(sum(c["pnl"] for c in t)),
                 "win_rate": round(len(w) / len(t) * 100) if t else None}
    return {"balance": _r2(state["balance"]), "equity": _r2(eq), "profit": _r2(state["balance"] - size),
            "profit_pct": round((state["balance"] - size) / size * 100, 2), "target_usd": size * rules["profit_target_pct"] / 100 if rules.get("profit_target_pct") else None,
            "max_loss_usd": size * rules["max_loss_pct"] / 100, "daily_loss_usd": size * rules["daily_loss_pct"] / 100,
            "status": state["status"], "status_reason": state.get("status_reason", ""), "trades": len(closed),
            "by_strategy": by, "enabled": bool(rules.get("enabled", True)),
            "max_loss_floor": max_loss_floor(state, rules), "peak_equity": state.get("peak_equity", size),
            "daily_floor": _r2(state["utc_day"]["start"] * (1 - rules["daily_loss_pct"] / 100)) if state.get("utc_day") else None,
            "consistency": consistency(state, rules)}


def _close(state, rules, pos, price, now, reason):
    pnl = pnl_usd(pos["pair"], pos["side"], pos["units"], pos["entry"], price)
    pnl -= rules["commission_per_lot"] * pos["units"] / 100000
    state["positions"] = [p for p in state["positions"] if p["id"] != pos["id"]]
    if pos.get("test"):   # a practice trade: shown, but never touches the balance, the days or the stats
        t = dict(pos, exit=round(price, 5), closed_at=common.iso_z(now), reason=reason, pnl=_r2(pnl),
                 pips=round((price - pos["entry"]) * (1 if pos["side"] == "long" else -1) / pip(pos["pair"]), 1))
        state["tests"] = (state.get("tests", []) + [t])[-20:]
        _event(state, now, "PROVA %s %s chiusa (%s): %+.2f $ (non conta)" % (pos["pair"], pos["side"], reason, pnl))
        return t
    state["balance"] = _r2(state["balance"] + pnl)
    day = rome(now).date().isoformat()
    row = day_row(state, day, state["balance"] - pnl)
    row["pnl"] = _r2(row["pnl"] + pnl)
    t = dict(pos, exit=round(price, 5), closed_at=common.iso_z(now), reason=reason, pnl=_r2(pnl),
             pips=round((price - pos["entry"]) * (1 if pos["side"] == "long" else -1) / pip(pos["pair"]), 1))
    state["closed"] = (state["closed"] + [t])[-500:]
    state["curve"] = (state["curve"] + [[common.iso_z(now), state["balance"]]])[-2000:]
    _event(state, now, "%s %s chiusa (%s): %+.2f $" % (pos["pair"], pos["side"], reason, pnl))
    return t


def max_loss_floor(state, rules, eq=None):
    """Below this equity the challenge is lost. Trailing (Maven): 5 % under the highest equity seen."""
    size = rules["account_size"]
    if not rules.get("trailing_max_loss"):
        return size * (1 - rules["max_loss_pct"] / 100)
    if eq is not None:
        state["peak_equity"] = _r2(max(state.get("peak_equity", size), eq))
    return _r2(state.get("peak_equity", size) - size * rules["max_loss_pct"] / 100)


def daily_floor(state, rules, now, eq=None):
    """Below this equity today's loss limit is broken. Maven: 3 % of the day's start, reset at 00:00 UTC."""
    size = rules["account_size"]
    if rules.get("daily_reset") == "utc":
        d = state.setdefault("utc_day", {})
        key = now.date().isoformat()
        if d.get("date") != key:
            d.update(date=key, start=_r2(max(state["balance"], state["balance"] if eq is None else eq)))
        return _r2(d["start"] * (1 - rules["daily_loss_pct"] / 100))
    row = day_row(state, rome(now).date().isoformat(), state["balance"])
    return row["start_balance"] - size * rules["daily_loss_pct"] / 100


def _check_limits(state, rules, last, now):
    """Max loss fails the challenge; the firm's daily limit fails it too; our own brake pauses the day."""
    size = rules["account_size"]
    day = rome(now).date().isoformat()
    row = day_row(state, day, state["balance"])
    eq = state["balance"] + open_pnl(state, last)
    if eq <= max_loss_floor(state, rules, eq):
        return "fallita", "perdita massima del %s%% raggiunta%s" % (
            rules["max_loss_pct"], " (dal massimo raggiunto)" if rules.get("trailing_max_loss") else "")
    if eq <= daily_floor(state, rules, now, eq):
        return "fallita", "perdita giornaliera del %s%% raggiunta" % rules["daily_loss_pct"]
    if eq <= row["start_balance"] - size * rules["own_daily_stop_pct"] / 100:
        return "pausa", "persi %.0f $ oggi: stop per oggi (freno al %s%%)" % (row["start_balance"] - eq,
                                                                             rules["own_daily_stop_pct"])
    return None, None


def manage(state, rules, bars_by_pair, cal, now):
    """Stops, targets, news exits and the evening flat for the open positions."""
    closed = []
    flat = must_be_flat(now, rules)
    for pos in list(state["positions"]):
        bars = [b for b in bars_by_pair.get(pos["pair"], []) if b["t"] >= datetime.datetime.strptime(
            pos["checked"], "%Y-%m-%dT%H:%M:%SZ")]
        done = None
        if pos.get("test") and now >= datetime.datetime.strptime(pos["opened_at"], "%Y-%m-%dT%H:%M:%SZ") + \
                datetime.timedelta(minutes=rules.get("test_minutes", 3)):
            lastbars = bars_by_pair.get(pos["pair"], [])
            done = (lastbars[-1]["c"], "prova finita") if lastbars else None
        for b in ([] if done else bars):
            long_ = pos["side"] == "long"
            up = (b["h"] - pos["entry"]) if long_ else (pos["entry"] - b["l"])      # best move in our favour
            down = (pos["entry"] - b["l"]) if long_ else (b["h"] - pos["entry"])    # worst move against us
            pos["mfe_pips"] = round(max(pos.get("mfe_pips", 0.0), up / pip(pos["pair"])), 1)
            pos["mae_pips"] = round(max(pos.get("mae_pips", 0.0), down / pip(pos["pair"])), 1)
            hit_stop = b["l"] <= pos["stop"] if long_ else b["h"] >= pos["stop"]
            hit_tgt = b["h"] >= pos["target"] if long_ else b["l"] <= pos["target"]
            if hit_stop:   # both in one bar: assume the worse one
                gap = b["o"] < pos["stop"] if long_ else b["o"] > pos["stop"]
                done = (b["o"] if gap else pos["stop"], "stop")
            elif hit_tgt:
                done = (pos["target"], "target")
            if done:
                break
        if bars:
            pos["checked"] = common.iso_z(bars[-1]["t"])
        last = bars_by_pair.get(pos["pair"], [])
        px = last[-1]["c"] if last else None
        if not done and px is not None and pos.get("close_by") and common.iso_z(now) >= pos["close_by"]:
            done = (px, "tempo massimo (%d min)" % rules.get("max_hold_min", 90))
        if not done and px is not None:
            ev = news_near(cal, pos["pair"], now, rules["news_close_min"], 0, rules["news_impacts"])
            if ev:
                done = (px, "notizia: %s %s" % (ev["cur"], ev["title"]))
            elif flat:
                done = (px, "fine giornata")
        if done:
            closed.append(_close(state, rules, pos, done[0], now, done[1]))
    return closed


def build_context(sig, pair, cal, now, rules):
    """What the strategy saw when it fired, saved with the trade for the weekly review."""
    ctx = {"rome_time": rome(now).strftime("%H:%M"), "weekday": rome(now).strftime("%a"),
           "spread_pips": round(spread(pair, rules) / pip(pair), 2)}
    for k, v in (sig or {}).items():
        if k not in ("status", "side", "stop_dist", "bar", "off"):
            ctx[k] = v
    if cal:   # the next big release on either currency, and how far away it was
        curs = {pair[:3], pair[3:]}
        nxt = [(datetime.datetime.strptime(e["utc"], "%Y-%m-%dT%H:%M:%SZ"), e) for e in cal.get("events", [])
               if e["cur"] in curs and e["impact"] in rules["news_impacts"]]
        nxt = [(t, e) for t, e in nxt if t >= now]
        if nxt:
            t, e = min(nxt, key=lambda x: x[0])
            ctx["next_news"] = "%s %s" % (e["cur"], e["title"])
            ctx["next_news_min"] = int((t - now).total_seconds() // 60)
    return ctx


def enter(state, rules, pair, strat, sig, price, now, test=False, context=None):
    sp = spread(pair, rules)
    entry = price + sp if sig["side"] == "long" else price - sp   # the spread is paid on the way in
    dist = sig["stop_dist"] + sp
    risk = rules.get("test_risk_usd", 10.0) if test else trade_risk(state, rules)
    units = units_for(pair, risk, dist, entry)
    if rules.get("fixed_units") and not test:
        units = rules["fixed_units"]
        risk = -pnl_usd(pair, "long", units, entry, entry - dist)
    if units < 1000:
        return None
    sgn = 1 if sig["side"] == "long" else -1
    dec = 3 if pair.endswith("JPY") else 5
    pos = {"id": state["next_id"], "pair": pair, "strategy": strat, "side": sig["side"], "units": units,
           "lots": round(units / 100000, 2), "entry": round(entry, dec), "stop": round(entry - sgn * dist, dec),
           "target": round(entry + sgn * target_r(rules) * dist, dec), "risk_usd": _r2(risk), "opened_at": common.iso_z(now),
           "checked": common.iso_z(now), "mfe_pips": 0.0, "mae_pips": 0.0, "context": context or {}}
    if rules.get("max_hold_min"):
        pos["close_by"] = common.iso_z(now + datetime.timedelta(minutes=rules["max_hold_min"]))
    if rules.get("manual"):
        pos["valid_until"] = common.iso_z(now + datetime.timedelta(minutes=rules["order_valid_min"]))
    state["next_id"] += 1
    state["positions"].append(pos)
    if test:
        pos["test"] = True
    else:
        day_row(state, rome(now).date().isoformat(), state["balance"])["trades"] += 1
    _event(state, now, "%s %s aperta (%s): %s lotti a %s, stop %s, target %s" % (
        pair, pos["side"], strat, pos["lots"], pos["entry"], pos["stop"], pos["target"]))
    return pos


def entry_block(state, rules, pair, now, cal=None, last=None):
    """Why a new trade on `pair` can't open now (None if it can)."""
    row = day_row(state, rome(now).date().isoformat(), state["balance"])
    if not rules.get("enabled", True):
        return "simulazione in pausa"
    if state["status"] != "attiva":
        return "sfida %s" % state["status"]
    if row["paused"]:
        return "giornata in pausa"
    if not can_enter(now, rules):
        return "fuori dall'orario di entrata"
    if any(p["pair"] == pair for p in state["positions"]):
        return "già una posizione su %s" % pair
    if len(state["positions"]) >= rules["max_open"]:
        return "già %d posizioni aperte" % rules["max_open"]
    if row["trades"] >= rules["max_trades_per_day"]:
        return "già %d operazioni oggi" % rules["max_trades_per_day"]
    risk = trade_risk(state, rules)
    if rules.get("max_open_risk_pct"):
        cap = rules["account_size"] * rules["max_open_risk_pct"] / 100
        if sum(p.get("risk_usd", 0) for p in state["positions"]) + risk > cap + 1e-9:
            return "rischio aperto oltre l'%s%% del conto" % rules["max_open_risk_pct"]
    if rules.get("min_buffer_risk"):
        eq = state["balance"] + open_pnl(state, last or {})
        room = eq - max(max_loss_floor(state, rules), daily_floor(state, rules, now, eq))
        if room < rules["min_buffer_risk"] * risk:
            return "solo %.0f $ dai limiti Maven: niente segnali" % room
    if cal is not None:
        ev = news_near(cal, pair, now, rules.get("news_ahead_min", rules["news_block_min"]), rules["news_block_min"],
                       rules["news_impacts"])
        if ev:
            return "notizia in arrivo: %s %s" % (ev["cur"], ev["title"])
    return None


def mt5_ticket(pair, side, lots, sl, tp):
    return "%s %.2f %s · SL %s · TP %s" % ("BUY" if side == "long" else "SELL", lots, pair, sl, tp)


def make_order(state, rules, pair, strat, sig, price, now, test=False):
    """A waiting order, in MT5 terms, priced at the current quote (re-priced on Autorizza)."""
    sp = spread(pair, rules)
    entry = price + sp if sig["side"] == "long" else price - sp
    dist = sig["stop_dist"] + sp
    risk = rules.get("test_risk_usd", 10.0) if test else trade_risk(state, rules)
    units = units_for(pair, risk, dist, entry)
    if units < 1000:
        return None
    sgn, dec = (1 if sig["side"] == "long" else -1), (3 if pair.endswith("JPY") else 5)
    o = {"id": state.setdefault("next_order", 1), "pair": pair, "strategy": strat, "side": sig["side"],
         "context": build_context(sig, pair, (state.get("calendar") or {}), now, rules) if not test else {},
         "stop_dist": sig["stop_dist"], "price": round(price, dec), "lots": round(units / 100000, 2),
         "sl": round(entry - sgn * dist, dec), "tp": round(entry + sgn * target_r(rules) * dist, dec),
         "risk_usd": _r2(risk), "created": common.iso_z(now), "test": bool(test),
         "expires": common.iso_z(now + datetime.timedelta(minutes=rules["order_valid_min"]))}
    o["ticket"] = mt5_ticket(pair, o["side"], o["lots"], o["sl"], o["tp"])
    state["next_order"] = o["id"] + 1
    state.setdefault("pending", []).append(o)
    _event(state, now, "Ordine in attesa di autorizzazione: %s (%s)" % (o["ticket"], strat))
    return o


def _log_order(state, o, now, outcome):
    state["orders_log"] = (state.get("orders_log", []) + [dict(o, outcome=outcome, at=common.iso_z(now))])[-200:]
    state["pending"] = [p for p in state.get("pending", []) if p["id"] != o["id"]]


def whatif(o, bars, rules, now):
    """What an order that was not taken would have done: the same entry, stop and target, walked over the real
    bars. Stop first when one bar touches both. None while there is nothing to say yet."""
    long_ = o["side"] == "long"
    sp = spread(o["pair"], rules)
    entry = o["price"] + sp if long_ else o["price"] - sp
    units = o["lots"] * 100000
    t0 = datetime.datetime.strptime(o["created"], "%Y-%m-%dT%H:%M:%SZ")
    result, price = None, None
    for b in bars:
        if b["t"] < t0:
            continue
        hit_stop = b["l"] <= o["sl"] if long_ else b["h"] >= o["sl"]
        hit_tgt = b["h"] >= o["tp"] if long_ else b["l"] <= o["tp"]
        if hit_stop:
            result, price = "stop", o["sl"]
        elif hit_tgt:
            result, price = "target", o["tp"]
        elif must_be_flat(b["t"] + datetime.timedelta(minutes=5), rules):
            result, price = "fine giornata", b["c"]
        if result:
            break
    if result is None:
        last = bars[-1]["c"] if bars and bars[-1]["t"] >= t0 else None
        if last is None:
            return None
        result, price = "ancora aperta", last
    pnl = pnl_usd(o["pair"], o["side"], units, entry, price) - rules["commission_per_lot"] * units / 100000
    return {"result": result, "pnl": _r2(pnl)}


def expire_orders(state, now):
    gone = [o for o in state.get("pending", []) if o["expires"] <= common.iso_z(now)]
    for o in gone:
        _log_order(state, o, now, "scaduto")
        _event(state, now, "Ordine %s scaduto senza autorizzazione" % o["ticket"])
    return gone


def approve(state, rules, order_id, price, now, cal=None):
    """Autorizza: the waiting order opens at the current price, with the same stop distance."""
    o = next((x for x in state.get("pending", []) if x["id"] == order_id), None)
    if not o:
        raise FxError("questo ordine non c'è più (già eseguito, rifiutato o scaduto)")
    if o["expires"] <= common.iso_z(now):
        _log_order(state, o, now, "scaduto")
        raise FxError("l'ordine è scaduto: aspettiamo il prossimo segnale")
    if o.get("test"):   # practice: only needs an open market and a free pair
        why = ("mercato forex chiuso" if not fx_open(now) else
               "già una posizione su %s" % o["pair"] if any(p["pair"] == o["pair"] for p in state["positions"]) else None)
    else:
        why = entry_block(state, rules, o["pair"], now, cal)
    if why:
        _log_order(state, o, now, "non eseguito: " + why)
        raise FxError("non posso aprirlo: " + why)
    if not price:
        raise FxError("non ho il prezzo di %s adesso: riprova tra un minuto" % o["pair"])
    pos = enter(state, rules, o["pair"], o["strategy"], {"side": o["side"], "stop_dist": o["stop_dist"]}, price, now,
                test=bool(o.get("test")), context=o.get("context"))
    if not pos:
        _log_order(state, o, now, "non eseguito: stop troppo largo per il rischio")
        raise FxError("lo stop è troppo largo per il rischio consentito")
    pos["ticket"] = mt5_ticket(pos["pair"], pos["side"], pos["lots"], pos["stop"], pos["target"])
    _log_order(state, o, now, "autorizzato")
    return pos


def reject(state, order_id, now):
    o = next((x for x in state.get("pending", []) if x["id"] == order_id), None)
    if not o:
        raise FxError("questo ordine non c'è più")
    _log_order(state, o, now, "rifiutato")
    _event(state, now, "Ordine %s rifiutato" % o["ticket"])
    return o


def tick(state, rules, bars_by_pair, cal, now, errors=()):
    """One pass: manage what is open, check the limits, look for new entries."""
    out = {"opened": [], "closed": [], "blocked": [], "pending": [], "errors": list(errors)}
    out["expired"] = expire_orders(state, now)
    active = active_strategies(rules, now)
    last = {p: b[-1]["c"] for p, b in bars_by_pair.items() if b}
    out["closed"] = manage(state, rules, bars_by_pair, cal, now)
    day = rome(now).date().isoformat()
    row = day_row(state, day, state["balance"])
    if state["status"] == "attiva":
        st, why = _check_limits(state, rules, last, now)
        if st == "pausa" and row["paused"] and not state["positions"]:
            st = None   # already paused today: nothing more to do
        if st:
            for pos in list(state["positions"]):
                if pos["pair"] in last:
                    out["closed"].append(_close(state, rules, pos, last[pos["pair"]], now, "limite"))
            if st == "fallita":
                state["status"], state["status_reason"] = "fallita", why
            elif not row["paused"]:
                row["paused"] = True
                out["paused"] = why
            _event(state, now, why)
        elif rules.get("profit_target_pct") and state["balance"] >= rules["account_size"] * (1 + rules["profit_target_pct"] / 100):
            state["status"], state["status_reason"] = "superata", "obiettivo del %s%% raggiunto" % rules[
                "profit_target_pct"]
            _event(state, now, "Obiettivo raggiunto: sfida superata")
    for pair in rules["pairs"]:
        bars = bars_by_pair.get(pair) or []
        b15 = completed(resample(bars), now)
        sigs = state["signals"].setdefault(pair, {})
        sigs["price"] = round(last[pair], 5) if pair in last else None
        for strat in rules["strategies"]:
            if strat == "pullback":
                sig = signal_pullback(pair, completed(bars, now, 5), completed(resample(bars, 60), now, 60), rules)
            elif strat == "maven":
                sig = signal_maven(pair, b15, completed(resample(bars, 60), now, 60), rules)
            else:
                sig = signal_trend(pair, b15) if strat == "trend" else signal_london(pair, bars, b15, now)
            ev = news_near(cal, pair, now, rules.get("news_ahead_min", rules["news_block_min"]), rules["news_block_min"],
                           rules["news_impacts"])
            if ev and sig.get("status") == "segnale":
                sig = dict(sig, status="bloccato dalla notizia: %s %s" % (ev["cur"], ev["title"]))
            elif rules.get("manual") and sig.get("status") == "segnale" and not (cal or {}).get("events"):
                sig = dict(sig, status="bloccato: calendario delle notizie non disponibile")
            if strat not in active:
                sig = dict(sig, status="non usata questa settimana", off=True)
            sigs[strat] = sig
            if sig.get("status") != "segnale":
                continue
            key = "%s:%s" % (pair, strat)
            if state["seen_bars"].get(key) == sig.get("bar"):
                continue
            state["seen_bars"][key] = sig.get("bar")
            why = entry_block(state, rules, pair, now, last=last)
            if not why and any(o["pair"] == pair for o in state.get("pending", [])):
                why = "c'è già un ordine in attesa su %s" % pair
            if not why and rules.get("no_opposite_usd") and any(
                    usd_side(p["pair"], p["side"]) != usd_side(pair, sig["side"]) for p in state["positions"]):
                why = "si annullerebbe con l'operazione già aperta (dollaro)"
            if why:
                out["blocked"].append({"pair": pair, "strategy": strat, "side": sig["side"], "why": why})
                continue
            if rules.get("confirm", True):
                o = make_order(state, rules, pair, strat, sig, last[pair], now)
                if o:
                    out["pending"].append(o)
                continue
            pos = enter(state, rules, pair, strat, sig, last[pair], now,
                        context=build_context(sig, pair, cal, now, rules))
            if pos:
                out["opened"].append(pos)
    state["checked"] = common.iso_z(now)
    return out


# ---------------------------------------------------------------- cli

def set_enabled(on, state=None, now=None):
    """Pause or restart new entries (open trades keep their stop and target). Lives in the rules
    file, which the tick only reads, so a pause can't be lost to a tick running at that moment."""
    rules = common.read_json(RULES_PATH, {}) or dict(DEFAULT_RULES)
    rules["enabled"] = bool(on)
    common.write_json(RULES_PATH, rules)
    if state is not None:
        _event(state, now, "Simulazione forex %s" % ("ripartita" if on else "in pausa: nessuna nuova entrata"))


def _tick_closed(acct, rules, now):
    with locked(acct):
        state = load_state(rules, now)
        state["checked"] = common.iso_z(now)
        for o in list(state.get("pending", [])):
            _log_order(state, o, now, "scaduto")
        common.write_json(state_path(acct), state)
    return {"market": "chiuso", "summary": summary(state, rules)}


def run_tick(now, offline=None):
    """All tests on the same prices and calendar. Test A's result at the top (as before), the others under "b", "c"."""
    rules = load_rules()
    if not os.path.exists(RULES_PATH):
        common.write_json(RULES_PATH, rules)
    allr = {a: (rules if a == "a" else load_rules(acct=a)) for a in ACCOUNTS}
    peeks = {a: load_state(r, now) for a, r in allr.items()}
    peek = peeks["a"]
    if not fx_open(now) and not any(p["positions"] for p in peeks.values()):
        docs = {a: _tick_closed(a, r, now) for a, r in allr.items()}
        return dict(docs["a"], **{a: d for a, d in docs.items() if a != "a"})
    cal = refresh_calendar(peek, now, offline)          # network first, outside the lock
    bars, errors = {}, []
    for pair in sorted(set().union(*(r["pairs"] for r in allr.values())) |
                       {p["pair"] for st in peeks.values() for p in st["positions"]}):
        try:
            bars[pair] = fetch_bars(pair, offline)
        except Exception as e:
            errors.append("%s: %s" % (pair, e))
    last = {p: b[-1]["c"] for p, b in bars.items() if b}
    docs = {}
    for acct, r in allr.items():
        with locked(acct):
            state = load_state(r, now)
            state["calendar"] = cal
            res = tick(state, r, bars, cal, now, errors)
            common.write_json(state_path(acct), state)
        docs[acct] = {"market": "aperto", "result": res, "summary": summary(state, r, last)}
    return dict(docs["a"], **{a: d for a, d in docs.items() if a != "a"})


def make_test_order(now, offline=None, pair="EURUSD", notify=True):
    """A practice order (BUY, 15-pip stop, 2R target, 10 $ risk) that waits for Autorizza like a real one.
    Once authorized it closes by itself after 3 minutes and is never counted in the results."""
    rules = load_rules()
    if not fx_open(now):
        raise FxError("il mercato forex è chiuso: riprova da domenica sera alle 23:00")
    price = fetch_bars(pair, offline)[-1]["c"]
    with locked():
        state = load_state(rules, now)
        if any(o.get("test") for o in state.get("pending", [])):
            raise FxError("c'è già un ordine di prova in attesa")
        o = make_order(state, rules, pair, "prova", {"side": "long", "stop_dist": 15 * pip(pair)}, price, now, test=True)
        if not o:
            raise FxError("ordine di prova troppo piccolo")
        common.write_json(STATE_PATH, state)
    if notify:
        try:
            import push
            push.send("PROVA · Autorizza %s" % o["ticket"].split(" · ")[0],
                      "Ordine di prova: non conta nei risultati. Apri Forex e premi Autorizza (valido 10 minuti).",
                      url="/forex", tag="fx-order-%s" % o["id"], urgent=True, app="forex")
        except Exception as e:   # a notification must never stop the order
            print("push: %s" % e, file=sys.stderr)
    return o


def _bucket(rows, keyf):
    out = {}
    for t in rows:
        out.setdefault(keyf(t), []).append(t)
    return out


def _line(rows):
    w = [t for t in rows if t["pnl"] > 0]
    return {"trades": len(rows), "wins": len(w), "pnl": _r2(sum(t["pnl"] for t in rows)),
            "win_rate": round(len(w) / len(rows) * 100) if rows else None}


def diary(state, rules):
    """The weekly review: results by strategy, pair, entry hour and way of closing, plus what the stops cost."""
    rows = state["closed"]
    rep = {"trades": len(rows), "total": _line(rows), "caveat": None}
    if len(rows) < 20:
        rep["caveat"] = ("solo %d operazioni: troppo poche per trarre conclusioni, sono solo indizi" % len(rows))
    rep["by_strategy"] = {k: _line(v) for k, v in _bucket(rows, lambda t: t["strategy"]).items()}
    rep["by_pair"] = {k: _line(v) for k, v in _bucket(rows, lambda t: t["pair"]).items()}
    rep["by_hour"] = {k: _line(v) for k, v in sorted(_bucket(
        rows, lambda t: (t.get("context") or {}).get("rome_time", rome(datetime.datetime.strptime(
            t["opened_at"], "%Y-%m-%dT%H:%M:%SZ")).strftime("%H:%M"))[:2] + ":00").items())}
    rep["by_close"] = {k: _line(v) for k, v in _bucket(
        rows, lambda t: "notizia" if t["reason"].startswith("notizia") else t["reason"]).items()}
    stops = [t for t in rows if t["reason"] == "stop"]
    # a stop that had first gone more than half way to the target: the idea was right, the exit not
    near = [t for t in stops if t.get("mfe_pips") and abs(t["target"] - t["entry"]) / pip(t["pair"]) > 0
            and t["mfe_pips"] >= 0.5 * abs(t["target"] - t["entry"]) / pip(t["pair"])]
    rep["stops"] = {"count": len(stops), "after_half_way_to_target": len(near)}
    rep["avg_mfe_pips"] = round(sum(t.get("mfe_pips", 0) for t in rows) / len(rows), 1) if rows else None
    rep["avg_mae_pips"] = round(sum(t.get("mae_pips", 0) for t in rows) / len(rows), 1) if rows else None
    rep["orders"] = {"authorized": sum(1 for o in state.get("orders_log", []) if o["outcome"] == "autorizzato"),
                     "rejected": sum(1 for o in state.get("orders_log", []) if o["outcome"] == "rifiutato"),
                     "expired": sum(1 for o in state.get("orders_log", []) if o["outcome"] == "scaduto"),
                     "not_executed": sum(1 for o in state.get("orders_log", []) if o["outcome"].startswith("non eseguito"))}
    return rep


def format_diary(rep):
    def row(name, v):
        return "  %-18s %2d operazioni, %s in guadagno, %+.2f $" % (
            name, v["trades"], "%d %%" % v["win_rate"] if v["win_rate"] is not None else "–", v["pnl"])
    out = ["Diario forex simulato: %d operazioni chiuse, %+.2f $" % (rep["trades"], rep["total"]["pnl"])]
    if rep["caveat"]:
        out.append("ATTENZIONE: " + rep["caveat"])
    for title, key in (("Per strategia", "by_strategy"), ("Per coppia", "by_pair"), ("Per ora di entrata (Roma)", "by_hour"),
                       ("Come sono finite", "by_close")):
        if rep[key]:
            out.append(title + ":")
            out += [row(k, v) for k, v in rep[key].items()]
    st = rep["stops"]
    out.append("Stop toccati: %d, di cui %d dopo essere andati oltre metà strada verso il target" % (
        st["count"], st["after_half_way_to_target"]))
    if rep["avg_mfe_pips"] is not None:
        out.append("Movimento medio a favore: %s pip, contro: %s pip" % (rep["avg_mfe_pips"], rep["avg_mae_pips"]))
    o = rep["orders"]
    out.append("Ordini: %d autorizzati, %d rifiutati, %d scaduti, %d non eseguiti" % (
        o["authorized"], o["rejected"], o["expired"], o["not_executed"]))
    return "\n".join(out)


def authorize(order_id, yes, now, offline=None, acct="a"):
    """Autorizza / Rifiuta from the dashboard or the command line (fetches a fresh price first)."""
    rules = load_rules(acct=acct)
    peek = load_state(rules, now)
    o = next((x for x in peek.get("pending", []) if x["id"] == order_id), None)
    price = None
    if yes and o:
        try:
            price = fetch_bars(o["pair"], offline)[-1]["c"]
        except Exception as e:
            raise FxError("prezzo di %s non disponibile: %s" % (o["pair"], e))
    with locked(acct):
        state = load_state(rules, now)
        try:
            res = approve(state, rules, order_id, price, now, state.get("calendar")) if yes else reject(state, order_id, now)
        finally:
            common.write_json(state_path(acct), state)
    return {"result": res, "summary": summary(state, rules)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Automatic forex paper trading with a news filter.")
    ap.add_argument("cmd", choices=["tick", "status", "pause", "resume", "reset", "approve", "reject", "test", "report"])
    ap.add_argument("--id", type=int)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--now", help="ISO time (UTC if no offset) for tests")
    ap.add_argument("--offline", help="folder with PAIR.json Yahoo bars and calendar.json")
    ap.add_argument("--account", choices=sorted(ACCOUNTS), default="a", help="a = Test A (2R), b = Test B (1R), c = Test C (Maven, a mano)")
    a = ap.parse_args(argv)
    now = common.utcnow()
    if a.now:
        t = datetime.datetime.fromisoformat(a.now)
        now = (t - t.utcoffset()).replace(tzinfo=None) if t.utcoffset() is not None else t
    rules = load_rules(acct=a.account)
    if a.cmd == "tick":
        doc = run_tick(now, a.offline)
    elif a.cmd == "report":
        rep = diary(load_state(rules, now), rules)
        print(json.dumps(rep, indent=2, ensure_ascii=False) if a.json else format_diary(rep))
        return 0
    elif a.cmd == "test":
        try:
            o = make_test_order(now, a.offline)
        except FxError as e:
            print("forexsim: %s" % e, file=sys.stderr)
            return 1
        doc = {"order": o, "summary": summary(load_state(rules, now), rules)}
        print("Ordine di prova creato: %s" % o["ticket"])
    elif a.cmd in ("approve", "reject"):
        try:
            doc = authorize(a.id, a.cmd == "approve", now, a.offline, a.account)
        except FxError as e:
            print("forexsim: %s" % e, file=sys.stderr)
            return 1
    else:
        state = load_state(rules, now)
        if a.cmd in ("pause", "resume"):
            set_enabled(a.cmd == "resume", state, now)
            rules = load_rules(acct=a.account)
        elif a.cmd == "reset":
            path = state_path(a.account)
            if os.path.exists(path):
                os.replace(path, path.replace(".json", "-%s.json" % now.strftime("%Y%m%d-%H%M%S")))
            state = new_state(rules, now)
        common.write_json(state_path(a.account), state)
        doc = {"summary": summary(state, rules)}
    if a.json:
        print(json.dumps(doc, indent=2))
    else:
        s = doc["summary"]
        print("Forex simulato: saldo %.2f $ (%+.2f $), %d operazioni, stato %s" % (
            s["balance"], s["profit"], s["trades"], s["status"]))
        for o in (doc.get("result") or {}).get("opened", []):
            print("  aperta %s %s %s lotti a %s" % (o["pair"], o["side"], o["lots"], o["entry"]))
        for c in (doc.get("result") or {}).get("closed", []):
            print("  chiusa %s %+.2f $ (%s)" % (c["pair"], c["pnl"], c["reason"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
