#!/usr/bin/env python3
"""Forex risk manager: PASS or BLOCK for the order in trader/fx/order.json.

    python3 fxrisk.py

It checks the app's own rules (hours, news, open trades, trades per day, daily brake) and what is
specific to forex: margin and trades that are really the same bet on the dollar. When something can't
be checked (no calendar, old price) the answer is BLOCK. Writes trader/fx/risk.json, valid 10 minutes."""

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

def check(o, state, r, cal, now):
    """-> (reasons to block, warnings)"""
    bad, warn = [], []
    p, bal = o["pair"], state["balance"]
    sgn = 1 if o["side"] == "long" else -1
    if kit.order_id(o) != o.get("id"):
        bad.append("l'ordine è stato modificato dopo il calcolo dei lotti: rifai trader-fx-budget")
    old = kit.check_age(o, now, r["order_valid_min"], "il piano")
    if old:
        bad.append(old + ": rifai trader-fx-exit")
    if not (o["stop"] - o["entry"]) * sgn < 0 < (o["target"] - o["entry"]) * sgn:
        bad.append("stop o target dalla parte sbagliata")
    if o["target_r"] < r["min_reward_risk"]:
        bad.append("target troppo vicino: %.2fR, minimo %gR" % (o["target_r"], r["min_reward_risk"]))
    if not cal.get("ok"):
        bad.append("calendario notizie non disponibile: non posso escludere una notizia in arrivo")
    why = fx.entry_block(state, r, p, now, cal)
    if why:
        bad.append(why)
    # the loss is worked out again here: the number written in the file is not trusted
    loss = kit.loss_at(p, o["side"], o["units"], o["entry"], o["stop"], r)
    cap = bal * r["risk_per_trade_pct"] / 100
    if loss > cap + 0.01:
        bad.append("rischio di %.2f $, massimo %.2f $ (%g%%)" % (loss, cap, r["risk_per_trade_pct"]))
    pos = state["positions"]
    row = fx.day_row(state, fx.rome(now).date().isoformat(), bal)
    worst = -row["pnl"] + sum(x["risk_usd"] for x in pos) + loss
    brake = r["account_size"] * r["own_daily_stop_pct"] / 100
    if worst > brake:
        bad.append("se va tutto male oggi perdi %.2f $, oltre il freno di %.2f $" % (worst, brake))
    m = sum(kit.margin(x["pair"], x["units"], x["entry"], r) for x in pos) + kit.margin(p, o["units"], o["entry"], r)
    if m > bal * r["margin_max_pct"] / 100:
        bad.append("margine di %.2f $, oltre il %g%% del saldo" % (m, r["margin_max_pct"]))
    usd = kit.usd_side(p, o["side"])
    same = [x for x in pos if kit.usd_side(x["pair"], x["side"]) == usd]
    if same:
        tot = loss + sum(x["risk_usd"] for x in same)
        text = "%s puntano tutte su un dollaro %s: rischio sommato %.2f $" % (
            ", ".join([x["pair"] for x in same] + [p]), "forte" if usd > 0 else "debole", tot)
        if tot > bal * r["max_usd_risk_pct"] / 100 + 0.01:
            bad.append(text + ", massimo %.2f $" % (bal * r["max_usd_risk_pct"] / 100))
        else:
            warn.append(text + ". È quasi la stessa scommessa")
    return bad, warn


def main(argv=None):
    ap = argparse.ArgumentParser(description="Controllo del rischio forex")
    kit.common_args(ap)
    a = ap.parse_args(argv)
    now, r = kit.parse_now(a.now), kit.rules()
    o = kit.read(kit.ORDER, "lancia prima fxsize.py --write")
    cal = kit.calendar(now, a.offline)
    state, _ = kit.refresh_account(r, cal, now, a.offline)
    bad, warn = check(o, state, r, cal, now)
    doc = {"created": common.iso_z(now), "id": o.get("id"), "verdict": "BLOCK" if bad else "PASS",
           "reasons": bad, "warnings": warn}
    common.write_json(kit.RISK, doc)
    if a.json:
        kit.show(doc)
    else:
        print("%s: %s" % (doc["verdict"], o["ticket"]))
        for x in bad:
            print("  no: " + x)
        for x in warn:
            print("  attenzione: " + x)
        if not bad:
            print("  Rispetta le regole. Non è un consiglio di fare l'operazione. Vale %d minuti." % r["order_valid_min"])
    return 0 if not bad else 2


if __name__ == "__main__":
    kit.run(main)
