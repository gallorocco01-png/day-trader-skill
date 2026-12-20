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

Optional Telegram notifications for alerts and entry triggers: set
TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in the environment.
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
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402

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

def notify(text):
    tok, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    try:
        urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % tok, data, timeout=15).read()
    except Exception as e:  # a notification must never stop the scheduler
        print("telegram: %s" % e, file=sys.stderr)


def _parse(out):
    try:
        return json.loads(out)
    except ValueError:
        start = out.find("{")
        try:
            return json.loads(out[start:]) if start >= 0 else None
        except ValueError:
            return None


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
            notify("ALERT " + str(r.get("message", r)))
    elif kind == "entries":
        old = common.read_json(ENTRY_SCAN, {}) or {}
        before = {r["symbol"] for r in old.get("rows", []) if (r.get("result") or {}).get("status") == "triggered"}
        rows = doc if isinstance(doc, list) else []
        common.write_json(ENTRY_SCAN, {"checked": stamp, "rows": rows})
        for r in rows:
            res = r.get("result") or {}
            if res.get("status") == "triggered" and r["symbol"] not in before:
                t = res.get("trigger") or {}
                notify("ENTRATA %s: chiusura sopra %s a %s (%s). Pianifica stop e target prima di comprare." % (
                    r["symbol"], res.get("level"), t.get("price"), t.get("time")))
    elif kind == "propsim":
        for t in (doc.get("result") or {}).get("closed", []):
            notify("Sfida simulata: chiusa %s %s a %s (%s), %+.2f $" % (
                t["symbol"], t["qty"], t["exit"], t["reason"], t["pnl"]))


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
    lanes = {"slow": queue.Queue(), "fast": queue.Queue()}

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
