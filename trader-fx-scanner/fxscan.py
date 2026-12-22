#!/usr/bin/env python3
"""Forex chart scanner: the app's two strategies plus daily setups on every dollar pair.

    python3 fxscan.py now                 # intraday: trend pullback and Asian range breakout
    python3 fxscan.py daily               # daily closes: 20-day breakout, 20-day average, oversold/overbought
    python3 fxscan.py now --pairs EURUSD GBPUSD --write

--write saves trader/fx/watchlist.json for trader-fx-news and trader-fx-entry. A scan is a list of
charts that match a rule, not a list of trades to take."""

import argparse
import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "dashboard"))
try:
    import fxkit as kit
except ImportError:
    sys.exit("ERRORE: manca la cartella dashboard/ (fxkit.py, forexsim.py, common.py) accanto alle skill.\\n"
             "Copiala insieme alle cartelle trader-*: le skill forex usano lo stesso motore dell'app Forex.")
fx, common = kit.fx, kit.common


DAILY = {  # keys of trader-scanner's find_setups; the short side is the same rule on the mirrored chart
    "breakout_20d": ("massimo di 20 giorni", "minimo di 20 giorni"),
    "reclaim_ma20": ("tornata sopra la media a 20 giorni", "tornata sotto la media a 20 giorni"),
    "oversold": ("ipervenduta (RSI sotto 30)", "ipercomprata (RSI sopra 70)"),
    "oversold_bounce": ("rimbalzo da ipervenduta", "discesa da ipercomprata")}


def scan_now(pairs, r, cal, now, offline):
    rows, errors = [], []
    for p in pairs:
        try:
            bs = kit.bars(p, offline)
            price = kit.last_price(p, bs, now)
        except Exception as e:
            errors.append("%s: %s" % (p, e))
            continue
        for name, s in kit.signals(p, bs, now, cal, r).items():
            rows.append(dict(s, pair=p, strategy=name, price=round(price, kit.dec(p))))
    rows.sort(key=lambda x: (x["status"] != "segnale", x["pair"]))
    return rows, errors


def daily_closes(bs, now):
    """Complete daily closes only: today's bar is still moving, Yahoo's weekend bars are dropped."""
    today = fx.rome(now).date()
    days = {}
    for b in bs:
        d = fx.rome(b["t"] + datetime.timedelta(hours=2)).date()
        if d < today and d.weekday() < 5:
            days[d] = b["c"]
    return [days[d] for d in sorted(days)]


def scan_daily(pairs, now, offline):
    find = common.load("trader-scanner", "scan.py").find_setups
    rows, errors = [], []
    for p in pairs:
        try:
            closes = daily_closes(kit.bars(p, offline, 180, "1d"), now)
        except Exception as e:
            errors.append("%s: %s" % (p, e))
            continue
        if len(closes) < 30:
            errors.append("%s: solo %d chiusure giornaliere (ne servono 30)" % (p, len(closes)))
            continue
        up, nums = find(closes)
        down, _ = find([1 / c for c in closes])
        for i, (tags, sd) in enumerate(((up, "long"), (down, "short"))):
            for t in tags:
                if t in DAILY:
                    rows.append({"pair": p, "strategy": t, "label": DAILY[t][i], "side": sd, "status": "segnale",
                                 "price": round(closes[-1], kit.dec(p)), "rsi": round(nums["rsi"], 1)})
    return rows, errors


def main(argv=None):
    ap = argparse.ArgumentParser(description="Scanner forex")
    ap.add_argument("cmd", choices=["now", "daily"], nargs="?", default="now")
    ap.add_argument("--pairs", nargs="+", help="di base tutte le coppie col dollaro")
    ap.add_argument("--write", action="store_true", help="salva trader/fx/watchlist.json")
    kit.common_args(ap)
    a = ap.parse_args(argv)
    now, r = kit.parse_now(a.now), kit.rules()
    pairs = [kit.pair(p) for p in a.pairs] if a.pairs else kit.PAIRS
    cal = {"ok": True}
    if a.cmd == "now":
        cal = kit.calendar(now, a.offline)
        rows, errors = scan_now(pairs, r, cal, now, a.offline)
    else:
        rows, errors = scan_daily(pairs, now, a.offline)
    hits = [x for x in rows if x["status"] == "segnale"]
    doc = {"created": common.iso_z(now), "scan": a.cmd, "calendar_ok": cal["ok"], "hits": hits, "errors": errors}
    if a.write and len(errors) < len(pairs):
        common.write_json(kit.WATCHLIST, doc)
    if a.json:
        kit.show(dict(doc, rows=rows))
        return 1 if len(errors) == len(pairs) else 0
    print("Scanner forex %s, %s ora di Roma: %d coppie, %d segnali" % (
        "giornaliero" if a.cmd == "daily" else "intraday", kit.rome_str(now), len(pairs) - len(errors), len(hits)))
    for x in rows:
        mark = "*" if x["status"] == "segnale" else " "
        if a.cmd == "daily":
            extra = "%s, RSI %s" % (x["label"], x["rsi"])
        else:
            extra = "%s: %s" % (kit.STRATEGIES[x["strategy"]], x["status"])
            extra += ", trend %s" % x["trend"] if "trend" in x else ""
            extra += ", range %s pip" % x["range_pips"] if "range_pips" in x else ""
        print("%s %s %-9s %-5s %s" % (mark, x["pair"], kit.price_str(x["pair"], x["price"]), x.get("side", ""), extra))
    if not cal["ok"]:
        print("ATTENZIONE: calendario notizie non disponibile, il filtro notizie non sta lavorando")
    for e in errors:
        print("Saltata " + e)
    return 1 if len(errors) == len(pairs) else 0


if __name__ == "__main__":
    kit.run(main)
