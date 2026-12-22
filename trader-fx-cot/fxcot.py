#!/usr/bin/env python3
"""Forex big players: how large speculators are positioned, from the CFTC's weekly COT report.

    python3 fxcot.py                      # every currency
    python3 fxcot.py --currencies EUR JPY

It takes the place of trader-pelosi: nobody discloses politicians' currency trades, but the US regulator
publishes every week how futures traders are positioned. Net = longs minus shorts of the non-commercial
traders (funds). The report counts Tuesday's positions and comes out on Friday, so it is always late:
it is background, never an entry signal."""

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

import concurrent.futures  # noqa: E402
import json  # noqa: E402
import urllib.parse  # noqa: E402

URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"      # Legacy report, futures only
CODES = {"EUR": "099741", "GBP": "096742", "JPY": "097741", "CHF": "092741", "CAD": "090741",
         "AUD": "232741", "NZD": "112741"}
WEEKS = 156


def fetch(cur, offline=None):
    if offline:
        with open(os.path.join(offline, "cot-%s.json" % cur), encoding="utf-8") as fh:
            return json.load(fh)
    q = urllib.parse.urlencode({"cftc_contract_market_code": CODES[cur], "$limit": WEEKS,
                                "$order": "report_date_as_yyyy_mm_dd DESC"})
    return json.loads(common.alerts().fetch(URL + "?" + q, 30))


def analyse(cur, rows, now):
    """The latest report, the change over a week (around holidays reports can be days apart) and where the net sits in the last 3 years."""
    seen = {}
    for x in rows:
        try:
            day = x["report_date_as_yyyy_mm_dd"][:10]
            lo, sh = int(float(x["noncomm_positions_long_all"])), int(float(x["noncomm_positions_short_all"]))
        except (KeyError, ValueError, TypeError):
            continue
        if day <= now.date().isoformat():
            seen[day] = (lo, sh)
    if len(seen) < 2:
        raise kit.FxError("dati CFTC insufficienti per %s" % cur)
    days = sorted(seen)
    nets = [seen[d][0] - seen[d][1] for d in days]
    week = datetime.date.fromisoformat(days[-1]) - datetime.timedelta(days=6)
    old = max((i for i, d in enumerate(days) if d <= week.isoformat()), default=0)
    net, lo, hi = nets[-1], min(nets), max(nets)
    out = {"cur": cur, "date": days[-1], "previous": days[old], "long": seen[days[-1]][0], "short": seen[days[-1]][1],
           "net": net, "change": net - nets[old], "reports": len(nets),
           "position": round((net - lo) / (hi - lo) * 100) if hi > lo and len(nets) >= 26 else None,
           "days_old": (now.date() - datetime.date.fromisoformat(days[-1])).days}
    pos = out["position"]
    out["reading"] = ("molto affollata al rialzo" if pos is not None and pos >= 90 else
                      "molto affollata al ribasso" if pos is not None and pos <= 10 else
                      "speculatori al rialzo" if net > 0 else "speculatori al ribasso")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Posizioni dei grandi speculatori (COT)")
    ap.add_argument("--currencies", nargs="+", default=list(CODES))
    kit.common_args(ap, "cartella con cot-EUR.json...")
    a = ap.parse_args(argv)
    now = kit.parse_now(a.now)
    curs = [c.upper() for c in a.currencies]
    for c in curs:
        if c not in CODES:
            raise kit.FxError("valuta non gestita: %s (uso %s)" % (c, ", ".join(CODES)))
    rows, errors = [], []
    with concurrent.futures.ThreadPoolExecutor(3) as pool:       # three at a time: the CFTC's server is slow
        jobs = [(c, pool.submit(fetch, c, a.offline)) for c in curs]
    for c, job in jobs:
        try:
            rows.append(analyse(c, job.result(), now))
        except Exception as e:
            errors.append("%s: %s" % (c, e))
    if a.json:
        kit.show({"rows": rows, "errors": errors})
        return 0 if rows else 1
    if rows:
        print("Grandi speculatori sui future contro dollaro (CFTC). Posizione: 0 minimo, 100 massimo del periodo")
    for x in rows:
        print("  %s  netto %+9d (%+d dal %s)  posizione %s  %s  [dati del %s, %d giorni fa]" % (
            x["cur"], x["net"], x["change"], x["previous"], x["position"] if x["position"] is not None else "n.d.",
            x["reading"], x["date"], x["days_old"]))
    for e in errors:
        print("Non letto " + e)
    return 0 if rows else 1


if __name__ == "__main__":
    kit.run(main)
