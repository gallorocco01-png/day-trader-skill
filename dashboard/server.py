#!/usr/bin/env python3
"""The trading dashboard: one page that shows what the skills wrote.

    python3 dashboard/server.py                      # http://127.0.0.1:8765
    DASH_PASSWORD=... python3 dashboard/server.py --host 0.0.0.0

Run it in the folder that holds trader/ (the scheduler's folder). Standard
library only. It reads the skills' files and the simulated challenge; the only
things it can change are the simulated account (confirm or close a simulated
position, after you tap Conferma) and "run this job now". It has no broker
connection and cannot place a real order.

Listening beyond 127.0.0.1 requires DASH_PASSWORD. The browser logs in on
/login and keeps a cookie for a year (HTTP Basic still works for scripts).
Prefer keeping it on 127.0.0.1 and opening it through an SSH tunnel or
Tailscale: see dashboard/LEGGIMI.md.
"""

import argparse
import base64
import re
import datetime
import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common  # noqa: E402
import forexsim  # noqa: E402
import propsim  # noqa: E402
import push  # noqa: E402
import scheduler  # noqa: E402

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
FILES = {
    "watchlist": "trader/watchlist.json", "entry": "trader/entry.json", "plan": "trader/plan.json",
    "timemachine": "trader/timemachine.json", "orders": "trader/orders.json", "risk": "trader/state/risk.json",
    "broker": "trader/state/broker.json", "prices": "trader/prices.json", "alerts": "trader/alerts.json",
    "config": "trader/config.json", "portfolio": "trader/portfolio.json", "news": scheduler.NEWS_FEED,
    "alert_feed": scheduler.ALERT_FEED, "entry_scan": scheduler.ENTRY_SCAN, "scheduler": scheduler.STATE,
    "propfirm": propsim.RULES_PATH, "propsim": propsim.STATE_PATH,
}
_sim_lock = threading.Lock()
COOKIE = "trader_session"
_login_lock = threading.Lock()   # one attempt at a time: the pause can't be dodged in parallel
_fails = {}                      # client address -> (failures, first failure time)
MAX_FAILS, LOCK_SECONDS = 10, 900
# app shell files a browser fetches without the password (no data in them)
PUBLIC = {"/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
          "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
          "/icon.svg": ("icon.svg", "image/svg+xml"), "/icon-192.png": ("icon-192.png", "image/png"),
          "/icon-512.png": ("icon-512.png", "image/png"),
          # the separate Forex app: same server, same login, its own icon, name and start page
          "/forex.webmanifest": ("forex.webmanifest", "application/manifest+json"),
          "/icon-forex.svg": ("icon-forex.svg", "image/svg+xml"), "/icon-forex-192.png": ("icon-forex-192.png", "image/png"),
          "/icon-forex-512.png": ("icon-forex-512.png", "image/png")}
PAGES = ("/", "/index.html", "/forex", "/forex/")


FOREX_HEAD = ((b"<title>Trader</title>", b"<title>Forex</title>"),
              (b'href="/manifest.webmanifest"', b'href="/forex.webmanifest"'),
              (b'href="/icon.svg"', b'href="/icon-forex.svg"'),
              (b'href="/icon-192.png"', b'href="/icon-forex-192.png"'),
              (b'name="apple-mobile-web-app-title" content="Trader"', b'name="apple-mobile-web-app-title" content="Forex"'))


def as_forex(html, login=False):
    """The page of the Forex app with its own manifest, icons and name already in the HTML: iOS and Chrome read
    those tags when the icon is added to the Home screen, before any script has run."""
    heads = FOREX_HEAD[1:4] + ((b"<title>Trader \xc2\xb7 Accesso</title>", b"<title>Forex \xc2\xb7 Accesso</title>"),) \
        if login else FOREX_HEAD
    for old, new in heads:
        if old not in html:
            raise ValueError("pagina cambiata: manca %r" % old)
        html = html.replace(old, new)
    return html


def now_utc():
    return common.parse_now(os.environ.get("DASH_NOW")) if os.environ.get("DASH_NOW") else common.utcnow()


