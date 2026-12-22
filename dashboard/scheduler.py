#!/usr/bin/env python3
"""Runs the skills' scripts on a New York clock, so nothing is missed with the PC off.

    python3 dashboard/scheduler.py            # loop forever (systemd runs this)
    python3 dashboard/scheduler.py --list     # the timetable
    python3 dashboard/scheduler.py --run news # one job now, then exit

Every job runs a skill's own script in the working folder (the one that holds
trader/). Nothing here can place an order: the scanner, the news, the entry
check, the alerts and the simulated challenge only read prices and write files.

Writes:
    trader/state/scheduler.json   last run of each job (time, exit code, output tail)
    trader/state/news-feed.json   the news items, newest first
    trader/state/alert-feed.json  every alert that rang
    trader/state/entry-scan.json  the latest check of the watchlist's entries

When the watchlist check sees an entry standing and the simulation has a free
slot (two positions at most), it prepares the whole order (trader-entry, -exit,
-budget, -risk, -timemachine) and sends a push notification to the installed
web app. Nothing is ever placed.
Turn jobs off with trader/schedule.json: {"disabled": ["news"]}.
"""

import argparse
import datetime
import json
import os
import queue
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import push  # noqa: E402

PY = sys.executable or "python3"
STATE = "trader/state/scheduler.json"
NEWS_FEED = "trader/state/news-feed.json"
ALERT_FEED = "trader/state/alert-feed.json"
ENTRY_SCAN = "trader/state/entry-scan.json"


def S(skill, script):
    return [PY, common.skill_script(skill, script)]


DASH = os.path.dirname(os.path.abspath(__file__))

# lane "slow": network-heavy scans, one at a time. lane "fast": quick checks that must not wait.
JOBS = [
    {"name": "universe", "label": "Elenco titoli (Nasdaq Trader)", "lane": "slow",
     "cmd": S("trader-scanner", "scan.py") + ["universe"], "at": ["07:00"], "weekdays": [0]},
    {"name": "scan_daily", "label": "Scanner pre-market", "lane": "slow",
     "cmd": S("trader-scanner", "scan.py") + ["daily", "--quiet"], "at": ["08:45"]},
    {"name": "scan_orb", "label": "Scanner rotture opening range", "lane": "slow",
     "cmd": S("trader-scanner", "scan.py") + ["orb", "--quiet"], "at": ["09:50", "10:15"]},
    {"name": "entry_watchlist", "label": "Controllo entrate della watchlist", "lane": "slow",
     "cmd": S("trader-entry", "entry.py") + ["watchlist", "--json"], "every": 5, "from": "09:50", "to": "11:30",
     "needs": "trader/watchlist.json", "handler": "entries"},
    {"name": "news", "label": "Notizie e 8-K", "lane": "slow",
     "cmd": S("trader-news", "news.py") + ["--json", "--hours", "24"], "every": 15, "from": "07:00", "to": "16:30",
     "handler": "news"},
    {"name": "alerts", "label": "Alert di prezzo", "lane": "fast",
     "cmd": S("trader-alerts", "alerts.py") + ["check", "--json"], "every": 2, "from": "09:30", "to": "16:05",
     "needs": "trader/alerts.json", "handler": "alerts"},
    {"name": "propsim", "label": "Sfida simulata (stop, target, regole)", "lane": "fast",
     "cmd": [PY, os.path.join(DASH, "propsim.py"), "tick", "--json"], "every": 1, "from": "09:30", "to": "16:05",
     "needs": "trader/state/propsim.json", "handler": "propsim"},
    # forex trades 24 hours from Sunday to Friday: forexsim.py itself skips the weekend
    {"name": "forex", "label": "Forex automatico simulato (notizie, entrate, stop)", "lane": "forex",
     "cmd": [PY, os.path.join(DASH, "forexsim.py"), "tick", "--json"], "every": 1, "from": "00:00", "to": "23:55",
     "trading_days": False, "handler": "forex"},
]


# ---------------------------------------------------------------- timing

