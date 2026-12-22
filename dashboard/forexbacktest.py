#!/usr/bin/env python3
"""Replay the candidate Maven rule (forexsim.signal_pullback) on the past, through forexsim.tick itself:
same entries, stops, news filter, daily cap and dollar check as live, spread and commission paid.

    python3 dashboard/forexbacktest.py --bars DIR --calendar FILE [--set target_r=1.5] [--extra-spread 0.5]

DIR holds COPPIA.json (Yahoo chart JSON, 60 days of 5-minute bars); FILE is a ForexFactory-style calendar.
Results are in R (1R = what the stop loses). It decides nothing: `ok` only says that the average is positive
by more than two standard errors on at least 60 trades and in both halves of the period."""

import argparse
import bisect
import datetime
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import forexsim as fx  # noqa: E402

STEP = datetime.timedelta(minutes=5)
WINDOW = 1440            # 5 days of 5-minute bars: what the live tick sees
MIN_TRADES = 60


def replay(bars, cal, rules):
    """Closed trades of the rule over all the bars. The account can't fail or pause for the day here: we are
    measuring the rule, not one lucky or unlucky order of its trades."""
    rules = dict(rules, account_size=1e6, own_daily_stop_pct=100, daily_loss_pct=100, max_loss_pct=100,
                 trailing_max_loss=False, max_open_risk_pct=None, min_buffer_risk=None)
    times = {p: [b["t"] for b in bs] for p, bs in bars.items()}
    now = min(t[0] for t in times.values()) + datetime.timedelta(days=4)
    end = max(t[-1] for t in times.values()) + STEP
    state = fx.new_state(rules, now)
    lo, hi = fx._hm(rules["trade_from"]), fx._hm(rules["flat_at"])
    trades = []
    while now <= end:
        if state["positions"] or (fx.can_enter(now, rules) and lo <= fx._mins(fx.rome(now)) <= hi):
            seen = {}
            for p, bs in bars.items():
                i = bisect.bisect_right(times[p], now - STEP)
                # a pair whose prices stopped is left out, as live prices would be stale
                if i and now - times[p][i - 1] <= 3 * STEP:
                    seen[p] = bs[max(0, i - WINDOW):i]
            trades += fx.tick(state, rules, seen, cal, now)["closed"]
        now += STEP
    return trades


def r_of(t):
    return t["pnl"] / t["risk_usd"]


def stats(trades):
    rs = [r_of(t) for t in trades]
    if len(rs) < 2:
        return {"trades": len(rs)}
    mean, se = statistics.mean(rs), statistics.stdev(rs) / len(rs) ** 0.5
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {"trades": len(rs), "win_rate": round(100 * sum(r > 0 for r in rs) / len(rs)), "avg_R": round(mean, 3),
            "low_R": round(mean - 2 * se, 3), "high_R": round(mean + 2 * se, 3), "total_R": round(eq, 1),
            "max_drawdown_R": round(dd, 1)}


def report(trades):
    trades = sorted(trades, key=lambda t: t["opened_at"])
    half = len(trades) // 2
    groups = {}
    for t in trades:
        reason = "notizia" if t["reason"].startswith("notizia") else t["reason"].split(" (")[0]
        for k, v in (("pair", t["pair"]), ("side", t["side"]), ("reason", reason)):
            groups.setdefault(k, {}).setdefault(v, []).append(t)
    tot, a, b = stats(trades), stats(trades[:half]), stats(trades[half:])
    ok = tot["trades"] >= MIN_TRADES and tot["low_R"] > 0 and a["avg_R"] > 0 and b["avg_R"] > 0
    return {"total": tot, "first_half": a, "second_half": b, "ok": ok,
            "from": trades[0]["opened_at"] if trades else None, "to": trades[-1]["opened_at"] if trades else None,
            "by": {k: {v: stats(ts) for v, ts in sorted(d.items())} for k, d in groups.items()}}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Backtest della regola candidata per Maven")
    ap.add_argument("--bars", required=True)
    ap.add_argument("--calendar", required=True)
    ap.add_argument("--pairs", nargs="+")
    ap.add_argument("--set", nargs="*", default=[], metavar="REGOLA=VALORE")
    ap.add_argument("--extra-spread", type=float, default=0.0, help="pip in più di spread su ogni coppia")
    a = ap.parse_args(argv)
    rules = dict(fx.DEFAULT_RULES, **fx.PULLBACK_RULES)
    for kv in a.set:
        k, v = kv.split("=", 1)
        rules[k] = json.loads(v)
    rules["pairs"] = a.pairs or rules["pairs"]
    rules["spread_pips"] = {k: v + a.extra_spread for k, v in rules["spread_pips"].items()}
    with open(a.calendar, encoding="utf-8") as fh:
        cal = {"events": fx.parse_calendar(fh.read())}
    bars = {p: fx.fetch_bars(p, a.bars) for p in rules["pairs"]}
    doc = report(replay(bars, cal, rules))
    print(json.dumps(doc, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
