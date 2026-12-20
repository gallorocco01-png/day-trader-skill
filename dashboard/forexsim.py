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

It opens and closes simulated trades BY ITSELF: it is paper money only and
has no broker connection of any kind. Fills are approximate (free delayed
mid prices plus a fixed spread and commission).

    python3 dashboard/forexsim.py tick --json       # what the scheduler runs
    python3 dashboard/forexsim.py status
    python3 dashboard/forexsim.py pause | resume
    python3 dashboard/forexsim.py reset             # archive and start over

Files (in the working folder):
    trader/forex.json             the rules (edit freely)
    trader/state/forex.json       account, positions, trades, signals, calendar
"""

import argparse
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
    "pairs": ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD"],
    "strategies": ["trend", "london"],
    "spread_pips": {"default": 1.2, "EURUSD": 0.8, "USDJPY": 1.0, "GBPUSD": 1.4},
    "commission_per_lot": 5.0,          # round trip, USD per 100,000 units
    "trade_from": "08:00", "trade_to": "18:00", "flat_at": "21:30",   # Rome time
    "max_open": 2, "max_trades_per_day": 4,
    "news_block_min": 30, "news_close_min": 5, "news_impacts": ["High"],
    "note": ("Simulazione: nessun collegamento a broker. Regole ispirate a FTMO (dicembre 2026): "
             "verificale sul loro sito prima di comprare una sfida vera."),
}
NO_TRADE_DAYS = {"12-24", "12-25", "12-26", "12-31", "01-01"}   # thin holiday markets: no new trades


class FxError(Exception):
    pass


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

def load_rules(path=RULES_PATH):
    r = dict(DEFAULT_RULES)
    r.update(common.read_json(path, {}) or {})
    return r


def new_state(rules, now):
    return {"started": common.iso_z(now), "balance": float(rules["account_size"]), "status": "attiva",
            "status_reason": "", "positions": [], "closed": [], "curve": [[common.iso_z(now), rules["account_size"]]],
            "events": [], "days": {}, "signals": {}, "seen_bars": {}, "calendar": {"events": [], "fetched": None},
            "next_id": 1}


def load_state(rules, now, path=STATE_PATH):
    st = common.read_json(path)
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
               for p in state["positions"] if p["pair"] in last)


def day_row(state, day, balance):
    return state["days"].setdefault(day, {"start_balance": _r2(balance), "pnl": 0.0, "trades": 0, "paused": False})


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
            "profit_pct": round((state["balance"] - size) / size * 100, 2), "target_usd": size * rules["profit_target_pct"] / 100,
            "max_loss_usd": size * rules["max_loss_pct"] / 100, "daily_loss_usd": size * rules["daily_loss_pct"] / 100,
            "status": state["status"], "status_reason": state.get("status_reason", ""), "trades": len(closed),
            "by_strategy": by, "enabled": bool(rules.get("enabled", True))}


def _close(state, rules, pos, price, now, reason):
    pnl = pnl_usd(pos["pair"], pos["side"], pos["units"], pos["entry"], price)
    pnl -= rules["commission_per_lot"] * pos["units"] / 100000
    state["positions"] = [p for p in state["positions"] if p["id"] != pos["id"]]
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


def _check_limits(state, rules, last, now):
    """Max loss fails the challenge; the firm's daily limit fails it too; our own brake pauses the day."""
    size = rules["account_size"]
    day = rome(now).date().isoformat()
    row = day_row(state, day, state["balance"])
    eq = state["balance"] + open_pnl(state, last)
    if eq <= size * (1 - rules["max_loss_pct"] / 100):
        return "fallita", "perdita massima del %s%% raggiunta" % rules["max_loss_pct"]
    if eq <= row["start_balance"] - size * rules["daily_loss_pct"] / 100:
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
        for b in bars:
            long_ = pos["side"] == "long"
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
        if not done and px is not None:
            ev = news_near(cal, pos["pair"], now, rules["news_close_min"], 0, rules["news_impacts"])
            if ev:
                done = (px, "notizia: %s %s" % (ev["cur"], ev["title"]))
            elif flat:
                done = (px, "fine giornata")
        if done:
            closed.append(_close(state, rules, pos, done[0], now, done[1]))
    return closed


def enter(state, rules, pair, strat, sig, price, now):
    sp = spread(pair, rules)
    entry = price + sp if sig["side"] == "long" else price - sp   # the spread is paid on the way in
    dist = sig["stop_dist"] + sp
    risk = state["balance"] * rules["risk_per_trade_pct"] / 100
    units = units_for(pair, risk, dist, entry)
    if units < 1000:
        return None
    sgn = 1 if sig["side"] == "long" else -1
    dec = 3 if pair.endswith("JPY") else 5
    pos = {"id": state["next_id"], "pair": pair, "strategy": strat, "side": sig["side"], "units": units,
           "lots": round(units / 100000, 2), "entry": round(entry, dec), "stop": round(entry - sgn * dist, dec),
           "target": round(entry + sgn * 2 * dist, dec), "risk_usd": _r2(risk), "opened_at": common.iso_z(now),
           "checked": common.iso_z(now)}
    state["next_id"] += 1
    state["positions"].append(pos)
    day_row(state, rome(now).date().isoformat(), state["balance"])["trades"] += 1
    _event(state, now, "%s %s aperta (%s): %s lotti a %s, stop %s, target %s" % (
        pair, pos["side"], strat, pos["lots"], pos["entry"], pos["stop"], pos["target"]))
    return pos


