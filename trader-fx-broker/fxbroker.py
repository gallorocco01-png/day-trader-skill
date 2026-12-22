#!/usr/bin/env python3
"""Forex paper broker: opens the checked order on the skills' own simulated account.

    python3 fxbroker.py show
    python3 fxbroker.py approve --reply "sì"     # the user's own words, only after PASS
    python3 fxbroker.py update                     # stops, targets, news, evening close
    python3 fxbroker.py close --id 3
    python3 fxbroker.py status | log

It has no connection to a real broker and no way to send a real order. The ticket it prints is in MT5
terms, so the user can copy it by hand on a demo account."""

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

import re  # noqa: E402

risk = common.load("trader-fx-risk", "fxrisk.py")
YES = {"si", "sì", "sí", "yes"}
ALSO = {"autorizzo", "confermo", "procedi", "grazie", "buy", "sell", "compra", "vendi", "lotti", "su", "a", "apri", "di"}
MAX_DRIFT = 0.2        # the price may have moved at most this share of the risk since the plan


def is_yes(reply, o):
    """A plain yes to this order. Any other word, number or question mark makes it not a yes."""
    if "?" in (reply or ""):
        return False
    words = re.findall(r"[^\W_]+(?:\.\d+)?", (reply or "").lower())
    if not words or words[0] not in YES:
        return False
    here = {o["pair"].lower(), "%.2f" % o["lots"], "%g" % o["lots"]}
    here |= {"buy", "compra"} if o["side"] == "long" else {"sell", "vendi"}
    other = {"sell", "vendi"} if o["side"] == "long" else {"buy", "compra"}
    return all(w in YES | ALSO | here and w not in other for w in words[1:])


def ready(o, r, now):
    """Why this order can't be opened yet (None when it can)."""
    v = common.read_json(kit.RISK, {}) or {}
    if v.get("id") != o.get("id") or kit.order_id(o) != o.get("id"):
        return "trader-fx-risk non ha controllato questo ordine esatto"
    if v["verdict"] != "PASS":
        return "bloccato da trader-fx-risk: " + "; ".join(v["reasons"])
    return kit.check_age(v, now, r["order_valid_min"], "il controllo del rischio")


def open_order(o, state, r, price, cal, now):
    """Open through forexsim at the current price. The stop and the target stay where the plan put them."""
    sgn = 1 if o["side"] == "long" else -1
    sp = fx.spread(o["pair"], r)
    dist = abs(o["entry"] - o["stop"])
    entry = price + sgn * sp
    if abs(entry - o["entry"]) > MAX_DRIFT * dist:
        raise kit.FxError("il prezzo si è spostato troppo (%s, il piano era %s): rifai il piano" % (
            kit.price_str(o["pair"], entry), kit.price_str(o["pair"], o["entry"])))
    bad, _ = risk.check(o, state, r, cal, now)       # again, with what is true now
    if bad:
        raise kit.FxError("non posso aprirlo: " + "; ".join(bad))
    stop_dist = (price - o["stop"]) * sgn
    new_dist = stop_dist + sp
    rr = dict(r, target_r=(o["target"] - entry) * sgn / new_dist,
              # a hair more than the order's risk so that rounding does not lose a step; never more lots than asked
              risk_per_trade_pct=(o["risk_usd"] + 1) / state["balance"] * 100)
    pos = fx.enter(state, rr, o["pair"], o["setup"], {"side": o["side"], "stop_dist": stop_dist}, price, now,
                   context=fx.build_context(None, o["pair"], cal, now, r))
    if not pos:
        raise kit.FxError("ordine troppo piccolo al prezzo attuale")
    pos["units"] = min(pos["units"], o["units"])
    pos["lots"] = round(pos["units"] / 100000, 2)
    pos["risk_usd"] = round(kit.loss_at(o["pair"], o["side"], pos["units"], pos["entry"], pos["stop"], r), 2)
    pos["ticket"] = fx.mt5_ticket(pos["pair"], pos["side"], pos["lots"], pos["stop"], pos["target"])
    pos["order"] = o["id"]
    return pos


