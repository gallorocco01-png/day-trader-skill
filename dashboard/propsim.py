#!/usr/bin/env python3
"""Simulated prop-firm challenge (propsim).

A paper account with a prop firm's rules: profit target, max loss, a daily
loss pause, a minimum number of positions, a consistency rule and no
overnight holds. The trades come from the skills: trader-budget writes the
order, trader-risk passes it, and you confirm it with a tap on Conferma.
Nothing is ever sent to a broker. Quotes are the same free, delayed Yahoo
quotes trader-alerts uses, so fills are approximate.

    python3 dashboard/propsim.py init --preset ttp_day_disciplined
    python3 dashboard/propsim.py status
    python3 dashboard/propsim.py confirm --index 1
    python3 dashboard/propsim.py tick                # stop, target, flat-by, rules
    python3 dashboard/propsim.py close --id 3        # close one position at the last quote
    python3 dashboard/propsim.py reset               # archive and start over

Files (in the working folder, next to the skills' own):
    trader/propfirm.json          the rules (edit freely)
    trader/state/propsim.json     the account, positions, trades, days
"""

import argparse
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

RULES_PATH = "trader/propfirm.json"
STATE_PATH = "trader/state/propsim.json"

MAX_OPEN = 2     # positions open at the same time, as in the Forex simulation
MAX_TRADES = 3   # new positions a day

PRESETS = {
    "ttp_day_disciplined": {
        "name": "Trade The Pool · Day Disciplined (simulata)",
        "account_size": 5000, "profit_target_pct": 6, "max_loss_pct": 3, "daily_pause_pct": 1,
        "daily_limit_fails": False, "min_positions": 20, "max_days": 60, "consistency_pct": 30,
        "min_hold_seconds": 30, "min_profit_per_share": 0.10, "no_overnight": True,
    },
    "ttp_day_flex": {
        "name": "Trade The Pool · Day Flex (simulata)",
        "account_size": 5000, "profit_target_pct": 6, "max_loss_pct": 4, "daily_pause_pct": 2,
        "daily_limit_fails": False, "min_positions": 10, "max_days": None, "consistency_pct": 50,
        "min_hold_seconds": 30, "min_profit_per_share": 0.10, "no_overnight": True,
    },
    "classica": {
        "name": "Sfida classica 1 step (simulata)",
        "account_size": 25000, "profit_target_pct": 10, "max_loss_pct": 10, "daily_pause_pct": 5,
        "daily_limit_fails": True, "min_positions": 0, "max_days": None, "consistency_pct": None,
        "min_hold_seconds": 0, "min_profit_per_share": 0.0, "no_overnight": True, "min_trading_days": 4,
    },
}
DEFAULTS = {"slippage_pct": 0.02, "max_quote_age_min": 20, "min_trading_days": 0}


class SimError(Exception):
    pass


# ---------------------------------------------------------------- files

def rules_for(preset):
    if preset not in PRESETS:
        raise SimError("preset sconosciuto %r (scegli tra: %s)" % (preset, ", ".join(PRESETS)))
    r = dict(DEFAULTS)
    r.update(PRESETS[preset])
    r["preset"] = preset
    r["note"] = ("Regole copiate dalle pagine pubbliche della prop firm a dicembre 2026: "
                 "controllale sul loro sito prima di comprare la sfida vera.")
    return r


def load_rules(path=RULES_PATH):
    r = common.read_json(path)
    if not r:
        raise SimError("nessuna regola in %s: esegui prima propsim.py init" % path)
    out = dict(DEFAULTS)
    out.update(r)
    return out


def new_state(rules, now):
    size = float(rules["account_size"])
    return {"created_at": common.iso_z(now), "start_balance": size, "balance": size, "peak_equity": size,
            "status": "attiva", "status_reason": "", "next_id": 1, "positions": [], "closed": [],
            "days": {}, "curve": [], "confirmed": [], "events": []}


def load_state(path=STATE_PATH):
    st = common.read_json(path)
    if not st:
        raise SimError("nessun conto simulato in %s: esegui prima propsim.py init" % path)
    return st


def _event(state, now, text):
    state["events"].append({"at": common.iso_z(now), "text": text})
    del state["events"][:-200]


# ---------------------------------------------------------------- arithmetic

def _r2(x):
    return round(float(x) + 0.0, 2)


