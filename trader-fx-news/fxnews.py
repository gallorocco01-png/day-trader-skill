#!/usr/bin/env python3
"""Forex news: the economic calendar by pair and the central banks' own press feeds.

    python3 fxnews.py                         # next 24 hours, high impact, all dollar pairs
    python3 fxnews.py --pairs EURUSD --hours 48 --medium
    python3 fxnews.py --banks                 # Fed, ECB, Bank of England press releases, last 48 hours

For each pair it says whether a new trade is blocked now and when the block ends."""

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


BANKS = {"USD": ("Fed", "https://www.federalreserve.gov/feeds/press_monetary.xml"),
         "EUR": ("BCE", "https://www.ecb.europa.eu/rss/press.html"),
         "GBP": ("Bank of England", "https://www.bankofengland.co.uk/rss/news")}


def blocked(p, cal, now, r):
    """The release that blocks new trades on `p` now, and when the block ends (None if free)."""
    m = datetime.timedelta(minutes=r["news_block_min"])
    evs = [e for e in cal.get("events", []) if e["cur"] in (p[:3], p[3:]) and e["impact"] in r["news_impacts"]]
    hit, end = None, now
    for e in evs:            # sorted by time: back-to-back releases make one longer block
        t = kit.stamp(e["utc"])
        if t - m <= end and t + m >= now and (hit is not None or t - m <= now):
            hit, end = hit or e, max(end, t + m)
    return {"event": "%s %s" % (hit["cur"], hit["title"]), "until": common.iso_z(end)} if hit else None


def bank_news(curs, now, hours, offline):
    news = common.load("trader-news", "news.py")
    get = news.Fetcher(offline=offline)
    out, errors = [], []
    for c in curs:
        if c not in BANKS:
            continue
        name, url = BANKS[c]
        try:
            items = news.parse_rss(get.get(url, "bank-%s.xml" % c), c)
        except (news.NewsError, OSError) as e:
            errors.append("%s: %s" % (name, e))
            continue
        for it in items:
            if it["time"] is None:
                continue
            t = it["time"].replace(tzinfo=None)
            if now - datetime.timedelta(hours=hours) <= t <= now:
                out.append({"utc": common.iso_z(t), "bank": name, "cur": c, "title": it["title"], "link": it["link"]})
    out.sort(key=lambda x: x["utc"], reverse=True)
    return out, errors


def main(argv=None):
    ap = argparse.ArgumentParser(description="Notizie forex")
    ap.add_argument("--pairs", nargs="+", help="di base la watchlist, poi tutte")
    ap.add_argument("--hours", type=float, help="quante ore avanti (24) o indietro con --banks (48)")
    ap.add_argument("--medium", action="store_true", help="anche le notizie di impatto medio")
    ap.add_argument("--banks", action="store_true", help="comunicati di Fed, BCE e Bank of England")
    kit.common_args(ap)
    a = ap.parse_args(argv)
    now, r = kit.parse_now(a.now), kit.rules()
    if a.pairs:
        pairs = [kit.pair(p) for p in a.pairs]
    else:
        hits = (common.read_json(kit.WATCHLIST, {}) or {}).get("hits", [])
        pairs = sorted({h["pair"] for h in hits}) or kit.PAIRS
    curs = [c for c in kit.CURRENCIES if any(c in (p[:3], p[3:]) for p in pairs)]
    if a.banks:
        items, errors = bank_news(curs, now, a.hours or 48, a.offline)
        if a.json:
            kit.show({"items": items, "errors": errors})
        else:
            print("Comunicati delle banche centrali, ultime %g ore: %d" % (a.hours or 48, len(items)))
            for i in items:
                print("  %s  %s: %s\n      %s" % (kit.rome_str(kit.stamp(i["utc"])), i["bank"], i["title"], i["link"]))
            for e in errors:
                print("Non letto " + e)
        return 1 if errors and not items else 0
    cal = kit.calendar(now, a.offline)
    if not cal["ok"]:
        raise kit.FxError("calendario non disponibile (%s): non si può escludere una notizia, meglio non entrare"
                          % (cal.get("error") or "vuoto"))
    evs = kit.upcoming(cal, now, a.hours or 24, curs, ("High", "Medium") if a.medium else ("High",), 1)
    status = {p: blocked(p, cal, now, r) for p in pairs}
    if a.json:
        kit.show({"now": common.iso_z(now), "events": evs, "blocked": status})
        return 0
    print("Notizie forex, %s ora di Roma: %d nelle prossime %g ore" % (kit.rome_str(now), len(evs), a.hours or 24))
    for e in evs:
        t = kit.stamp(e["utc"])
        mins = int((t - now).total_seconds() // 60)
        when = "uscita" if mins < 0 else "tra %dh%02d" % (mins // 60, mins % 60)
        print("  %s  %-9s %s %-6s %s  (atteso %s, precedente %s)" % (
            kit.rome_str(t), when, e["cur"], {"High": "ALTA", "Medium": "media"}[e["impact"]], e["title"],
            e["forecast"] or "n.d.", e["previous"] or "n.d."))
    for p, b in status.items():
        print("%s: %s" % (p, "BLOCCATA fino alle %s per %s" % (kit.rome_str(kit.stamp(b["until"])), b["event"])
                          if b else "libera"))
    return 0


if __name__ == "__main__":
    kit.run(main)