def _hm(s):
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def due_slots(job, local):
    """The HH:MM slots of `job` on the New York day of `local`, up to `local`."""
    now_m = local.hour * 60 + local.minute
    if job.get("at"):
        slots = [_hm(t) for t in job["at"]]
    else:
        slots = list(range(_hm(job["from"]), _hm(job["to"]) + 1, int(job["every"])))
    return ["%02d:%02d" % divmod(m, 60) for m in slots if m <= now_m]


def is_due(job, now_utc, last_slot):
    """(due, slot). A job is due when its latest slot today has not run yet and is under 10 minutes old."""
    local = common.ny(now_utc)
    if job.get("weekdays") is not None and local.weekday() not in job["weekdays"]:
        return False, None
    if job.get("trading_days", True) and not common.alerts().trading_day(local.date())[0]:
        return False, None
    slots = due_slots(job, local)
    if not slots:
        return False, None
    slot = "%s %s" % (local.date().isoformat(), slots[-1])
    age = local.hour * 60 + local.minute - _hm(slots[-1])
    if slot == last_slot or age > 10:
        return False, None
    return True, slot


def next_run(job, now_utc, days=10):
    """naive UTC of the job's next slot after now_utc (None if none in `days` days)."""
    al = common.alerts()
    local = common.ny(now_utc)
    if job.get("at"):
        slots = [_hm(t) for t in job["at"]]
    else:
        slots = list(range(_hm(job["from"]), _hm(job["to"]) + 1, int(job["every"])))
    for k in range(days):
        d = local.date() + datetime.timedelta(days=k)
        if job.get("weekdays") is not None and d.weekday() not in job["weekdays"]:
            continue
        if job.get("trading_days", True) and not al.trading_day(d)[0]:
            continue
        for m in slots:
            utc = al.eastern_to_utc(datetime.datetime.combine(d, datetime.time(m // 60, m % 60)))
            if utc > now_utc:
                return utc
    return None


# ---------------------------------------------------------------- feeds

def notify(title, body, url="/", tag=None, urgent=False, app="azioni", ttl=3600):
    """A push notification to every device where that app (stocks or Forex) is installed."""
    try:
        res = push.send(title, body, url=url, tag=tag, urgent=urgent, app=app, ttl=ttl)
        if res["errors"]:
            print("push: %s" % "; ".join(res["errors"]), file=sys.stderr)
    except Exception as e:  # a notification must never stop the scheduler
        print("push: %s" % e, file=sys.stderr)


def _run(cmd, timeout=300):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (subprocess.TimeoutExpired, OSError) as e:
        return -1, str(e)


def _fx_reminders(acct="a"):
    """An order still waiting at half of its validity gets a second notification (once)."""
    import forexsim  # noqa: E402
    st = common.read_json(forexsim.state_path(acct)) or {}
    now = common.iso_z(datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None))
    label, key = forexsim.ACCOUNTS[acct]["label"], ("%s" if acct == "a" else acct + ":%s")
    for o in st.get("pending", []):
        t0 = datetime.datetime.strptime(o["created"], "%Y-%m-%dT%H:%M:%SZ")
        t1 = datetime.datetime.strptime(o["expires"], "%Y-%m-%dT%H:%M:%SZ")
        if now < common.iso_z(t0 + (t1 - t0) / 2) or now >= o["expires"]:
            continue
        with _lock:
            cur = common.read_json(STATE, {"jobs": {}}) or {"jobs": {}}
            seen = cur.setdefault("fx_reminded", [])
            if key % o["id"] in seen:
                continue
            seen.append(key % o["id"])
            cur["fx_reminded"] = seen[-50:]
            common.write_json(STATE, cur)
        notify("%s · Ricordo: ordine in attesa %s" % (label, o["pair"]),
               "Scade alle %s: apri Forex e premi Autorizza o Rifiuta." % _rome_hm(o["expires"]),
               url=_fx_url(acct), tag="fx-remind-%s" % (key % o["id"]), urgent=True, app="forex", ttl=300)


def _fx_url(acct):
    return "/forex" if acct == "a" else "/forex#" + acct


def _entries_today(today, symbols=None, key="entries_notified"):
    """The symbols whose entry was already announced on `today` (New York date); adds `symbols` when given.
    With key="entries_ordered": the symbols that already had their order prepared.

    Kept in scheduler.json, so neither a restart nor a new watchlist announces the same entry twice."""
    with _lock:
        cur = common.read_json(STATE, {"jobs": {}}) or {"jobs": {}}
        seen = cur.get(key) or {}
        done = set(seen.get("symbols", [])) if seen.get("date") == today else set()
        if symbols:
            done |= set(symbols)
            cur[key] = {"date": today, "symbols": sorted(done)}
            common.write_json(STATE, cur)
        return done


def _notify_entries(symbols, no_order=""):
    """One push for all the other entries of a check, however many they are (`symbols`: strongest first)."""
    if not symbols:
        return
    names = ", ".join(symbols[:5]) + (" e altri %d" % (len(symbols) - 5) if len(symbols) > 5 else "")
    title = ("Nuovo segnale: %s" % symbols[0] if len(symbols) == 1
             else "%d nuovi segnali, il più forte è %s" % (len(symbols), symbols[0]))
    body = ("Nessun ordine: %s. Segnali: %s." % (no_order, names) if no_order
            else "%s. Li trovi nei Segnali." % names)
    notify(title, body, url="/#segnali", tag="entries")


ORDER_WAIT_MIN = 10      # a prepared order waits this long for your tap before another takes its place
MAX_TRIES = 5            # candidates tried in one check
AUTO_CONFIG = "trader/state/auto-config.json"
AUTO_PORTFOLIO = "trader/state/auto-portfolio.json"


def _waiting_order(sim, now, today):
    """The symbol of an order prepared in the last minutes that can still be confirmed, or None."""
    import propsim  # noqa: E402
    doc = common.read_json("trader/orders.json", {}) or {}
    limit = common.iso_z(now - datetime.timedelta(minutes=ORDER_WAIT_MIN))
    if str(doc.get("created_at") or "") < limit:
        return None
    risk = common.read_json("trader/state/risk.json", {}) or {}
    return next((c["order"]["symbol"] for c in propsim.pending_orders(doc, risk, sim, today) if c["can_confirm"]), None)


def _candidates(rows, sim, now, today):
    """Entries that fired today and still hold above the level at the last closed bar, strongest first."""
    local = common.ny(now)
    now_m = local.hour * 60 + local.minute
    out_of = _entries_today(today, key="entries_ordered") | {p["symbol"] for p in sim["positions"]} | {
        t["symbol"] for t in sim.get("closed", []) if str(t.get("closed_at", ""))[:10] == today}
    good = []
    for r in rows:
        res = r.get("result") or {}
        last, rng = res.get("last") or {}, res.get("opening_range") or {}
        if (res.get("status") != "triggered" or res.get("date") != today or r["symbol"] in out_of
                or float(last.get("vs_level_pct") or 0) <= 0 or not rng.get("high") or not rng.get("low")
                or not 0 <= now_m - _hm(last["bar_start"]) <= 20):
            continue
        good.append(r)
    return sorted(good, key=lambda r: -float(r["result"]["last"]["vs_level_pct"]))


def _prepare(row, cfg, now):
    """Plan, size and check one entry at its last price. Returns the order when trader-risk passes it, else None."""
    sym, res = row["symbol"], row["result"]
    end = _hm(res["last"]["bar_start"]) + 5
    clock = "%d:%02d %s" % ((end // 60 - 1) % 12 + 1, end % 60, "AM" if end < 720 else "PM")
    rng = res["opening_range"]
    for cmd in (S("trader-entry", "entry.py") + ["check", sym, "--setup", "orb", "--write"],
                S("trader-exit", "exit.py") + ["plan", "--symbol", sym, "--setup", "orb", "--date", res["date"],
                                               "--entry", str(res["last"]["close"]), "--time", clock,
                                               "--entry-bar", str((end - 570) // 5 - 1), "--interval", "5m",
                                               "--or-high", str(rng["high"]), "--or-low", str(rng["low"]),
                                               "--or-minutes", str(rng.get("minutes") or 15), "--write"],
                S("trader-budget", "size.py") + ["--config", AUTO_CONFIG, "--portfolio", AUTO_PORTFOLIO, "--write"],
                S("trader-risk", "check.py") + ["--config", AUTO_CONFIG]):
        code, out = _run(cmd)
        if code != 0:
            print("%s: %s non prepara l'ordine: %s" % (sym, os.path.basename(cmd[1]), out.strip()[-300:]),
                  file=sys.stderr)
            return None
    order = ((common.read_json("trader/orders.json", {}) or {}).get("orders") or [{}])[0]
    verdict = ((common.read_json("trader/state/risk.json", {}) or {}).get("results") or [{}])[0].get("verdict")
    return order if order.get("symbol") == sym and verdict == "PASS" else None


def autopilot(rows, now):
    """A free slot and a live entry: prepare the whole order (plan, size, risk check, odds) and notify.

    Runs at every check, so a slot freed by a closed position gets the strongest entry still standing, at
    today's price. With a position already open the new one risks half. It only writes the skills' files.
    Nothing is placed: the order waits on the dashboard for your tap on Conferma (simulation) or for you in
    your platform. Returns {"order": symbol} or {"no_order": why}."""
    import propsim  # noqa: E402
    sim = common.read_json(propsim.STATE_PATH)
    if not sim:
        return {"no_order": "la sfida simulata non è avviata"}
    today = common.ny(now).date().isoformat()
    why = propsim.slot_reason(sim, propsim.load_rules(), today)
    if why:
        return {"no_order": why}
    waiting = _waiting_order(sim, now, today)
    if waiting:
        return {"no_order": "c'è già %s da confermare" % waiting}
    cfg = common.read_json("trader/config.json", {}) or {}
    loss = float(cfg.get("max_loss_per_trade_usd") or 0)
    if sim["positions"]:
        loss = round(loss / 2.0, 2)
    pnl = (sim.get("days", {}).get(today) or {}).get("pnl", 0.0)
    used = max(0.0, -pnl) + propsim.open_risk(sim)
    daily = float(cfg.get("max_daily_loss_usd") or 0)
    if daily and used + loss > daily:
        return {"no_order": "supererebbe il tuo limite di perdita di oggi"}
    common.write_json(AUTO_CONFIG, dict(cfg, max_loss_per_trade_usd=loss))
    common.write_json(AUTO_PORTFOLIO, {"cash": round(sim["balance"] - propsim.open_cost(sim), 2), "positions": []})
    for row in _candidates(rows, sim, now, today)[:MAX_TRIES]:
        o = _prepare(row, cfg, now)
        if not o:
            continue
        sym = row["symbol"]
        _entries_today(today, {sym}, key="entries_ordered")
        # a failed replay (a new listing has no past sessions) leaves the file of an older trade: never quote it
        code, _ = _run(S("trader-timemachine", "timemachine.py") + ["run", "--write"])
        mc = ((common.read_json("trader/timemachine.json", {}) or {}).get("mc") or {}) if code == 0 else {}
        odds = (" Probabilità: target %d%%, stop %d%%." % (round(mc["p_target"] * 100), round(mc["p_stop"] * 100))
                if mc.get("p_target") is not None else " Probabilità non disponibili: controlla lo storico del titolo.")
        notify("Ordine pronto: %s" % sym, "Compra %s %s a mercato, stop %s, target %s.%s" % (
            o["qty"], sym, o.get("stop_loss_stop_price"), o.get("take_profit_limit_price"), odds),
            url="/#oggi", tag="order-" + sym, urgent=True)
        return {"order": sym}
    return {"no_order": "nessun segnale rispetta le tue regole adesso"}


def _parse(out):
    try:
        return json.loads(out)
    except ValueError:
        start = out.find("{")
        try:
            return json.loads(out[start:]) if start >= 0 else None
        except ValueError:
            return None


def _rome_hm(iso):
    import forexsim  # noqa: E402 (loaded only for forex messages)
    t = datetime.datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ")
    return forexsim.rome(t).strftime("%H:%M")


def handle(kind, out, now):
    doc = _parse(out)
    if doc is None:
        return
    stamp = common.iso_z(now)
    if kind == "news":
        feed = common.read_json(NEWS_FEED, {"items": [], "moves": []})
        seen = {i.get("id") or i.get("title") for i in feed["items"]}
        fresh = [dict(i, fetched=stamp) for i in doc.get("items", []) if (i.get("id") or i.get("title")) not in seen]
        feed["items"] = (fresh + feed["items"])[:300]
        feed["moves"], feed["checked"] = doc.get("moves", []), stamp
        common.write_json(NEWS_FEED, feed)
    elif kind == "alerts":
        feed = common.read_json(ALERT_FEED, {"rings": []})
        rings = [dict(r, at=stamp) for r in doc.get("rings", [])]
        feed["rings"] = (rings + feed["rings"])[:300]
        feed["market"], feed["checked"] = doc.get("market"), stamp
        common.write_json(ALERT_FEED, feed)
        for r in rings:
            notify("Avviso di prezzo", str(r.get("message", r)), url="/#notizie", tag="alert")
    elif kind == "entries":
        old = common.read_json(ENTRY_SCAN, {}) or {}
        today = common.ny(now).date().isoformat()
        before = _entries_today(today) | {
            r["symbol"] for r in old.get("rows", []) if (r.get("result") or {}).get("status") == "triggered"
            and (r.get("result") or {}).get("date") == today}
        rows = doc if isinstance(doc, list) else []
        common.write_json(ENTRY_SCAN, {"checked": stamp, "rows": rows})
        fired = [r for r in rows if (r.get("result") or {}).get("status") == "triggered" and r["symbol"] not in before]
        # strongest breakout first
        fired.sort(key=lambda r: -float(((r.get("result") or {}).get("last") or {}).get("vs_level_pct") or 0))
        # remember them all, those of the last check too: a symbol is announced once a day
        _entries_today(today, before | {r["symbol"] for r in fired})
        res = autopilot(rows, now)     # also with nothing new: a slot may be free again
        _notify_entries([r["symbol"] for r in fired if r["symbol"] != res.get("order")], res.get("no_order", ""))
    elif kind == "propsim":
        for t in (doc.get("result") or {}).get("closed", []):
            notify("%s chiusa: %+.2f $" % (t["symbol"], t["pnl"]), "%s azioni uscite a %s (%s)." % (
                t["qty"], t["exit"], t["reason"]), url="/#risultati", tag="closed-%s" % t.get("id"))
        st = (doc.get("summary") or {}).get("status")
        if st in ("superata", "fallita"):
            old = common.read_json(STATE, {}) or {}
            if old.get("sim_status_notified") != st:
                notify("Sfida %s" % st, (doc.get("summary") or {}).get("status_reason", ""), url="/#oggi", tag="sim")
                with _lock:
                    cur = common.read_json(STATE, {"jobs": {}}) or {"jobs": {}}
                    cur["sim_status_notified"] = st
                    common.write_json(STATE, cur)
    elif kind == "forex":
        _fx_notify("a", doc)
        if doc.get("b"):
            _fx_notify("b", doc["b"])
        if doc.get("c"):
            _fx_maven(doc["c"])


def _num(x, dec=2):
    return ("%%.%df" % dec % x).replace(".", ",")


def _fx_c_stats():
    """Test C so far: signals closed, how many won, average R. Said in every signal, so a run of luck
    or bad luck is never hidden."""
    import forexsim  # noqa: E402
    rows = (common.read_json(forexsim.state_path("c")) or {}).get("closed", [])
    rs = [t["pnl"] / t["risk_usd"] for t in rows if t.get("risk_usd")]
    if not rs:
        return "Primo segnale del Test C: ancora nessun risultato da mostrare."
    won = sum(1 for r in rs if r > 0)
    avg = sum(rs) / len(rs)
    return "Finora %d segnali chiusi, %d%% vinti, media %s%s R." % (
        len(rs), round(won / len(rs) * 100), "+" if avg >= 0 else "", _num(avg))


def _fx_maven(doc):
    """Test C: every signal is one notification with all Rocco needs to place it by hand on Maven,
    then a reminder to close it by hand when the 90 minutes are up. Nothing is sent to any broker."""
    url, res = _fx_url("c"), doc.get("result") or {}
    sm = doc.get("summary") or {}
    room = ""
    if sm.get("equity") is not None and sm.get("max_loss_floor") is not None:
        room = " Margine: %s $ dal limite massimo" % _num(sm["equity"] - sm["max_loss_floor"], 0)
        if sm.get("daily_floor") is not None:
            room += ", %s $ dal limite di oggi" % _num(sm["equity"] - sm["daily_floor"], 0)
        room += "."
    for p in res.get("opened", []):
        dec = 3 if p["pair"].endswith("JPY") else 5
        notify("Test C · SEGNALE %s %s" % ("BUY" if p["side"] == "long" else "SELL", p["pair"]),
               "Entrata circa %s · SL %s · TP %s · %s lotti (rischio %s $). Valido fino alle %s, poi lascialo perdere. "
               "Se non tocca SL o TP, chiudila a mano entro le %s.%s %s Nessun segnale è garantito." % (
                   "%.*f" % (dec, p["entry"]), "%.*f" % (dec, p["stop"]), "%.*f" % (dec, p["target"]),
                   _num(p["lots"]), _num(p["risk_usd"]), _rome_hm(p["valid_until"]), _rome_hm(p["close_by"]),
                   room, _fx_c_stats()),
               url=url, tag="fx-c-sig-%s" % p["id"], urgent=True, app="forex", ttl=600)
    for t in res.get("closed", []):
        if t["reason"] in ("target", "stop"):
            notify("Test C · %s %s (%s $)" % (t["pair"], "🎯 target" if t["reason"] == "target" else "🛑 stop",
                                              ("+" if t["pnl"] >= 0 else "") + _num(t["pnl"])),
                   "Su Maven si chiude da sola con SL e TP: controlla che sia chiusa.", url=url,
                   tag="fx-c-%s" % t["id"], app="forex")
        else:
            notify("Test C · CHIUDI ORA %s" % t["pair"],
                   "%s: se l'hai aperta su Maven, chiudila a mano adesso. Nella simulazione: %s $." % (
                       t["reason"][:1].upper() + t["reason"][1:], ("+" if t["pnl"] >= 0 else "") + _num(t["pnl"])),
                   url=url, tag="fx-c-%s" % t["id"], urgent=True, app="forex", ttl=900)
    if res.get("paused"):
        notify("Test C · stop per oggi", res["paused"] + ". Niente più segnali fino a domani.", url=url,
               tag="fx-day-c", app="forex")
    st = (doc.get("summary") or {}).get("status")
    if st in ("superata", "fallita"):
        with _lock:
            cur = common.read_json(STATE, {"jobs": {}}) or {"jobs": {}}
            if cur.get("fx_status_notified_c") == st:
                return
            cur["fx_status_notified_c"] = st
            common.write_json(STATE, cur)
        notify("Test C · sfida simulata %s" % st, (doc.get("summary") or {}).get("status_reason", ""), url=url,
               tag="fx-sim-c", app="forex")


def _fx_notify(acct, doc):
    """The notifications of one Forex test: each title starts with its name, so A and B never mix."""
    import forexsim  # noqa: E402
    label, url = forexsim.ACCOUNTS[acct]["label"], _fx_url(acct)
    k = "" if acct == "a" else acct + "-"
    res = doc.get("result") or {}
    for o in res.get("pending", []):
        notify("%s · Autorizza %s" % (label, o["ticket"].split(" · ")[0]),
               "SL %s · TP %s · rischio %s $. Valido fino alle %s: apri Forex e premi Autorizza." % (
                   o["sl"], o["tp"], o["risk_usd"], _rome_hm(o["expires"])),
               url=url, tag="fx-order-%s%s" % (k, o["id"]), urgent=True, app="forex", ttl=600)
    _fx_reminders(acct)
    for p in res.get("opened", []):
        notify("%s · %s %s %s" % (label, "compra" if p["side"] == "long" else "vende", p["pair"], p["lots"]),
               "Simulazione (%s): entrata %s, stop %s, target %s." % (
                   p["strategy"], p["entry"], p["stop"], p["target"]), url=url, tag="fx-%s%s" % (k, p["id"]), app="forex")
    for t in res.get("closed", []):
        notify("%s · %s chiusa: %+.2f $" % (label, t["pair"], t["pnl"]), "%s (%+.1f pip)." % (t["reason"], t["pips"]),
               url=url, tag="fx-%s%s" % (k, t["id"]), app="forex")
    if res.get("paused"):
        notify("%s · stop per oggi" % label, res["paused"], url=url, tag="fx-day-" + acct, app="forex")
    st = (doc.get("summary") or {}).get("status")
    if st in ("superata", "fallita"):
        key = "fx_status_notified" + ("" if acct == "a" else "_" + acct)
        with _lock:
            cur = common.read_json(STATE, {"jobs": {}}) or {"jobs": {}}
            if cur.get(key) != st:
                cur[key] = st
                common.write_json(STATE, cur)
                notify("%s · sfida %s" % (label, st), (doc.get("summary") or {}).get("status_reason", ""), url=url,
                       tag="fx-sim-" + acct, app="forex")


# ---------------------------------------------------------------- running

_lock = threading.Lock()


def record(name, **kw):
    with _lock:
        st = common.read_json(STATE, {"jobs": {}}) or {"jobs": {}}
        st["jobs"].setdefault(name, {}).update(kw)
        st["heartbeat"] = common.iso_z(common.utcnow())
        common.write_json(STATE, st)


def run_job(job, slot=None, timeout=900):
    start = common.utcnow()
    record(job["name"], label=job["label"], started=common.iso_z(start), slot=slot, running=True)
    try:
        p = subprocess.run(job["cmd"], capture_output=True, text=True, timeout=timeout, encoding="utf-8",
                           errors="replace")
        code, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        code, out, err = -1, "", "timeout dopo %d s" % timeout
    except OSError as e:
        code, out, err = -1, "", str(e)
    end = common.utcnow()
    if job.get("handler") and out:
        try:
            handle(job["handler"], out, end)
        except Exception as e:  # keep the loop alive whatever a script printed
            err += "\nhandler: %s" % e
    tail = (out[-1500:] if not job.get("handler") else "") + (("\n" + err[-1500:]) if err else "")
    record(job["name"], finished=common.iso_z(end), seconds=int((end - start).total_seconds()),
           code=code, output=tail.strip(), running=False)
    return code


def enabled_jobs():
    off = set((common.read_json("trader/schedule.json", {}) or {}).get("disabled", []))
    return [j for j in JOBS if j["name"] not in off]


def loop():
    lanes = {"slow": queue.Queue(), "fast": queue.Queue(), "forex": queue.Queue()}

    def worker(q):
        while True:
            job, slot = q.get()
            run_job(job, slot)

    for q in lanes.values():
        threading.Thread(target=worker, args=(q,), daemon=True).start()
    queued = {}
    print("scheduler: avviato in %s (%d job)" % (os.getcwd(), len(JOBS)), flush=True)
    while True:
        now = common.utcnow()
        for job in enabled_jobs():
            if job.get("needs") and not os.path.exists(job["needs"]):
                continue
            ok, slot = is_due(job, now, queued.get(job["name"]))
            if ok:
                queued[job["name"]] = slot
                lanes[job["lane"]].put((job, slot))
        record("_loop", label="pianificatore", running=True, finished=common.iso_z(now))
        time.sleep(20)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run the skills on a New York timetable.")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--run", metavar="JOB")
    a = ap.parse_args(argv)
    if a.list:
        for j in JOBS:
            when = ", ".join(j["at"]) if j.get("at") else "ogni %d min %s-%s" % (j["every"], j["from"], j["to"])
            print("%-16s %-40s %s (New York)" % (j["name"], j["label"], when))
        return 0
    if a.run:
        job = next((j for j in JOBS if j["name"] == a.run), None)
        if not job:
            print("job sconosciuto: %s" % a.run, file=sys.stderr)
            return 2
        return run_job(job)
    loop()


if __name__ == "__main__":
    sys.exit(main())
