#!/usr/bin/env python3
"""Forex entry timer: says when a pair gives the entry, long or short.

    python3 fxentry.py check EURUSD                     # both strategies of the app
    python3 fxentry.py check EURUSD --setup london
    python3 fxentry.py check EURUSD --level 1.1750 --side long
    python3 fxentry.py watch EURUSD --every 60 --until 11:00
    python3 fxentry.py watchlist                        # every pair the scanner saved

Entries are decided on the last COMPLETED 15-minute bar. A trigger writes trader/fx/entry.json
for trader-fx-exit. It never places an order."""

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


import time  # noqa: E402


def level_signal(p, bs, now, level, sd, r, cal):
    """The first completed 15-minute close beyond the level, today, coming from the other side."""
    b15 = fx.completed(fx.resample(kit.known(bs, now)), now)
    if len(b15) < 2:
        return {"status": "dati insufficienti"}
    sgn = 1 if sd == "long" else -1
    last, prev = b15[-1], b15[-2]
    info = {"bar": common.iso_z(last["t"]), "level": level,
            "away_pips": round((level - last["c"]) * sgn / fx.pip(p), 1)}
    if (last["c"] - level) * sgn <= 0:
        return dict(info, status="in attesa")
    if (prev["c"] - level) * sgn > 0:
        return dict(info, status="rottura già avvenuta")
    ev = fx.news_near(cal, p, now, r["news_block_min"], r["news_block_min"], r["news_impacts"])
    if ev:
        return dict(info, status="bloccato dalla notizia: %s %s" % (ev["cur"], ev["title"]))
    if not fx.can_enter(now, r):
        return dict(info, status="segnale fuori orario (%s-%s)" % (r["trade_from"], r["trade_to"]))
    return dict(info, status="segnale", side=sd)


def check(p, a, now, r):
    cal = kit.calendar(now, a.offline)
    bs = kit.bars(p, a.offline)
    price = kit.last_price(p, bs, now)
    if a.level is not None:
        if not a.side:
            raise kit.FxError("con --level serve --side long o short")
        sigs = {"level": level_signal(p, bs, now, a.level, kit.side(a.side), r, cal)}
    else:
        sigs = kit.signals(p, bs, now, cal, r)
        if a.setup != "auto":
            sigs = {a.setup: sigs[a.setup]}
    hit = next(((k, s) for k, s in sigs.items() if s["status"] == "segnale"), None)
    entry = None
    if hit:
        k, s = hit
        entry = {"created": common.iso_z(now), "pair": p, "setup": k, "side": s["side"],
                 "price": round(price, kit.dec(p)), "stop_dist": s.get("stop_dist"), "bar": s["bar"], "signal": s}
        common.write_json(kit.ENTRY, entry)
    return {"pair": p, "price": round(price, kit.dec(p)), "signals": sigs, "entry": entry, "calendar_ok": cal["ok"]}


def describe(res, now):
    p = res["pair"]
    out = ["%s a %s, %s ora di Roma" % (p, kit.price_str(p, res["price"]), kit.rome_str(now))]
    for k, s in res["signals"].items():
        extra = ", mancano %s pip" % s["away_pips"] if s["status"] == "in attesa" and "away_pips" in s else ""
        out.append("  %s: %s%s" % (kit.STRATEGIES.get(k, "livello"), s["status"], extra))
    if res["entry"]:
        out.append("ENTRATA: %s %s. Salvata in %s, ora lo stop con trader-fx-exit" % (
            "COMPRA" if res["entry"]["side"] == "long" else "VENDI", p, kit.ENTRY))
    if not res["calendar_ok"]:
        out.append("ATTENZIONE: calendario notizie non disponibile, controlla le notizie a mano")
    return "\n".join(out)


def watch(p, a, r, clock=common.utcnow, sleep=time.sleep):
    until = kit.fx._hm(a.until or r["trade_to"])
    errors = 0
    while True:
        now = clock()
        if fx._mins(fx.rome(now)) >= until:
            print("Fine: nessuna entrata su %s entro le %s" % (p, a.until or r["trade_to"]))
            return 0
        try:
            res = check(p, a, now, r)
            errors = 0
            print(describe(res, now), flush=True)
            if res["entry"]:
                return 0
        except Exception as e:
            errors += 1
            print("%s: %s" % (p, e), flush=True)
            if errors >= 5:
                raise kit.FxError("5 errori di fila: mi fermo")
        sleep(a.every)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Entrata forex")
    ap.add_argument("cmd", choices=["check", "watch", "watchlist"])
    ap.add_argument("pair", nargs="?")
    ap.add_argument("--setup", choices=["auto"] + list(kit.STRATEGIES), default="auto")
    ap.add_argument("--level", type=float, help="entra sulla rottura di questo prezzo")
    ap.add_argument("--side", help="long o short, con --level")
    ap.add_argument("--every", type=int, default=60, help="secondi tra un controllo e l'altro (minimo 30)")
    ap.add_argument("--until", help="HH:MM di Roma")
    kit.common_args(ap)
    a = ap.parse_args(argv)
    now, r = kit.parse_now(a.now), kit.rules()
    a.every = max(30, a.every)
    if a.cmd == "watchlist":
        pairs = sorted({h["pair"] for h in kit.read(kit.WATCHLIST, "lancia prima fxscan.py now --write")["hits"]})
        if not pairs:
            print("La watchlist è vuota: nessun segnale all'ultima scansione")
            return 0
    elif not a.pair:
        raise kit.FxError("quale coppia? per esempio: fxentry.py check EURUSD")
    else:
        pairs = [kit.pair(a.pair)]
    if a.cmd == "watch":
        return watch(pairs[0], a, r)
    docs = []
    for p in pairs:
        res = check(p, a, now, r)
        docs.append(res)
        if not a.json:
            print(describe(res, now))
        if res["entry"]:
            break          # one entry at a time: entry.json holds one
    if a.json:
        kit.show(docs)
    return 0


if __name__ == "__main__":
    kit.run(main)