def open_pnl(state, prices=None):
    total = 0.0
    for p in state["positions"]:
        px = (prices or {}).get(p["symbol"], p.get("last_price", p["entry"]))
        total += (px - p["entry"]) * p["qty"]
    return total


def equity(state, prices=None):
    return state["balance"] + open_pnl(state, prices)


def loss_floor(state, rules):
    """Equity below which the challenge fails (static, from the starting balance)."""
    return state["start_balance"] * (1 - float(rules["max_loss_pct"]) / 100.0)


def day_row(state, day):
    row = state["days"].get(day)
    if row is None:
        row = {"start_balance": _r2(state["balance"]), "pnl": 0.0, "trades": 0, "paused": False}
        state["days"][day] = row
    return row


def counted(trade, rules):
    """A trade counts toward the minimum positions if held long enough and not a scratch."""
    if trade.get("held_seconds", 0) < float(rules.get("min_hold_seconds") or 0):
        return False
    per_share = (trade["exit"] - trade["entry"])
    return abs(per_share) >= float(rules.get("min_profit_per_share") or 0) or per_share < 0


def summary(state, rules, prices=None):
    eq = equity(state, prices)
    start = state["start_balance"]
    target_eq = start * (1 + float(rules["profit_target_pct"]) / 100.0)
    floor = loss_floor(state, rules)
    days = state["days"]
    today = max(days) if days else None
    t = days.get(today) if today else None
    daily_limit = start * float(rules["daily_pause_pct"]) / 100.0
    day_loss = max(0.0, (t["start_balance"] - eq)) if t else 0.0
    profits = [d["pnl"] for d in days.values() if d["pnl"] > 0]
    total_profit = eq - start
    best_day = max(profits) if profits else 0.0
    consistency = (best_day / total_profit * 100.0) if total_profit > 0 else None
    n_counted = sum(1 for c in state["closed"] if counted(c, rules))
    trading_days = sum(1 for d in days.values() if d["trades"] > 0)
    wins = [c for c in state["closed"] if c["pnl"] > 0]
    return {
        "name": rules.get("name"), "preset": rules.get("preset"), "status": state["status"],
        "status_reason": state.get("status_reason", ""),
        "start_balance": _r2(start), "balance": _r2(state["balance"]), "equity": _r2(eq),
        "open_pnl": _r2(eq - state["balance"]), "profit": _r2(total_profit),
        "profit_pct": _r2(total_profit / start * 100.0),
        "target_equity": _r2(target_eq), "target_pct": rules["profit_target_pct"],
        "progress_pct": _r2(max(0.0, total_profit) / (target_eq - start) * 100.0),
        "loss_floor": _r2(floor), "max_loss_pct": rules["max_loss_pct"],
        "room_to_floor": _r2(eq - floor),
        "day": today, "day_loss": _r2(day_loss), "daily_limit": _r2(daily_limit),
        "daily_limit_fails": bool(rules.get("daily_limit_fails")),
        "day_paused": bool(t and t.get("paused")),
        "positions_counted": n_counted, "min_positions": rules.get("min_positions") or 0,
        "trading_days": trading_days, "min_trading_days": rules.get("min_trading_days") or 0,
        "max_days": rules.get("max_days"),
        "consistency_pct": None if consistency is None else _r2(consistency),
        "consistency_max": rules.get("consistency_pct"),
        "trades": len(state["closed"]), "win_rate": _r2(len(wins) / len(state["closed"]) * 100.0)
        if state["closed"] else None,
        "open_positions": len(state["positions"]),
    }


# ---------------------------------------------------------------- actions

def _close(state, pos, price, now, reason, slip_pct):
    px = price * (1 - slip_pct / 100.0) if reason in ("stop", "fine giornata", "limite", "manuale") else price
    px = _r2(px)
    pnl = _r2((px - pos["entry"]) * pos["qty"])
    opened = datetime.datetime.strptime(pos["opened_at"], "%Y-%m-%dT%H:%M:%SZ")
    trade = dict(pos, exit=px, pnl=pnl, reason=reason, closed_at=common.iso_z(now),
                 held_seconds=int((now - opened).total_seconds()))
    trade.pop("last_price", None)
    state["positions"].remove(pos)
    state["closed"].append(trade)
    state["balance"] = _r2(state["balance"] + pnl)
    day = common.ny(now).date().isoformat()
    row = day_row(state, day)
    row["pnl"] = _r2(row["pnl"] + pnl)
    _event(state, now, "Chiusa %s %d azioni a %.2f (%s): %+.2f $" % (pos["symbol"], pos["qty"], px, reason, pnl))
    return trade


