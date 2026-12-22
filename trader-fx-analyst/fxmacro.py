#!/usr/bin/env python3
"""Forex macro analyst: which currencies are strong, and what the week's data say.

    python3 fxmacro.py                    # strength of 8 currencies over 1, 5 and 20 days
    python3 fxmacro.py --pair EURUSD      # the two currencies side by side, with this week's releases

It takes the place of trader-analyst: a currency has no earnings report, it has inflation, jobs and a
central bank. Strength is measured on Yahoo daily closes; the calendar has forecasts, not results."""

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

import math  # noqa: E402

LOWER_IS_BETTER = ("unemployment", "jobless", "claimant")
SPANS = (1, 5, 20)


def strength(closes):
    """{currency: {days: %}}: each currency's move against the average of all eight.
    closes: {pair: [daily closes, oldest first]}"""
    out = {}
    for n in SPANS:
        move = {"USD": 0.0}
        for p, c in closes.items():
            if len(c) > n:
                m = math.log(c[-1] / c[-1 - n]) * 100
                move[p[:3] if p.endswith("USD") else p[3:]] = m if p.endswith("USD") else -m
        avg = sum(move.values()) / len(move)
        for cur, m in move.items():
            out.setdefault(cur, {})[n] = round(m - avg, 2)
    return out


def number(text):
    t = str(text or "").strip().replace(",", "").replace("<", "")
    mult = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}.get(t[-1:].upper(), 1)
    try:
        return float(t.rstrip("%KMBTkmbt")) * mult
    except ValueError:
        return None


def reading(e):
    """The forecast against the previous figure, in words. A rule of thumb, not a prediction."""
    f, p = number(e["forecast"]), number(e["previous"])
    if f is None or p is None:
        return "nessuna stima"
    if f == p:
        return "atteso uguale a prima"
    good = (f > p) != any(w in e["title"].lower() for w in LOWER_IS_BETTER)
    return "atteso %s, di solito %s per %s" % ("più alto" if f > p else "più basso", "un bene" if good else "un male", e["cur"])


def closes_now(bs):
    """Daily closes without weekend bars; the last one is the price of the moment."""
    days = {}
    for b in bs:
        d = fx.rome(b["t"] + datetime.timedelta(hours=2)).date()
        if d.weekday() < 5:
            days[d] = b["c"]
    return [days[d] for d in sorted(days)]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Analista macro forex")
    ap.add_argument("--pair")
    kit.common_args(ap)
    a = ap.parse_args(argv)
    now = kit.parse_now(a.now)
    p = kit.pair(a.pair) if a.pair else None
    closes, errors = {}, []
    for x in kit.PAIRS:
        try:
            closes[x] = closes_now(kit.known(kit.bars(x, a.offline, 180, "1d"), now))
        except Exception as e:
            errors.append("%s: %s" % (x, e))
    if not closes:
        raise kit.FxError("nessun prezzo: " + "; ".join(errors))
    st = strength(closes)
    if p and not all(5 in st.get(c, {}) for c in (p[:3], p[3:])):
        raise kit.FxError("mancano i prezzi per %s" % p)
    cal = kit.calendar(now, a.offline)
    curs = (p[:3], p[3:]) if p else kit.CURRENCIES
    evs = [dict(e, reading=reading(e)) for e in cal.get("events", [])
           if e["cur"] in curs and e["impact"] == "High"]
    if a.json:
        kit.show({"now": common.iso_z(now), "strength": st, "events": evs, "calendar_ok": cal["ok"], "errors": errors})
        return 0
    print("Forza delle valute, %s ora di Roma (scarto %% dalla media delle %d valute)" % (kit.rome_str(now), len(st)))
    print("  valuta   1 giorno  5 giorni  20 giorni")
    for c in sorted(st, key=lambda c: -st[c].get(5, 0)):
        if c in curs:
            print("  %-8s %8s  %8s  %9s" % ((c,) + tuple("%+.2f" % st[c][n] if n in st[c] else "n.d." for n in SPANS)))
    if p:
        d = st[p[:3]][5] - st[p[3:]][5]
        print("%s in 5 giorni: %s più forte di %s di %.2f punti" % ((p,) + ((p[:3], p[3:]) if d >= 0 else (p[3:], p[:3])) + (abs(d),)))
    print("Dati importanti della settimana:" if evs else "Nessun dato importante in calendario questa settimana")
    for e in evs:
        t = kit.stamp(e["utc"])
        print("  %s %s %s %s: %s" % (kit.rome_str(t), "(uscito)" if t < now else "", e["cur"], e["title"], e["reading"]))
    if not cal["ok"]:
        print("ATTENZIONE: calendario non aggiornato")
    for e in errors:
        print("Saltata " + e)
    return 0


if __name__ == "__main__":
    kit.run(main)
