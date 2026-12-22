#!/usr/bin/env python3
"""Forex exit planner: stop and target in pips, before the entry, long or short.

    python3 fxexit.py plan --write                              # from trader/fx/entry.json
    python3 fxexit.py plan --stop atr:1.5 --target 2R --write
    python3 fxexit.py plan --pair EURUSD --side short --stop pips:15 --target price:1.1650
    python3 fxexit.py show

Stops: signal (the strategy's own, the default), pips:X, atr:K (15-minute ATR), price:X.
Same arithmetic as the Forex app: the spread is part of the risk. Writes trader/fx/plan.json."""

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


def number(text, what):
    try:
        x = float(text)
    except ValueError:
        x = 0
    if x <= 0 or x != x or x == float("inf"):
        raise kit.FxError("%s non valido: %s" % (what, text))
    return x


def stop_from(rule, p, entry, bs, now):
    """-> (stop_dist, stop, words)"""
    kind, _, val = rule.partition(":")
    if kind == "signal":
        if not entry or not entry.get("stop_dist"):
            raise kit.FxError("nessuno stop dal segnale: scegli --stop atr:1.5, pips:X o price:X")
        return entry["stop_dist"], None, "stop della strategia"
    x = number(val, "stop")
    if kind == "pips":
        return x * fx.pip(p), None, "%g pip" % x
    if kind == "price":
        return None, x, "prezzo scelto da te"
    if kind == "atr":
        b15 = fx.completed(fx.resample(kit.known(bs, now)), now)
        if len(b15) < 15:
            raise kit.FxError("servono almeno 15 candele da 15 minuti per l'ATR")
        a = fx.atr(b15)[-1]
        return x * a, None, "%g x ATR (%.1f pip)" % (x, a / fx.pip(p))
    raise kit.FxError("stop non valido: %s (signal, pips:X, atr:K, price:X)" % rule)


def build(a, now, r):
    entry = None
    if a.pair or a.side:
        if not (a.pair and a.side):
            raise kit.FxError("servono sia --pair sia --side")
        p, sd = kit.pair(a.pair), kit.side(a.side)
    else:
        entry = kit.read(kit.ENTRY, "lancia prima fxentry.py check, oppure usa --pair e --side")
        old = kit.check_age(entry, now, r["order_valid_min"], "l'entrata")
        if old:
            raise kit.FxError(old + ": ricontrolla con fxentry.py")
        p, sd = entry["pair"], entry["side"]
    if fx.must_be_flat(now, r):
        raise kit.FxError("dopo le %s si resta fuori fino a domani" % r["flat_at"])
    rule = a.stop or ("signal" if entry and entry.get("stop_dist") else "atr:1.5")
    bs = [] if a.price else kit.bars(p, a.offline)
    if a.price and rule.startswith("atr"):
        bs = kit.bars(p, a.offline)
    price = number(a.price, "prezzo") if a.price else kit.last_price(p, bs, now)
    dist, stop, words = stop_from(rule, p, entry, bs, now)
    kind, _, val = (a.target or "%gR" % fx.target_r(r)).partition(":")
    tr = tgt = None
    if kind == "price":
        tgt = number(val, "target")
    elif kind.upper().endswith("R") and not val:
        tr = number(kind[:-1], "target")
    else:
        raise kit.FxError("target non valido: %s (2R, 1.5R o price:X)" % a.target)
    pl = kit.plan(p, sd, price, r, dist, stop, tr, tgt)
    pl.update(created=common.iso_z(now), setup=entry["setup"] if entry else "manuale", stop_rule=words,
              flat_at=r["flat_at"], bar=entry["bar"] if entry else None)
    return pl


def describe(pl):
    p = pl["pair"]
    s = lambda k: kit.price_str(p, pl[k])  # noqa: E731
    return "\n".join([
        "Piano: %s %s (%s)" % ("COMPRA" if pl["side"] == "long" else "VENDI", p, pl["setup"]),
        "  Entrata  %s  (spread di %s pip compreso)" % (s("entry"), pl["spread_pips"]),
        "  Stop     %s  a %s pip, %s" % (s("stop"), pl["stop_pips"], pl["stop_rule"]),
        "  Target   %s  a %s pip, %gR" % (s("target"), pl["target_pips"], round(pl["target_r"], 2)),
        "  Chiusura comunque entro le %s, ora di Roma. Lo stop è un piano, non una garanzia." % pl["flat_at"]])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Stop e target forex")
    ap.add_argument("cmd", choices=["plan", "show"], nargs="?", default="plan")
    ap.add_argument("--pair")
    ap.add_argument("--side")
    ap.add_argument("--price", help="prezzo di partenza (di base l'ultimo di Yahoo)")
    ap.add_argument("--stop", help="signal, pips:X, atr:K, price:X")
    ap.add_argument("--target", help="2R, 1.5R, price:X")
    ap.add_argument("--write", action="store_true")
    kit.common_args(ap)
    a = ap.parse_args(argv)
    if a.cmd == "show":
        pl = kit.read(kit.PLAN, "nessun piano salvato")
    else:
        pl = build(a, kit.parse_now(a.now), kit.rules())
        if a.write:
            common.write_json(kit.PLAN, pl)
    if a.json:
        kit.show(pl)
    else:
        print(describe(pl))
    return 0


if __name__ == "__main__":
    kit.run(main)