def slot_reason(state, rules, day):
    """Why no new position can open now ("" when one can). Both limits can be set in trader/propfirm.json."""
    row = state.get("days", {}).get(day) or {}
    if state["status"] != "attiva":
        return "la sfida è %s" % state["status"]
    if row.get("paused"):
        return "hai raggiunto il limite di perdita di oggi"
    if len(state["positions"]) >= int(rules.get("max_open") or MAX_OPEN):
        names = [p["symbol"] for p in state["positions"]]
        return "hai già %s apert%s" % (" e ".join(names), "a" if len(names) == 1 else "e")
    cap = int(rules.get("max_trades_per_day") or MAX_TRADES)
    if row.get("trades", 0) >= cap:
        return "hai già fatto %d operazioni oggi" % cap
    return ""


def open_cost(state):
    return sum(p["entry"] * p["qty"] for p in state["positions"])


def open_risk(state):
    """What the open positions lose if every stop is hit."""
    return sum(max(0.0, p["entry"] - p["stop"]) * p["qty"] for p in state["positions"])


def pending_orders(orders_doc, risk_doc, state, today):
    """The proposals in trader/orders.json, each with its risk verdict and whether it can be confirmed."""
    fp = common.load("trader-risk", "check.py").fingerprint
    results = {r.get("index"): r for r in (risk_doc or {}).get("results", [])}
    out = []
    for i, o in enumerate((orders_doc or {}).get("orders", []), start=1):
        f = fp(o)
        r = results.get(i)
        why = ""
        if not r or r.get("fingerprint") != f:
            why = "trader-risk non ha ancora controllato questo ordine"
        elif r.get("verdict") != "PASS":
            why = "trader-risk lo ha bloccato: " + "; ".join(r.get("reasons") or [])
        elif (risk_doc or {}).get("date") != today:
            why = "il controllo di trader-risk non è di oggi"
        elif f in state.get("confirmed", []):
            why = "già confermato"
        elif str(o.get("symbol", "")).upper() in {p["symbol"] for p in state.get("positions", [])}:
            why = "hai già una posizione aperta su questo titolo"
        elif str(o.get("side")) != "buy":
            why = "la simulazione accetta solo acquisti (come le skill)"
        out.append({"index": i, "fingerprint": f, "order": o, "verdict": (r or {}).get("verdict"),
                    "can_confirm": not why, "why_not": why})
    return out


def confirm(state, rules, orders_doc, risk_doc, index, quote, now, fingerprint=None):
    """Open the position for order `index` at the quote. `quote` is {"price": x, "time": iso or None}.

    `fingerprint` is the order that was on screen: if another one took its place meanwhile, nothing opens."""
    if state["status"] != "attiva":
        raise SimError("la sfida è %s: niente nuove posizioni" % state["status"])
    mkt = common.market_status(now)
    if not mkt["open"]:
        raise SimError("il mercato è chiuso (%s)" % mkt["reason"])
    today = mkt["date"]
    row = day_row(state, today)
    if row.get("paused"):
        raise SimError("oggi hai raggiunto il limite di perdita giornaliero: riprendi domani")
    full = slot_reason(state, rules, today)
    if full:
        raise SimError("niente nuove posizioni: %s" % full)
    cands = pending_orders(orders_doc, risk_doc, state, today)
    pick = next((c for c in cands if c["index"] == index), None)
    if not pick:
        raise SimError("non c'è un ordine %d in trader/orders.json" % index)
    if fingerprint is not None and fingerprint != pick["fingerprint"]:
        raise SimError("l'ordine è cambiato: ricontrollalo e premi di nuovo Conferma")
    if not pick["can_confirm"]:
        raise SimError("ordine %d non confermabile: %s" % (index, pick["why_not"]))
    if not quote or not quote.get("price"):
        raise SimError("nessuna quotazione per %s in questo momento" % pick["order"]["symbol"])
    o = pick["order"]
    plan = o.get("plan") or {}
    price = float(quote["price"]) * (1 + float(rules["slippage_pct"]) / 100.0)
    stop = float(o.get("stop_loss_stop_price") or plan.get("stop"))
    target = float(o.get("take_profit_limit_price") or plan.get("target"))
    if price <= stop:
        raise SimError("il prezzo (%.2f) è già sotto lo stop (%.2f): il setup è saltato" % (price, stop))
    if price >= target:
        raise SimError("il prezzo (%.2f) ha già superato il target (%.2f)" % (price, target))
    qty = int(float(o["qty"]))
    free = equity(state) - open_cost(state)
    if qty * price > free:
        raise SimError("controvalore %.2f $ oltre il denaro libero (%.2f $)" % (qty * price, free))
    pos = {"id": state["next_id"], "symbol": o["symbol"].upper(), "qty": qty, "entry": _r2(price),
           "stop": stop, "target": target, "flat_by": plan.get("flat_by") or "15:55",
           "setup": plan.get("setup"), "opened_at": common.iso_z(now), "fingerprint": pick["fingerprint"],
           "last_price": float(quote["price"]), "plan_entry": plan.get("entry")}
    state["next_id"] += 1
    state["positions"].append(pos)
    state["confirmed"].append(pick["fingerprint"])
    row["trades"] += 1
    _event(state, now, "Aperta %s %d azioni a %.2f (stop %.2f, target %.2f)" % (
        pos["symbol"], qty, pos["entry"], stop, target))
    return pos