def print_account(state, r, last=None):
    s = fx.summary(state, dict(r, strategies=list(kit.STRATEGIES)), last)
    print("Conto di prova delle skill: saldo %.2f $ (%+.2f $), %d operazioni chiuse, stato %s" % (
        s["balance"], s["profit"], s["trades"], s["status"]))
    for x in state["positions"]:
        now_ = "  adesso %+.2f $" % fx.pnl_usd(x["pair"], x["side"], x["units"], x["entry"], last[x["pair"]]) \
            if last and x["pair"] in last else ""
        print("  %d  %s  entrata %s%s" % (x["id"], x["ticket"], kit.price_str(x["pair"], x["entry"]), now_))


def print_closed(rows):
    for c in rows:
        print("Chiusa %s %s: %+.2f $, %+.1f pip (%s)" % (c["pair"], c["side"], c["pnl"], c["pips"], c["reason"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Broker forex simulato (nessun ordine reale)")
    ap.add_argument("cmd", choices=["show", "approve", "update", "close", "status", "log"])
    ap.add_argument("--reply", help="la risposta dell'utente, parola per parola")
    ap.add_argument("--id", type=int)
    kit.common_args(ap)
    a = ap.parse_args(argv)
    now, r = kit.parse_now(a.now), kit.rules()
    if a.cmd == "log":
        st = kit.account(r, now)
        if a.json:
            kit.show(st["closed"])
        else:
            print(fx.format_diary(fx.diary(st, r)))
        return 0
    if a.cmd == "show":
        o = kit.read(kit.ORDER, "lancia prima fxsize.py --write")
        why = ready(o, r, now)
        if a.json:
            kit.show({"order": o, "ready": not why, "why": why})
        else:
            print("SIMULATO · %s" % o["ticket"])
            print("  perdita massima circa %.2f $, guadagno al target %.2f $" % (o["risk_usd"], o["gain_usd"]))
            print("  " + ("NON PRONTO: " + why if why else "PRONTO: serve il tuo sì"))
        return 0
    cal = kit.calendar(now, a.offline)
    state, closed = kit.refresh_account(r, cal, now, a.offline)
    opened = None
    if a.cmd == "approve":
        o = kit.read(kit.ORDER, "lancia prima fxsize.py --write")
        if any(x.get("order") == o.get("id") for x in state["positions"] + state["closed"]):
            raise kit.FxError("questo ordine è già stato aperto")
        why = ready(o, r, now)
        if why:
            raise kit.FxError(why)
        if not is_yes(a.reply, o):
            raise kit.FxError("non è un sì chiaro a questo ordine: chiedi di nuovo")
        price = kit.last_price(o["pair"], kit.bars(o["pair"], a.offline), now)
        opened = open_order(o, state, r, price, cal, now)
        common.write_json(kit.ACCOUNT, state)
    elif a.cmd == "close":
        pos = next((x for x in state["positions"] if x["id"] == a.id), None)
        if not pos:
            raise kit.FxError("nessuna posizione aperta con id %s" % a.id)
        price = kit.last_price(pos["pair"], kit.bars(pos["pair"], a.offline), now)
        closed.append(fx._close(state, r, pos, price, now, "chiusa a mano"))
        common.write_json(kit.ACCOUNT, state)
    last = {}
    for x in state["positions"]:
        last[x["pair"]] = kit.known(kit.bars(x["pair"], a.offline), now)[-1]["c"]
    if a.json:
        kit.show({"opened": opened, "closed": closed, "positions": state["positions"], "balance": state["balance"]})
        return 0
    if opened:
        print("Aperta (SIMULATA): %s, entrata %s, rischio %.2f $" % (
            opened["ticket"], kit.price_str(opened["pair"], opened["entry"]), opened["risk_usd"]))
    print_closed(closed)
    print_account(state, r, last)
    return 0


if __name__ == "__main__":
    kit.run(main)