def _mtime(path):
    try:
        ts = datetime.datetime.fromtimestamp(int(os.path.getmtime(path)), datetime.timezone.utc)
        return common.iso_z(ts.replace(tzinfo=None))
    except OSError:
        return None


def build_state(forex=False):
    now = now_utc()
    d = {k: common.read_json(p) for k, p in FILES.items()}
    out = {"now": common.iso_z(now), "market": common.market_status(now),
           "files": {k: _mtime(p) for k, p in FILES.items()}}
    out.update({k: d[k] for k in ("watchlist", "entry", "plan", "orders", "risk", "prices", "alerts", "config",
                                  "entry_scan", "scheduler", "propfirm")})
    tm = d["timemachine"]
    if tm:
        tm = dict(tm)
        hist = dict(tm.get("history") or {})
        hist["trades"] = (hist.get("trades") or [])[-40:]
        tm["history"] = hist
    out["timemachine"] = tm
    b = d["broker"] or {}
    out["broker"] = {"orders": (b.get("orders") or [])[-20:], "fills": (b.get("fills") or [])[-20:]}
    news = d["news"] or {}
    out["news"] = {"checked": news.get("checked"), "moves": news.get("moves", []), "items": news.get("items", [])[:60]}
    af = d["alert_feed"] or {}
    out["alert_feed"] = {"checked": af.get("checked"), "rings": af.get("rings", [])[:40]}
    sim = d["propsim"]
    if sim and d["propfirm"]:
        rules = propsim.load_rules()
        today = out["market"]["date"]
        out["sim"] = {"summary": propsim.summary(sim, rules), "positions": sim["positions"],
                      "closed": sim["closed"][-60:][::-1], "curve": sim["curve"], "events": sim["events"][-30:][::-1],
                      "days": sim["days"],
                      "pending": propsim.pending_orders(d["orders"], d["risk"], sim, today)}
    else:
        out["sim"] = None
    out["forex"] = forex_state(now) if forex else None
    out["forex_b"] = forex_state(now, "b") if forex else None
    out["forex_c"] = forex_state(now, "c") if forex else None
    out["fx_pushes"] = fx_pushes() if forex else None
    out["push"] = {"available": push.available(), "devices": len(
        [x for x in push.subscriptions() if (x.get("app") == "forex") == forex])}
    out["jobs"] = []
    for j in scheduler.JOBS:
        if (j["name"] == "forex") != forex:   # each app lists only its own jobs
            continue
        nxt = scheduler.next_run(j, now)
        out["jobs"].append({"name": j["name"], "label": j["label"], "next_utc": common.iso_z(nxt) if nxt else None,
                            "when": ", ".join(j["at"]) if j.get("at") else
                            "ogni %d min, %s-%s" % (j["every"], j["from"], j["to"])})
    nxt_open = out["market"].get("next_open")
    if nxt_open:
        al = common.alerts()
        out["market"]["next_open_utc"] = common.iso_z(al.eastern_to_utc(
            datetime.datetime.strptime(nxt_open, "%Y-%m-%d %H:%M")))
    if out["market"].get("closes"):
        al = common.alerts()
        out["market"]["closes_utc"] = common.iso_z(al.eastern_to_utc(datetime.datetime.strptime(
            out["market"]["date"] + " " + out["market"]["closes"], "%Y-%m-%d %H:%M")))
    return out


_chart_cache = {}