def tick(state, rules, prices, now):
    """Apply stops, targets, the flat-by time and the account rules. `prices` is {SYM: last}."""
    slip = float(rules["slippage_pct"])
    local = common.ny(now)
    today = local.date().isoformat()
    mkt = common.market_status(now)
    hits = []
    for pos in list(state["positions"]):
        px = prices.get(pos["symbol"])
        if px is not None:
            pos["last_price"] = float(px)
        last = pos["last_price"]
        opened_day = common.ny(datetime.datetime.strptime(pos["opened_at"], "%Y-%m-%dT%H:%M:%SZ")).date()
        flat = local.strftime("%H:%M") >= pos["flat_by"] or local.date() > opened_day or not mkt["open"]
        if px is not None and last <= pos["stop"]:
            hits.append(_close(state, pos, last, now, "stop", slip))
        elif px is not None and last >= pos["target"]:
            hits.append(_close(state, pos, pos["target"], now, "target", slip))
        elif flat and rules.get("no_overnight", True):
            hits.append(_close(state, pos, last, now, "fine giornata", slip))
    if mkt["open"] or state["positions"]:
        row = day_row(state, today)
    else:
        row = state["days"].get(today)
    eq = equity(state)
    state["peak_equity"] = max(state.get("peak_equity", eq), eq)
    s = summary(state, rules)
    if state["status"] == "attiva":
        if eq <= loss_floor(state, rules):
            for pos in list(state["positions"]):
                hits.append(_close(state, pos, pos["last_price"], now, "limite", slip))
            state["status"], state["status_reason"] = "fallita", "perdita massima raggiunta (%.2f $)" % eq
            _event(state, now, "SFIDA FALLITA: " + state["status_reason"])
        elif row and not row.get("paused") and s["day_loss"] >= s["daily_limit"] > 0:
            for pos in list(state["positions"]):
                hits.append(_close(state, pos, pos["last_price"], now, "limite", slip))
            row["paused"] = True
            if rules.get("daily_limit_fails"):
                state["status"], state["status_reason"] = "fallita", "limite di perdita giornaliero superato"
                _event(state, now, "SFIDA FALLITA: " + state["status_reason"])
            else:
                _event(state, now, "Limite giornaliero raggiunto: trading in pausa fino a domani")
        elif rules.get("max_days") and state["days"]:
            first = min(state["days"])
            age = (local.date() - datetime.date.fromisoformat(first)).days
            if age > int(rules["max_days"]) and not passed(state, rules):
                state["status"], state["status_reason"] = "fallita", "tempo massimo scaduto"
                _event(state, now, "SFIDA FALLITA: tempo massimo scaduto")
        if state["status"] == "attiva" and passed(state, rules):
            state["status"], state["status_reason"] = "superata", "target raggiunto con tutte le regole rispettate"
            _event(state, now, "SFIDA SUPERATA")
    eq = equity(state)
    curve = state["curve"]
    stamp = common.iso_z(now)
    if not curve or curve[-1][1] != _r2(eq) or stamp[:13] != curve[-1][0][:13]:
        curve.append([stamp, _r2(eq)])
        del curve[:-3000]
    return hits


