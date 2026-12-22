#!/usr/bin/env python3
"""Forex alerts: price levels, open trades, news and session openings. Each rings once.

    python3 fxalerts.py sessions                      # Tokyo, London, New York in Rome time
    python3 fxalerts.py add price EURUSD above 1.1750
    python3 fxalerts.py add news EURUSD --minutes 30
    python3 fxalerts.py add session london
    python3 fxalerts.py add time 21:25
    python3 fxalerts.py add trades                    # stop and target of every open paper trade
    python3 fxalerts.py list | check | remove --id 2

check looks at every bar since the last check, so a level touched in between still rings."""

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

SESSIONS = ("tokyo", "london", "newyork")
NAMES = {"tokyo": "Tokyo", "london": "Londra", "newyork": "New York"}


def opening(name, day):
    """UTC opening of a session on `day` (local 09:00 in Tokyo, 08:00 in London and New York)."""
    if name == "tokyo":                      # no summer time in Japan
        return datetime.datetime.combine(day, datetime.time(0))
    if name == "london":                     # same summer time dates as Rome, one hour behind
        return kit.rome_to_utc(datetime.datetime.combine(day, datetime.time(9)))
    return common.alerts().eastern_to_utc(datetime.datetime.combine(day, datetime.time(8)))


def price_hit(rule, bs, since, now):
    """Every bar still running at the last check or started after it, plus the latest price. The bar
    already running when the alert was created is left out: its high and low may be older than the alert."""
    bs = kit.known(bs, now)
    created, running = kit.stamp(rule["created"]), since - datetime.timedelta(minutes=5)
    seen = [b for b in bs if b["t"] >= created and b["t"] > running]
    up = rule["dir"] == "above"
    vals = [b["h"] if up else b["l"] for b in seen] + ([bs[-1]["c"]] if bs else [])
    return any(v >= rule["price"] if up else v <= rule["price"] for v in vals)


def trade_rules(positions):
    out = []
    for x in positions:
        long_ = x["side"] == "long"
        for what, d in (("stop", "below" if long_ else "above"), ("target", "above" if long_ else "below")):
            out.append({"type": "price", "pair": x["pair"], "dir": d, "price": x[what],
                        "label": "%s di %s %s" % (what, x["pair"], x["side"]), "position": x["id"]})
    return out


def evaluate(doc, bars_by_pair, cal, now):
    rang = []
    for x in doc["rules"]:
        since = kit.stamp(x.get("checked") or x["created"])
        if x["type"] == "price":
            if x.get("rang") or x["pair"] not in bars_by_pair:
                continue                         # no data: "checked" stays, so nothing is missed
            if price_hit(x, bars_by_pair[x["pair"]], since, now):
                x["rang"] = common.iso_z(now)
                rang.append("%s ha toccato %s%s" % (x["pair"], kit.price_str(x["pair"], x["price"]),
                                                    " (%s)" % x["label"] if x.get("label") else ""))
        elif x["type"] == "news":
            if not cal.get("ok"):
                continue
            for e in kit.upcoming(cal, now, x["minutes"] / 60.0, (x["pair"][:3], x["pair"][3:])):
                key = e["utc"] + e["cur"] + e["title"]
                if key not in x.setdefault("seen", []):
                    x["seen"] = (x["seen"] + [key])[-50:]
                    rang.append("%s: alle %s esce %s %s" % (x["pair"], kit.rome_str(kit.stamp(e["utc"])), e["cur"], e["title"]))
        else:
            day = fx.rome(now).date()
            t = opening(x["session"], day) if x["type"] == "session" else kit.rome_to_utc(
                datetime.datetime.combine(day, datetime.time(*divmod(fx._hm(x["at"]), 60))))
            if day.weekday() < 5 and since < t <= now:
                rang.append("Apre %s" % NAMES[x["session"]] if x["type"] == "session" else "Sono le %s" % x["at"])
        x["checked"] = common.iso_z(now)
    return rang


