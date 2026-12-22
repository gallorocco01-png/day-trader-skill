#!/usr/bin/env python3
"""Forex position size: lots from the balance and the most you accept to lose.

    python3 fxsize.py --write                       # trader/fx/plan.json + the rules
    python3 fxsize.py --risk-usd 25 --write
    python3 fxsize.py --balance 5000 --risk-pct 1

Three limits: the risk per trade (spread and commission included), the margin, your own max lots.
The tightest wins. Writes trader/fx/order.json for trader-fx-risk. Nothing is placed."""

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

def size(pl, r, balance, risk_usd, used_margin=0.0):
    """The plan sized -> the order. Units go in steps of 1,000 (0.01 lots), always rounded down."""
    p, sd = pl["pair"], pl["side"]
    if risk_usd <= 0 or balance <= 0:
        raise kit.FxError("saldo e rischio devono essere maggiori di zero")
    loss = lambda u: kit.loss_at(p, sd, u, pl["entry"], pl["stop"], r)  # noqa: E731
    by = {"rischio": fx.units_for(p, risk_usd, abs(pl["entry"] - pl["stop"]), pl["entry"])}
    while by["rischio"] > 0 and loss(by["rischio"]) > risk_usd:      # commission and rounding
        by["rischio"] -= 1000
    free = balance * r["margin_max_pct"] / 100 - used_margin
    by["margine"] = max(0, int(free / kit.margin(p, 1000, pl["entry"], r))) * 1000
    if r.get("max_lots"):
        by["lotti massimi"] = int(r["max_lots"] * 100 + 1e-9) * 1000
    bound = min(by, key=by.get)
    units = by[bound]
    if units < 1000:
        raise kit.FxError("anche 0.01 lotti superano il limite di %s: stop più vicino o niente operazione" % bound)
    o = dict(pl, units=units, lots=round(units / 100000, 2), risk_usd=round(loss(units), 2),
             gain_usd=round(-kit.loss_at(p, sd, units, pl["entry"], pl["target"], r), 2),
             pip_usd=round(abs(fx.pnl_usd(p, sd, units, pl["entry"], pl["entry"] + fx.pip(p))), 2),
             margin_usd=round(kit.margin(p, units, pl["entry"], r), 2), balance=round(balance, 2), bound_by=bound)
    o["ticket"] = fx.mt5_ticket(p, sd, o["lots"], kit.price_str(p, pl["stop"]), kit.price_str(p, pl["target"]))
    o["id"] = kit.order_id(o)
    return o


def main(argv=None):
    ap = argparse.ArgumentParser(description="Lotti forex")
    ap.add_argument("--risk-usd", type=float)
    ap.add_argument("--risk-pct", type=float)
    ap.add_argument("--balance", type=float, help="di base il saldo del conto di prova delle skill")
    ap.add_argument("--write", action="store_true")
    kit.common_args(ap)
    a = ap.parse_args(argv)
    now, r = kit.parse_now(a.now), kit.rules()
    pl = kit.read(kit.PLAN, "lancia prima fxexit.py plan --write")
    st = kit.account(r, now)
    balance = a.balance if a.balance is not None else st["balance"]
    risk = a.risk_usd if a.risk_usd is not None else balance * (
        a.risk_pct if a.risk_pct is not None else r["risk_per_trade_pct"]) / 100
    used = sum(kit.margin(x["pair"], x["units"], x["entry"], r) for x in st["positions"])
    o = size(pl, r, balance, risk, used)
    if a.write:
        common.write_json(kit.ORDER, o)
    if a.json:
        kit.show(o)
        return 0
    print("%s" % o["ticket"])
    print("  Lotti %.2f (%d unità), decisi dal limite di %s" % (o["lots"], o["units"], o["bound_by"]))
    print("  Se tocca lo stop: -%.2f $ (%.2f %% di %.2f $)   al target: %+.2f $   un pip vale %.2f $" % (
        o["risk_usd"], o["risk_usd"] / balance * 100, balance, o["gain_usd"], o["pip_usd"]))
    print("  Margine impegnato: %.2f $" % o["margin_usd"])
    if a.write:
        print("Salvato in %s. Prossimo passo: trader-fx-risk" % kit.ORDER)
    return 0


if __name__ == "__main__":
    kit.run(main)