def passed(state, rules):
    if state["positions"]:
        return False
    s = summary(state, rules)
    if s["equity"] < s["target_equity"]:
        return False
    if s["positions_counted"] < s["min_positions"]:
        return False
    if s["trading_days"] < s["min_trading_days"]:
        return False
    if s["consistency_max"] and s["consistency_pct"] is not None and s["consistency_pct"] > s["consistency_max"]:
        return False
    return True


def close_manual(state, rules, pos_id, price, now):
    pos = next((p for p in state["positions"] if p["id"] == pos_id), None)
    if not pos:
        raise SimError("nessuna posizione aperta con id %s" % pos_id)
    return _close(state, pos, price if price is not None else pos["last_price"], now, "manuale",
                  float(rules["slippage_pct"]))


# ---------------------------------------------------------------- quotes

def quotes(symbols, offline=None):
    if not symbols:
        return {}, []
    q, errors = common.alerts().get_quotes(sorted(set(symbols)), offline=offline)
    return {s: v["price"] for s, v in q.items()}, errors


# ---------------------------------------------------------------- CLI

def main(argv=None):
    ap = argparse.ArgumentParser(description="Simulated prop-firm challenge. Never sends an order.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("init")
    p.add_argument("--preset", default="ttp_day_disciplined", choices=sorted(PRESETS))
    p.add_argument("--force", action="store_true", help="overwrite trader/propfirm.json")
    for name in ("status", "tick", "confirm", "close", "reset"):
        p = sub.add_parser(name)
        p.add_argument("--now")
        p.add_argument("--offline", metavar="DIR", help="saved quotes, as trader-alerts --offline")
        p.add_argument("--json", action="store_true")
        if name == "confirm":
            p.add_argument("--index", type=int, required=True)
        if name == "close":
            p.add_argument("--id", type=int, required=True)
    a = ap.parse_args(argv)
    try:
        if a.cmd == "init":
            now = common.utcnow()
            if os.path.exists(RULES_PATH) and not a.force:
                print("%s esiste già (usa --force per sovrascriverlo)" % RULES_PATH)
            else:
                common.write_json(RULES_PATH, rules_for(a.preset))
                print("Scritto %s (%s)." % (RULES_PATH, a.preset))
            if not os.path.exists(STATE_PATH):
                common.write_json(STATE_PATH, new_state(load_rules(), now))
                print("Creato il conto simulato in %s." % STATE_PATH)
            return 0
        now = common.parse_now(a.now)
        rules = load_rules()
        if a.cmd == "reset":
            if os.path.exists(STATE_PATH):
                os.replace(STATE_PATH, STATE_PATH.replace(".json", "-%s.json" % now.strftime("%Y%m%d-%H%M%S")))
            common.write_json(STATE_PATH, new_state(rules, now))
            print("Nuova sfida simulata da %.2f $." % float(rules["account_size"]))
            return 0
        state = load_state()
        out = None
        if a.cmd == "tick":
            px, errors = quotes([p["symbol"] for p in state["positions"]], a.offline)
            out = {"closed": tick(state, rules, px, now), "errors": errors}
        elif a.cmd == "confirm":
            orders_doc = common.read_json("trader/orders.json", {})
            risk_doc = common.read_json("trader/state/risk.json", {})
            cand = next((c for c in pending_orders(orders_doc, risk_doc, state, "")
                         if c["index"] == a.index), None)
            sym = cand["order"]["symbol"] if cand else None
            px, errors = quotes([sym] if sym else [], a.offline)
            out = {"opened": confirm(state, rules, orders_doc, risk_doc, a.index,
                                     {"price": px.get(sym)} if sym in px else None, now), "errors": errors}
        elif a.cmd == "close":
            pos = next((p for p in state["positions"] if p["id"] == a.id), None)
            px, errors = quotes([pos["symbol"]] if pos else [], a.offline)
            out = {"closed": close_manual(state, rules, a.id, px.get(pos["symbol"]) if pos else None, now)}
        if a.cmd != "status":
            common.write_json(STATE_PATH, state)
        s = summary(state, rules)
        if a.json:
            print(json.dumps({"summary": s, "result": out}, indent=2))
        else:
            print("%s: %s. Equity %.2f $ (%+.2f%%), target %.2f $, soglia %.2f $." % (
                s["name"], s["status"].upper(), s["equity"], s["profit_pct"], s["target_equity"], s["loss_floor"]))
            for e in state["events"][-5:]:
                print("  %s  %s" % (e["at"], e["text"]))
        return 0
    except SimError as e:
        print("propsim: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
