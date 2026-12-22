#!/usr/bin/env python3
"""Forex time machine: what happened to this trade before, and 10,000 replays of the rest of the day.

    python3 fxtime.py run                            # the plan in trader/fx/plan.json
    python3 fxtime.py history --pairs EURUSD GBPUSD --targets 1 1.5 2

run: 10,000 simulated evenings drawn from the pair's own 5-minute bars at the same time of day over
the last 60 days (the simulation is trader-timemachine's), plus every past signal of the same strategy.
history: only the past signals, at several targets, to compare them. Spread and commission are paid;
the past news calendar is not available for free, so past trades are NOT filtered for news."""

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

import importlib.util  # noqa: E402
import statistics  # noqa: E402

MIN_SESSIONS = 20
WARMUP = 240            # 15-minute bars before a signal: more would not change the averages


def machine(n):
    """A private copy of trader-timemachine set to a forex day of n bars."""
    path = common.skill_script("trader-timemachine", "timemachine.py")
    spec = importlib.util.spec_from_file_location("_fx_timemachine", path)
    tm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tm)
    tm.SESSION_BARS = n
    return tm


def sessions(bs, first, last, before):
    """[(date, bars)] of the weekdays before `before`, one bar for every 5-minute slot from `first` to
    `last` (Rome minutes). A few missing bars are filled flat; a day with more than 5 % missing is out."""
    n, days = (last - first) // 5, {}
    for b in bs:
        r = fx.rome(b["t"])
        m = fx._mins(r)
        if r.weekday() < 5 and r.date() < before and first <= m < last and m % 5 == 0:
            days.setdefault(r.date(), {})[(m - first) // 5] = b
    out = []
    for d in sorted(days):
        got = days[d]
        if len(got) < 0.95 * n:
            continue
        row, prev = [], got[min(got)]["o"]
        for i in range(n):
            b = got.get(i) or {"o": prev, "h": prev, "l": prev, "c": prev}
            row.append(b)
            prev = b["c"]
        out.append((d.isoformat(), row))
    return out


def replay(pl, bs, now, r, replays, seed):
    first, last = fx._hm(r["trade_from"]), fx._hm(r["flat_at"])
    n = (last - first) // 5
    tm = machine(n)
    past = sessions(bs, first, last, fx.rome(now).date())
    if len(past) < MIN_SESSIONS:
        raise kit.FxError("solo %d giornate complete nei dati: ne servono %d" % (len(past), MIN_SESSIONS))
    k = max(0, (fx._mins(fx.rome(now)) - first) // 5 - 1)
    if k >= n - 1:
        raise kit.FxError("la giornata è quasi finita: non resta niente da simulare")
    mc = tm.simulate(tm.build_pool(past), pl["entry"], pl["stop"], pl["target"], k, n - 1, replays, seed,
                     side="buy" if pl["side"] == "long" else "sell")
    keep = ("replays", "seed", "bars_left", "p_target", "p_stop", "p_neither", "avg_R", "r_at_target")
    return dict({x: mc[x] for x in keep}, sessions=len(past), lean=tm.lean(mc))


def walk(pl, bs, r):
    """Stop, target or evening close over the bars that follow the entry -> (outcome, exit price, bar time).
    Same order as forexsim: when one bar touches both, the stop wins."""
    long_ = pl["side"] == "long"
    for b in bs:
        if b["l"] <= pl["stop"] if long_ else b["h"] >= pl["stop"]:
            return "stop", pl["stop"], b["t"]
        if b["h"] >= pl["target"] if long_ else b["l"] <= pl["target"]:
            return "target", pl["target"], b["t"]
        if fx.must_be_flat(b["t"] + datetime.timedelta(minutes=5), r):
            return "chiusura", b["c"], b["t"]
    return None


def past_signals(p, bs, strategy, now, r):
    """Every time the strategy fired in the data: (moment, side, price, stop_dist, index of the next bar)."""
    b15, out = fx.completed(fx.resample(bs), now), []
    day_start, j, i5 = 0, 0, 0
    for i, b in enumerate(b15):
        at = b["t"] + datetime.timedelta(minutes=15)
        while i5 < len(bs) and bs[i5]["t"] < at:
            i5 += 1
        if fx.rome(b["t"]).date() != fx.rome(b15[day_start]["t"]).date():
            day_start = i
        if not fx.can_enter(at, r):
            continue
        if strategy == "trend":
            if i < 60:
                continue
            s = fx.signal_trend(p, b15[max(0, i + 1 - WARMUP):i + 1])
        else:
            if not 480 <= fx._mins(fx.rome(at)) < 660:      # outside its hours it can't fire: skip the work
                continue
            while fx.rome(bs[j]["t"]).date() < fx.rome(at).date():
                j += 1
            s = fx.signal_london(p, bs[j:i5], b15[day_start:i + 1], at)
        if s["status"] == "segnale":
            out.append((at, s["side"], b["c"], s["stop_dist"], i5))
    return out


def history(p, bs, strategy, targets, now, r):
    """The past signals traded one at a time per pair, at each target."""
    sig, out = past_signals(p, bs, strategy, now, r), {}
    for t in targets:
        busy, rows = None, []
        for at, sd, price, dist, i in sig:
            if busy and at <= busy:
                continue
            try:
                pl = kit.plan(p, sd, price, r, stop_dist=dist, target_r=t)
            except kit.FxError:        # stop inside the spread: the planner would refuse it too
                continue
            res = walk(pl, bs[i:i + 288], r)
            if not res:
                continue               # still open at the end of the data
            busy = res[2]
            units = 100000
            risk = -fx.pnl_usd(p, sd, units, pl["entry"], pl["stop"])
            rows.append({"at": common.iso_z(at), "side": sd, "outcome": res[0],
                         "R": round(-kit.loss_at(p, sd, units, pl["entry"], res[1], r) / risk, 3)})
        out[t] = rows
    return out


def stats(rows):
    """Counts, average R and whether the average can be told from luck (two standard errors)."""
    n = len(rows)
    rs = [x["R"] for x in rows]
    clear = n >= 20 and abs(statistics.mean(rs)) > 2 * statistics.stdev(rs) / n ** 0.5
    count = {k: sum(1 for x in rows if x["outcome"] == k) for k in ("target", "stop", "chiusura")}
    return dict(count, trades=n, wins=sum(1 for x in rows if x["R"] > 0),
                avg_R=round(sum(x["R"] for x in rows) / n, 3) if n else None,
                total_R=round(sum(x["R"] for x in rows), 2), clear=clear)


def line(name, s):
    if not s["trades"]:
        return "  %-16s nessuna operazione" % name
    return "  %-16s %3d operazioni: %d target, %d stop, %d a fine giornata, media %+.2fR, totale %+.1fR%s" % (
        name, s["trades"], s["target"], s["stop"], s["chiusura"], s["avg_R"], s["total_R"],
        "  (poche: solo un indizio)" if s["trades"] < 20 else "" if s["clear"] else "  (può essere un caso)")


def verdict(mc):
    lv = mc["lean"]
    if lv is None:
        return "Nessuna simulazione tocca stop o target entro sera."
    gap, share, even = lv
    word = ("Quasi testa o croce" if abs(gap) < 0.05 else
            "%s verso il %s" % ("Pende" if abs(gap) < 0.15 else "Pende forte", "target" if gap > 0 else "lo stop"))
    return "%s: per andare in pari il target deve arrivare prima nel %.0f %% dei casi, qui è il %.0f %%." % (
        word.replace("il lo", "lo"), even * 100, share * 100)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Macchina del tempo forex")
    ap.add_argument("cmd", choices=["run", "history"], nargs="?", default="run")
    ap.add_argument("--pairs", nargs="+", help="solo history: di base le coppie dell'app")
    ap.add_argument("--targets", nargs="+", type=float, default=[1, 1.5, 2], help="solo history: target in R")
    ap.add_argument("--replays", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=19)
    kit.common_args(ap, "cartella con COPPIA-5m-60d.json salvati")
    a = ap.parse_args(argv)
    now, r = kit.parse_now(a.now), kit.rules()
    if a.cmd == "history":
        if min(a.targets) <= 0:
            raise kit.FxError("i target devono essere maggiori di 0")
        pairs = [kit.pair(p) for p in a.pairs] if a.pairs else r["pairs"]
        tot, errors = {}, []
        for p in pairs:
            try:
                bs = kit.known(kit.bars(p, a.offline, 60), now)
            except Exception as e:
                errors.append("%s: %s" % (p, e))
                continue
            for s in kit.STRATEGIES:
                for t, rows in history(p, bs, s, a.targets, now, r).items():
                    tot.setdefault(s, {}).setdefault(t, []).extend(dict(x, pair=p) for x in rows)
        doc = {s: {"%gR" % t: stats(rows) for t, rows in d.items()} for s, d in tot.items()}
        if a.json:
            kit.show({"pairs": pairs, "history": doc, "errors": errors})
        else:
            print("Storico degli ultimi 60 giorni circa, spread e commissioni comprese (%s)" % ", ".join(pairs))
            for s, d in doc.items():
                print("%s:" % kit.STRATEGIES[s])
                for t, st in d.items():
                    print(line("target " + t, st))
            print("Il filtro notizie NON è applicato al passato. Il passato non garantisce il futuro.")
            for e in errors:
                print("Saltata " + e)
        return 0 if doc else 1
    if not 1 <= a.replays <= 100000:
        raise kit.FxError("--replays tra 1 e 100000")
    pl = kit.read(kit.PLAN, "lancia prima fxexit.py plan --write")
    p = pl["pair"]
    bs = kit.known(kit.bars(p, a.offline, 60), now)
    mc = replay(pl, bs, now, r, a.replays, a.seed)
    hist = None
    if pl["setup"] in kit.STRATEGIES:
        hist = stats(history(p, bs, pl["setup"], [pl["target_r"]], now, r)[pl["target_r"]])
    doc = {"created": common.iso_z(now), "plan": pl, "mc": mc, "history": hist, "verdict": verdict(mc)}
    common.write_json(kit.DIR + "/timemachine.json", doc)
    if a.json:
        kit.show(doc)
        return 0
    print("Macchina del tempo: %s %s, %d simulazioni da %d giornate vere di %s" % (
        "COMPRA" if pl["side"] == "long" else "VENDI", p, mc["replays"], mc["sessions"], p))
    print("  Prima il target: %.1f %%   prima lo stop: %.1f %%   nessuno dei due entro sera: %.1f %%" % (
        mc["p_target"] * 100, mc["p_stop"] * 100, mc["p_neither"] * 100))
    print("  " + doc["verdict"])
    if hist:
        print("Le volte vere in cui è scattata la stessa strategia su %s:" % p)
        print(line("target %gR" % round(pl["target_r"], 2), hist))
    print("È una simulazione sui dati passati, senza filtro notizie: non è una previsione.")
    return 0


if __name__ == "__main__":
    kit.run(main)