def chart_bars(src, symbol):
    """Last 5-minute bars of a stock or a forex pair for the chart (free Yahoo data, cached 15 s)."""
    if src == "fx":
        if symbol not in forexsim.YAHOO:
            raise ValueError("coppia sconosciuta")
        ysym, rng = forexsim.YAHOO[symbol], "2d"
    elif src == "stock":
        if not re.fullmatch(r"[A-Z0-9.\-]{1,12}", symbol):
            raise ValueError("simbolo non valido")
        ysym, rng = symbol.replace(".", "-"), "1d"
    else:
        raise ValueError("tipo sconosciuto")
    key = (src, symbol)
    hit = _chart_cache.get(key)
    if hit and time.time() - hit[0] < 15:
        return hit[1]
    offline = os.environ.get("DASH_OFFLINE_CHART")
    if offline:
        with open(os.path.join(offline, symbol + ".json"), encoding="utf-8") as fh:
            text = fh.read()
    else:
        al, text = common.alerts(), None
        for host in al.YAHOO_HOSTS:
            code, body = al._get("https://%s/v8/finance/chart/%s?range=%s&interval=5m" % (host, ysym, rng))
            if code == 200:
                text = body
                break
        if text is None:
            raise ValueError("prezzi non disponibili adesso")
    bars = [{"t": common.iso_z(b["t"]), "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]}
            for b in forexsim.parse_bars(text)][-288:]
    doc = {"symbol": symbol, "bars": bars, "last": bars[-1]["c"] if bars else None}
    _chart_cache[key] = (time.time(), doc)
    return doc


_quote_cache = {"t": 0, "doc": None}


def _yahoo_last(pair):
    """Latest traded price of a pair from Yahoo's 1-minute chart (the 'meta' block is updated every few seconds)."""
    offline = os.environ.get("DASH_OFFLINE_QUOTES_FX")
    if offline:
        with open(os.path.join(offline, pair + ".json"), encoding="utf-8") as fh:
            return float(json.load(fh)["chart"]["result"][0]["meta"]["regularMarketPrice"])
    al = common.alerts()
    for host in al.YAHOO_HOSTS:
        code, body = al._get("https://%s/v8/finance/chart/%s?range=1d&interval=1m" % (host, forexsim.YAHOO[pair]))
        if code == 200:
            return float(json.loads(body)["chart"]["result"][0]["meta"]["regularMarketPrice"])
    raise OSError("nessun prezzo per " + pair)


def fx_quotes(now):
    """Live prices of the forex pairs plus the running profit of the open positions (cached 1 s, fetched in parallel)."""
    hit = _quote_cache
    if hit["doc"] and time.time() - hit["t"] < 1:
        return hit["doc"]
    books = {a: common.read_json(forexsim.state_path(a)) or {"positions": []} for a in forexsim.ACCOUNTS}
    pairs = list(forexsim.load_rules()["pairs"])
    prices, errors = {}, {}

    def one(p):
        try:
            prices[p] = _yahoo_last(p)
        except Exception as e:  # one pair failing must not hide the others
            errors[p] = str(e)
    threads = [threading.Thread(target=one, args=(p,)) for p in pairs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(8)
    doc = {"time": common.iso_z(now), "prices": prices, "errors": errors,
           # "a:3" = Test A's position 3: the two tests number their positions on their own
           "pnl_open": {"%s:%s" % (a, p["id"]): round(forexsim.pnl_usd(p["pair"], p["side"], p["units"], p["entry"],
                                                                      prices[p["pair"]]), 2)
                        for a, st in books.items() for p in st.get("positions", []) if p["pair"] in prices}}
    hit.update(t=time.time(), doc=doc)
    return doc


def forex_state(now, acct="a"):
    st = common.read_json(forexsim.state_path(acct))
    if not st:
        return None
    rules = forexsim.load_rules(acct=acct)
    last = {p: (s or {}).get("price") for p, s in (st.get("signals") or {}).items() if (s or {}).get("price")}
    soon = now - datetime.timedelta(hours=1)
    cal = [e for e in (st.get("calendar") or {}).get("events", [])
           if e["impact"] in ("High", "Medium") and e["utc"] >= common.iso_z(soon)][:40]
    return {"summary": forexsim.summary(st, rules, last), "rules": rules, "positions": st["positions"],
            "pending": [o for o in st.get("pending", []) if o["expires"] > common.iso_z(now)],
            "diary": forexsim.diary(st, rules), "orders_log": st.get("orders_log", [])[-20:][::-1], "missed": forex_missed(st, rules, now, acct), "active": forexsim.active_strategies(rules, now),
            "closed": sorted(st["closed"][-80:] + st.get("tests", []), key=lambda t: t["closed_at"])[::-1], "curve": st["curve"][-500:], "events": st["events"][-30:][::-1],
            "signals": st.get("signals", {}), "days": st.get("days", {}), "checked": st.get("checked"),
            "open": forexsim.fx_open(now), "calendar": cal,
            "today": (st.get("days") or {}).get(forexsim.rome(now).date().isoformat()), "calendar_error": (st.get("calendar") or {}).get("error"),
            "calendar_fetched": (st.get("calendar") or {}).get("fetched"),
            "pnl_open": {p["id"]: round(forexsim.pnl_usd(p["pair"], p["side"], p["units"], p["entry"], last[p["pair"]]), 2)
                         for p in st["positions"] if p["pair"] in last},
            "account": acct, "label": forexsim.ACCOUNTS[acct]["label"], "compare": fx_compare(st, rules, now)}


def fx_compare(st, rules, now):
    """The numbers that tell the two tests apart: trades, win rate, average R (result / risk), P&L."""
    rows = st.get("closed", [])
    rs = [t["pnl"] / t["risk_usd"] for t in rows if t.get("risk_usd")]
    wins = [t for t in rows if t["pnl"] > 0]
    today = (st.get("days") or {}).get(forexsim.rome(now).date().isoformat()) or {}
    return {"trades": len(rows), "wins": len(wins), "win_rate": round(len(wins) / len(rows) * 100) if rows else None,
            "avg_r": round(sum(rs) / len(rs), 2) if rs else None, "pnl": round(st["balance"] - rules["account_size"], 2),
            "today_pnl": today.get("pnl", 0.0), "today_trades": today.get("trades", 0), "open": len(st["positions"]),
            "target_r": forexsim.target_r(rules), "max_open": rules["max_open"],
            "max_trades_per_day": rules["max_trades_per_day"], "started": st.get("started"),
            "max_hold_min": rules.get("max_hold_min"), "manual": bool(rules.get("manual"))}


def fx_pushes():
    """The last Forex notifications, as the push log wrote them (each title starts with Test A or Test B)."""
    rows = (common.read_json(push.LOG_PATH, {"log": []}) or {"log": []}).get("log", [])
    return [r for r in rows if r.get("app") == "forex"][-40:][::-1]


_missed_cache = {}


def forex_missed(st, rules, now, acct="a"):
    """The proposals Rocco did not take (expired, refused, not executed) and what each would have done."""
    hit = _missed_cache.setdefault(acct, {"t": 0, "doc": None})
    if hit["doc"] is not None and time.time() - hit["t"] < 60:
        return hit["doc"]
    rows = [o for o in st.get("orders_log", []) if not o.get("test") and o.get("outcome") != "autorizzato"][-15:][::-1]
    bars, out = {}, []
    for o in rows:
        try:
            if o["pair"] not in bars:
                bars[o["pair"]] = forexsim.fetch_bars(o["pair"], os.environ.get("DASH_OFFLINE_FX"))
            w = forexsim.whatif(o, bars[o["pair"]], rules, now)
        except Exception:  # prices not available right now: the row simply has no verdict
            w = None
        out.append({"id": o["id"], "pair": o["pair"], "side": o["side"], "strategy": o["strategy"], "created": o["created"],
                    "outcome": o["outcome"], "sl": o["sl"], "tp": o["tp"], "lots": o["lots"], "risk_usd": o["risk_usd"],
                    "whatif": w})
    hit.update(t=time.time(), doc=out)
    return out


def forex_pause(on):
    # only the rules file changes: the account file belongs to the scheduler's tick
    with _sim_lock:
        forexsim.set_enabled(not on)
        return {"paused": bool(on)}


def sim_action(kind, body):
    now = now_utc()
    offline = os.environ.get("DASH_OFFLINE_QUOTES")
    with _sim_lock:
        rules = propsim.load_rules()
        state = propsim.load_state()
        if kind == "confirm":
            orders_doc = common.read_json("trader/orders.json", {})
            risk_doc = common.read_json("trader/state/risk.json", {})
            idx = int(body.get("index", 0))
            cand = next((c for c in propsim.pending_orders(orders_doc, risk_doc, state, "") if c["index"] == idx), None)
            if not cand:
                raise propsim.SimError("non c'è un ordine %d" % idx)
            sym = cand["order"]["symbol"].upper()
            px, errors = propsim.quotes([sym], offline)
            res = propsim.confirm(state, rules, orders_doc, risk_doc, idx,
                                  {"price": px[sym]} if sym in px else None, now, str(body.get("fingerprint", "")))
        elif kind == "close":
            pid = int(body.get("id", 0))
            pos = next((p for p in state["positions"] if p["id"] == pid), None)
            if not pos:
                raise propsim.SimError("nessuna posizione %d" % pid)
            px, _ = propsim.quotes([pos["symbol"]], offline)
            res = propsim.close_manual(state, rules, pid, px.get(pos["symbol"]), now)
        else:
            raise propsim.SimError("azione sconosciuta")
        common.write_json(propsim.STATE_PATH, state)
        return res


class Handler(BaseHTTPRequestHandler):
    password = None
    server_version = "TraderDashboard/1"

    def log_message(self, fmt, *args):
        if os.environ.get("DASH_LOG"):
            super().log_message(fmt, *args)

    def _token(self):
        # the login cookie: derived from the password, so changing the password logs every device out
        return hmac.new(self.password.encode(), b"trader-session-v1", "sha256").hexdigest()

    def _cookie_ok(self):
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and hmac.compare_digest(v.encode(), self._token().encode()):
                return True
        return False

    def _authed(self):
        if not self.password:
            return True
        if self._cookie_ok():
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                _, _, pw = base64.b64decode(h[6:]).decode("utf-8").partition(":")
            except Exception:
                return False
            return hmac.compare_digest(pw.encode(), self.password.encode())
        return False

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _guard(self, page=False):
        if self._authed():
            return True
        if page:  # a page: go to the login form instead of the browser's password box
            self.send_response(303)
            self.send_header("Location", "/login?to=forex" if self.path.split("?")[0].startswith("/forex") else "/login")
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self._send(401, {"error": "accesso richiesto", "login": "/login"})
        return False

    def _client(self):
        fwd = self.headers.get("X-Forwarded-For", "")
        return fwd.split(",")[-1].strip() if fwd else self.client_address[0]

    def _login(self, body):
        pw = str(body.get("password", "")).strip()
        who, now = self._client(), time.time()
        with _login_lock:
            n, first = _fails.get(who, (0, now))
            if now - first > LOCK_SECONDS:
                n, first = 0, now
            if n >= MAX_FAILS:
                return self._send(429, {"error": "Troppi tentativi: riprova tra 15 minuti"})
            ok = bool(self.password) and hmac.compare_digest(pw.encode(), self.password.encode())
            if not ok:
                _fails[who] = (n + 1, first)
                time.sleep(1.5)  # slows down guessing; the lock makes it apply to every attempt
                return self._send(401, {"error": "Password sbagliata"})
            _fails.pop(who, None)
        data = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        self.send_header("Set-Cookie", "%s=%s; Max-Age=31536000; Path=/; HttpOnly; SameSite=Lax%s" % (
            COOKIE, self._token(), secure))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in PUBLIC:
            name, ctype = PUBLIC[path]
            with open(os.path.join(STATIC, name), "rb") as fh:
                return self._send(200, fh.read(), ctype)
        if path == "/login":
            with open(os.path.join(STATIC, "login.html"), "rb") as fh:
                page = fh.read()
            if "to=forex" in self.path.partition("?")[2].split("&"):
                page = as_forex(page, login=True)
            return self._send(200, page, "text/html; charset=utf-8")
        if not self._guard(page=path in PAGES):
            return
        if path in PAGES:
            with open(os.path.join(STATIC, "index.html"), "rb") as fh:
                page = fh.read()
            return self._send(200, as_forex(page) if path.startswith("/forex") else page, "text/html; charset=utf-8")
        if path == "/api/push/key":
            if not push.available():
                return self._send(503, {"error": "sulla VPS manca python3-cryptography"})
            return self._send(200, {"key": push.public_key()})
        if path == "/api/fxquotes":
            try:
                return self._send(200, fx_quotes(now_utc()))
            except Exception as e:
                return self._send(502, {"error": "prezzi non disponibili: %s" % e})
        if path == "/api/chart":
            q = dict(x.partition("=")[::2] for x in self.path.partition("?")[2].split("&") if x)
            try:
                return self._send(200, chart_bars(q.get("src", ""), q.get("symbol", "").upper()))
            except (ValueError, OSError) as e:
                return self._send(502, {"error": str(e)})
            except Exception as e:
                return self._send(502, {"error": "prezzi non disponibili: %s" % e})
        if path == "/api/state":
            try:
                return self._send(200, build_state(forex="forex=1" in self.path.partition("?")[2]))
            except Exception as e:
                return self._send(500, {"error": str(e)})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        # a custom header a cross-site form cannot set: blocks requests forged by other pages
        if self.headers.get("X-Trader-Dashboard") != "1":
            return self._send(403, {"error": "richiesta non valida"})
        try:
            n = min(int(self.headers.get("Content-Length") or 0), 10000)
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self._send(400, {"error": "JSON non valido"})
        path = self.path.split("?")[0]
        if path == "/api/login":
            return self._login(body)
        if not self._guard():
            return
        try:
            if path == "/api/sim/confirm":
                return self._send(200, {"ok": True, "result": sim_action("confirm", body)})
            if path == "/api/sim/close":
                return self._send(200, {"ok": True, "result": sim_action("close", body)})
            if path in ("/api/forex/approve", "/api/forex/reject"):
                try:
                    acct = "b" if body.get("account") == "b" else "a"
                    res = forexsim.authorize(int(body.get("id", 0)), path.endswith("approve"), now_utc(),
                                             os.environ.get("DASH_OFFLINE_FX"), acct)
                except forexsim.FxError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"ok": True, "result": res["result"]})
            if path == "/api/forex/pause":
                return self._send(200, {"ok": True, "result": forex_pause(bool(body.get("on")))})
            if path == "/api/push/subscribe":
                try:
                    n = push.subscribe(body.get("subscription"), body.get("label", ""), body.get("app", "azioni"))
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                return self._send(200, {"ok": True, "devices": n})
            if path == "/api/push/test":
                fxapp = body.get("app") == "forex"
                res = push.send("Notifiche attive", "Da ora gli ordini da autorizzare arrivano qui." if fxapp else
                                "Da ora i segnali arrivano qui.", url="/forex" if fxapp else "/#oggi", tag="test",
                                app="forex" if fxapp else "azioni")
                return self._send(200 if res["sent"] else 502, dict(res, error="; ".join(res["errors"]) or None))
            if path == "/api/run":
                job = next((j for j in scheduler.JOBS if j["name"] == body.get("job")), None)
                if not job:
                    return self._send(400, {"error": "job sconosciuto"})
                threading.Thread(target=scheduler.run_job, args=(job,), daemon=True).start()
                return self._send(200, {"ok": True, "started": job["name"]})
        except propsim.SimError as e:
            return self._send(400, {"error": str(e)})
        self._send(404, {"error": "not found"})


def main(argv=None):
    ap = argparse.ArgumentParser(description="Trading dashboard (read-only toward any broker).")
    ap.add_argument("--host", default=os.environ.get("DASH_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("DASH_PORT", "8765")))
    a = ap.parse_args(argv)
    Handler.password = os.environ.get("DASH_PASSWORD") or None
    if a.host not in ("127.0.0.1", "localhost", "::1") and not Handler.password:
        print("server.py: per ascoltare su %s serve DASH_PASSWORD" % a.host, file=sys.stderr)
        return 2
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print("Dashboard su http://%s:%d (cartella %s)" % (a.host, a.port, os.getcwd()), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