def tick(state, rules, bars_by_pair, cal, now, errors=()):
    """One pass: manage what is open, check the limits, look for new entries."""
    out = {"opened": [], "closed": [], "blocked": [], "errors": list(errors)}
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
        elif state["balance"] >= rules["account_size"] * (1 + rules["profit_target_pct"] / 100):
            state["status"], state["status_reason"] = "superata", "obiettivo del %s%% raggiunto" % rules[
                "profit_target_pct"]
            _event(state, now, "Obiettivo raggiunto: sfida superata")
    for pair in rules["pairs"]:
        bars = bars_by_pair.get(pair) or []
        b15 = completed(resample(bars), now)
        sigs = state["signals"].setdefault(pair, {})
        sigs["price"] = round(last[pair], 5) if pair in last else None
        for strat in rules["strategies"]:
            sig = signal_trend(pair, b15) if strat == "trend" else signal_london(pair, bars, b15, now)
            ev = news_near(cal, pair, now, rules["news_block_min"], rules["news_block_min"], rules["news_impacts"])
            if ev and sig.get("status") == "segnale":
                sig = dict(sig, status="bloccato dalla notizia: %s %s" % (ev["cur"], ev["title"]))
            sigs[strat] = sig
            if sig.get("status") != "segnale":
                continue
            key = "%s:%s" % (pair, strat)
            if state["seen_bars"].get(key) == sig.get("bar"):
                continue
            state["seen_bars"][key] = sig.get("bar")
            why = None
            if not rules.get("enabled", True):
                why = "simulazione in pausa"
            elif state["status"] != "attiva":
                why = "sfida %s" % state["status"]
            elif row["paused"]:
                why = "giornata in pausa"
            elif not can_enter(now, rules):
                why = "fuori dall'orario di entrata"
            elif any(p["pair"] == pair for p in state["positions"]):
                why = "già una posizione su %s" % pair
            elif len(state["positions"]) >= rules["max_open"]:
                why = "già %d posizioni aperte" % rules["max_open"]
            elif row["trades"] >= rules["max_trades_per_day"]:
                why = "già %d operazioni oggi" % rules["max_trades_per_day"]
            if why:
                out["blocked"].append({"pair": pair, "strategy": strat, "side": sig["side"], "why": why})
                continue
            pos = enter(state, rules, pair, strat, sig, last[pair], now)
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


def run_tick(now, offline=None):
    rules = load_rules()
    if not os.path.exists(RULES_PATH):
        common.write_json(RULES_PATH, rules)
    state = load_state(rules, now)
    if not fx_open(now) and not state["positions"]:
        state["checked"] = common.iso_z(now)
        common.write_json(STATE_PATH, state)
        return {"market": "chiuso", "summary": summary(state, rules)}
    cal = refresh_calendar(state, now, offline)
    bars, errors = {}, []
    for pair in sorted(set(rules["pairs"]) | {p["pair"] for p in state["positions"]}):
        try:
            bars[pair] = fetch_bars(pair, offline)
        except Exception as e:
            errors.append("%s: %s" % (pair, e))
    res = tick(state, rules, bars, cal, now, errors)
    common.write_json(STATE_PATH, state)
    last = {p: b[-1]["c"] for p, b in bars.items() if b}
    return {"market": "aperto", "result": res, "summary": summary(state, rules, last)}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Automatic forex paper trading with a news filter.")
    ap.add_argument("cmd", choices=["tick", "status", "pause", "resume", "reset"])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--now", help="ISO time (UTC if no offset) for tests")
    ap.add_argument("--offline", help="folder with PAIR.json Yahoo bars and calendar.json")
    a = ap.parse_args(argv)
    now = common.utcnow()
    if a.now:
        t = datetime.datetime.fromisoformat(a.now)
        now = (t - t.utcoffset()).replace(tzinfo=None) if t.utcoffset() is not None else t
    rules = load_rules()
    if a.cmd == "tick":
        doc = run_tick(now, a.offline)
    else:
        state = load_state(rules, now)
        if a.cmd in ("pause", "resume"):
            set_enabled(a.cmd == "resume", state, now)
            rules = load_rules()
        elif a.cmd == "reset":
            if os.path.exists(STATE_PATH):
                os.replace(STATE_PATH, STATE_PATH.replace(".json", "-%s.json" % now.strftime("%Y%m%d-%H%M%S")))
            state = new_state(rules, now)
        common.write_json(STATE_PATH, state)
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