def words(x):
    if x["type"] == "price":
        return "%s %s %s%s%s" % (x["pair"], "sopra" if x["dir"] == "above" else "sotto",
                                 kit.price_str(x["pair"], x["price"]), " (%s)" % x["label"] if x.get("label") else "",
                                 ", già suonato" if x.get("rang") else "")
    if x["type"] == "news":
        return "notizie importanti su %s, %d minuti prima" % (x["pair"], x["minutes"])
    return "apertura di %s" % NAMES[x["session"]] if x["type"] == "session" else "alle %s, ora di Roma" % x["at"]


def build(what, args, minutes):
    try:
        if what == "price":
            p, d, v = args
            d = {"sopra": "above", "sotto": "below"}.get(d, d)
            if d not in ("above", "below") or not 0 < float(v) < 1e6:
                raise ValueError
            return [{"type": "price", "pair": kit.pair(p), "dir": d, "price": float(v)}]
        if what == "news":
            if minutes < 1:
                raise ValueError
            return [{"type": "news", "pair": kit.pair(args[0]), "minutes": minutes}]
        if what == "session":
            if args[0] not in SESSIONS:
                raise ValueError
            return [{"type": "session", "session": args[0]}]
        if what == "time":
            datetime.time(*divmod(fx._hm(args[0]), 60))
            return [{"type": "time", "at": args[0]}]
    except (ValueError, IndexError):
        pass
    raise kit.FxError("avviso non valido. Esempi: price EURUSD above 1.1750, news EURUSD, session london, time 21:25, trades")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Avvisi forex")
    ap.add_argument("cmd", choices=["add", "list", "check", "remove", "sessions"])
    ap.add_argument("what", nargs="*")
    ap.add_argument("--minutes", type=int, default=30)
    ap.add_argument("--id", type=int)
    kit.common_args(ap)
    a = ap.parse_args(argv)
    now, r = kit.parse_now(a.now), kit.rules()
    if a.cmd == "sessions":
        for s in SESSIONS:
            print("%-9s apre alle %s, ora di Roma" % (NAMES[s], fx.rome(opening(s, fx.rome(now).date())).strftime("%H:%M")))
        return 0
    doc = common.read_json(kit.ALERTS) or {"next_id": 1, "rules": []}
    rang, errors = [], []
    if a.cmd == "add":
        if not a.what:
            build("", [], 1)
        if a.what[0] == "trades":
            have = {(x.get("position"), x.get("price")) for x in doc["rules"]}
            new = [x for x in trade_rules(kit.account(r, now)["positions"]) if (x["position"], x["price"]) not in have]
        else:
            new = build(a.what[0], a.what[1:], a.minutes)
        for x in new:
            doc["rules"].append(dict(x, id=doc["next_id"], created=common.iso_z(now)))
            doc["next_id"] += 1
    elif a.cmd == "remove":
        keep = [x for x in doc["rules"] if x["id"] != a.id]
        if len(keep) == len(doc["rules"]):
            raise kit.FxError("nessun avviso con id %s" % a.id)
        doc["rules"] = keep
    elif a.cmd == "check":
        bs = {}
        for p in sorted({x["pair"] for x in doc["rules"] if x["type"] == "price" and not x.get("rang")}):
            try:
                bs[p] = kit.bars(p, a.offline)
            except Exception as e:
                errors.append("%s: %s" % (p, e))
        cal = {}
        if any(x["type"] == "news" for x in doc["rules"]):
            cal = kit.calendar(now, a.offline)
            if not cal["ok"]:
                errors.append("calendario notizie non disponibile")
        rang = evaluate(doc, bs, cal, now)
    if a.cmd != "list":
        common.write_json(kit.ALERTS, doc)
    if a.json:
        kit.show({"rang": rang, "errors": errors, "rules": doc["rules"]})
        return 0
    if a.cmd == "check":
        print("\n".join("AVVISO: " + x for x in rang) or "Niente di nuovo")
        for e in errors:
            print("Non controllato " + e)
    else:
        print("\n".join("%d  %s" % (x["id"], words(x)) for x in doc["rules"]) or "Nessun avviso")
    return 0


if __name__ == "__main__":
    kit.run(main)
