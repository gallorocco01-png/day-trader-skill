"""The dashboard's simulated prop-firm challenge, the scheduler's clock and the web server."""

import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from _load import FIX, ROOT

sys.path.insert(0, os.path.join(ROOT, "dashboard"))
import common  # noqa: E402
import propsim  # noqa: E402
import push  # noqa: E402
import scheduler  # noqa: E402

QUOTES = os.path.join(FIX, "trader-alerts")


def orders_and_risk():
    with open(os.path.join(FIX, "trader-risk", "orders-tsla.json")) as fh:
        orders = json.load(fh)
    fp = common.load("trader-risk", "check.py").fingerprint(orders["orders"][0])
    risk = {"date": "2026-10-19", "results": [{"index": 1, "fingerprint": fp, "verdict": "PASS"}]}
    return orders, risk


def fresh(preset="ttp_day_disciplined"):
    rules = propsim.rules_for(preset)
    return rules, propsim.new_state(rules, common.parse_now("2026-10-19 09:00"))


class Challenge(unittest.TestCase):
    def test_confirm_needs_the_order_on_screen_and_a_risk_pass(self):
        rules, st = fresh()
        orders, risk = orders_and_risk()
        now = common.parse_now("2026-10-19 10:16")
        with self.assertRaises(propsim.SimError):
            propsim.confirm(st, rules, orders, risk, 1, {"price": 364.2}, now, "another-order")
        blocked = dict(risk, results=[dict(risk["results"][0], verdict="BLOCK", reasons=["over the limit"])])
        with self.assertRaises(propsim.SimError):
            propsim.confirm(st, rules, orders, blocked, 1, {"price": 364.2}, now)
        pos = propsim.confirm(st, rules, orders, risk, 1, {"price": 364.2}, now)
        self.assertEqual((pos["symbol"], pos["qty"], pos["stop"], pos["target"]), ("TSLA", 8, 358.32, 370.04))
        with self.assertRaises(propsim.SimError):  # one yes covers one order, once
            propsim.confirm(st, rules, orders, risk, 1, {"price": 364.2}, now)

    def test_two_positions_at_once_and_not_a_third(self):
        rules, st = fresh()
        orders, risk = orders_and_risk()
        now = common.parse_now("2026-10-19 10:16")
        propsim.confirm(st, rules, orders, risk, 1, {"price": 364.2}, now)
        fp = common.load("trader-risk", "check.py").fingerprint

        def other(sym, qty):
            o = json.loads(json.dumps(orders).replace("TSLA", sym))
            o["orders"][0]["qty"] = qty
            return o, dict(risk, results=[dict(risk["results"][0], fingerprint=fp(o["orders"][0]))])
        with self.assertRaisesRegex(propsim.SimError, "questo titolo"):
            propsim.confirm(st, rules, *other("TSLA", "2"), 1, {"price": 364.2}, now)
        with self.assertRaisesRegex(propsim.SimError, "denaro libero"):
            propsim.confirm(st, rules, *other("AMD", "7"), 1, {"price": 364.2}, now)
        propsim.confirm(st, rules, *other("AMD", "2"), 1, {"price": 364.2}, now)
        self.assertEqual([p["symbol"] for p in st["positions"]], ["TSLA", "AMD"])
        with self.assertRaisesRegex(propsim.SimError, "TSLA e AMD aperte"):
            propsim.confirm(st, rules, *other("NVDA", "1"), 1, {"price": 364.2}, now)

    def test_market_closed_refuses(self):
        rules, st = fresh()
        orders, risk = orders_and_risk()
        with self.assertRaises(propsim.SimError):
            propsim.confirm(st, rules, orders, risk, 1, {"price": 364.2},
                            common.parse_now("2026-10-19 08:00"))

    def test_target_stop_and_flat_by(self):
        rules, st = fresh()
        orders, risk = orders_and_risk()
        propsim.confirm(st, rules, orders, risk, 1, {"price": 364.2}, common.parse_now("2026-10-19 10:16"))
        propsim.tick(st, rules, {"TSLA": 365.0}, common.parse_now("2026-10-19 10:30"))
        self.assertEqual(len(st["positions"]), 1)
        closed = propsim.tick(st, rules, {"TSLA": 371.0}, common.parse_now("2026-10-19 10:45"))
        self.assertEqual(closed[0]["reason"], "target")
        self.assertEqual(closed[0]["exit"], 370.04)
        self.assertGreater(st["balance"], 5000)

    def test_flat_by_closes_before_the_bell(self):
        rules, st = fresh()
        orders, risk = orders_and_risk()
        propsim.confirm(st, rules, orders, risk, 1, {"price": 364.2}, common.parse_now("2026-10-19 10:16"))
        closed = propsim.tick(st, rules, {"TSLA": 366.0}, common.parse_now("2026-10-19 15:55"))
        self.assertEqual(closed[0]["reason"], "fine giornata")
        self.assertEqual(st["positions"], [])

    def test_daily_limit_pauses_ttp_and_fails_classic(self):
        for preset, status in (("ttp_day_disciplined", "attiva"), ("classica", "fallita")):
            rules, st = fresh(preset)
            orders, risk = orders_and_risk()
            if preset == "classica":
                orders["orders"][0]["qty"] = "60"
                orders["orders"][0]["stop_loss_stop_price"] = "300"
                fp = common.load("trader-risk", "check.py").fingerprint(orders["orders"][0])
                risk["results"][0]["fingerprint"] = fp
            propsim.confirm(st, rules, orders, risk, 1, {"price": 364.2}, common.parse_now("2026-10-19 10:16"))
            drop = 357.0 if preset != "classica" else 340.0
            propsim.tick(st, rules, {"TSLA": drop}, common.parse_now("2026-10-19 10:30"))
            self.assertEqual(st["status"], status, preset)
            self.assertEqual(st["positions"], [], preset)
            if status == "attiva":
                self.assertTrue(st["days"]["2026-10-19"]["paused"])
                with self.assertRaises(propsim.SimError):
                    propsim.confirm(st, rules, orders, dict(risk), 1, {"price": 364.2},
                                    common.parse_now("2026-10-19 11:00"))

    def test_passing_needs_target_positions_and_consistency(self):
        rules, st = fresh()
        st["balance"] = 5400.0
        st["days"] = {"2026-10-%02d" % d: {"start_balance": 5000, "pnl": 20.0, "trades": 1, "paused": False}
                      for d in range(1, 21)}
        st["closed"] = [{"entry": 10, "exit": 11, "pnl": 20, "held_seconds": 600} for _ in range(19)]
        self.assertFalse(propsim.passed(st, rules))  # 19 of 20 positions
        st["closed"].append({"entry": 10, "exit": 11, "pnl": 20, "held_seconds": 600})
        self.assertTrue(propsim.passed(st, rules))
        st["days"]["2026-10-01"]["pnl"] = 300.0  # one day made most of the profit
        self.assertFalse(propsim.passed(st, rules))


class Clock(unittest.TestCase):
    def job(self, name):
        return next(j for j in scheduler.JOBS if j["name"] == name)

    def test_slots_follow_new_york(self):
        orb = self.job("scan_orb")
        self.assertEqual(scheduler.is_due(orb, common.parse_now("2026-10-19 10:15"), None), (True, "2026-10-19 10:15"))
        self.assertEqual(scheduler.is_due(orb, common.parse_now("2026-10-19 10:17"), "2026-10-19 10:15")[0], False)
        self.assertEqual(scheduler.is_due(orb, common.parse_now("2026-10-19 10:40"), "2026-10-19 09:50")[0], False)

    def test_weekends_and_holidays_are_skipped(self):
        news = self.job("news")
        self.assertFalse(scheduler.is_due(news, common.parse_now("2026-10-18 10:00"), None)[0])  # Sunday
        self.assertFalse(scheduler.is_due(news, common.parse_now("2026-12-25 10:00"), None)[0])  # Christmas

    def test_every_n_minutes(self):
        alerts = self.job("alerts")
        self.assertEqual(scheduler.is_due(alerts, common.parse_now("2026-10-19 09:33"), None)[1], "2026-10-19 09:32")
        self.assertFalse(scheduler.is_due(alerts, common.parse_now("2026-10-19 09:20"), None)[0])

    def test_no_job_can_place_an_order(self):
        for j in scheduler.JOBS:
            self.assertNotIn("trader-broker", " ".join(j["cmd"]), j["name"])


class Entries(unittest.TestCase):
    """What the watchlist check prepares and sends to the phone."""
    NOW = "2026-10-19 10:16"

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.dir)
        self.sent, self.cmds, self.codes = [], [], {}
        self.old = scheduler.notify, scheduler._run
        scheduler.notify = lambda title, body, **kw: self.sent.append((title, body))
        scheduler._run = self.fake
        common.write_json("trader/config.json", {"max_loss_per_trade_usd": 25, "max_daily_loss_usd": 80})
        self.rules, self.sim = fresh()
        common.write_json(propsim.RULES_PATH, self.rules)
        self.save()

    def tearDown(self):
        scheduler.notify, scheduler._run = self.old
        os.chdir(self.cwd)
        shutil.rmtree(self.dir)

    def save(self):
        common.write_json(propsim.STATE_PATH, self.sim)

    def hold(self, sym, entry=100.0, stop=98.0, qty=10):
        self.sim["positions"].append({"id": len(self.sim["positions"]) + 1, "symbol": sym, "qty": qty, "entry": entry,
                                      "stop": stop, "target": entry * 2, "last_price": entry})
        self.save()

    def fake(self, cmd, timeout=300):
        """The skills' scripts: size.py writes an order for the planned symbol, check.py passes it."""
        name = os.path.basename(cmd[1])
        self.cmds.append((name, cmd[2:]))
        if name == "exit.py":
            self.plan = cmd[cmd.index("--symbol") + 1]
        if self.codes.get(name) or self.codes.get((name, getattr(self, "plan", None))):
            return 1, "no"
        if name == "size.py":
            self.loss = common.read_json(scheduler.AUTO_CONFIG)["max_loss_per_trade_usd"]
            self.cash = common.read_json(scheduler.AUTO_PORTFOLIO)["cash"]
            common.write_json("trader/orders.json", {
                "created_at": common.iso_z(self.now),
                "orders": [{"symbol": self.plan, "side": "buy", "qty": "8", "stop_loss_stop_price": "14.06",
                            "take_profit_limit_price": "23.24"}]})
        if name == "check.py":
            o = common.read_json("trader/orders.json")["orders"][0]
            fp = common.load("trader-risk", "check.py").fingerprint(o)
            common.write_json("trader/state/risk.json", {
                "date": "2026-10-19", "results": [{"index": 1, "fingerprint": fp, "verdict": "PASS"}]})
        return 0, ""

    def check(self, symbols, now=NOW, over=1.0, bar="10:10"):
        self.now = common.parse_now(now)
        rows = [{"symbol": s, "result": {
            "status": "triggered", "date": now[:10], "opening_range": {"high": 15.8, "low": 12.32, "minutes": 15},
            "last": {"bar_start": bar, "close": 16.5, "vs_level_pct": over - i / 1000.0}}}
            for i, s in enumerate(symbols)]
        scheduler.handle("entries", json.dumps(rows), self.now)

    def titles(self):
        return [t for t, _ in self.sent]

    def test_many_entries_are_one_order_and_one_push(self):
        self.check(["S%d" % i for i in range(57)])
        self.assertEqual(self.titles(), ["Ordine pronto: S0", "56 nuovi segnali, il più forte è S1"])
        plan = dict(self.cmds)["exit.py"]
        self.assertEqual(plan[plan.index("--time") + 1], "10:15 AM")
        self.assertEqual(plan[plan.index("--entry-bar") + 1], "8")
        self.assertEqual(plan[plan.index("--entry") + 1], "16.5")    # the last price, not the old trigger

    def test_a_symbol_is_announced_once_a_day(self):
        self.hold("XX")
        self.hold("YY")
        self.check(["AA", "BB"])
        self.check(["CC"])          # a new watchlist without AA and BB
        self.check(["AA", "BB"])    # and back again
        self.assertEqual(self.titles(), ["2 nuovi segnali, il più forte è AA", "Nuovo segnale: CC"])
        self.check(["AA"], "2026-10-20 10:16")
        self.assertEqual(self.titles()[-1], "Nuovo segnale: AA")

    def test_two_positions_are_the_limit(self):
        self.hold("XX")
        self.check(["AA"])
        self.assertEqual(self.titles(), ["Ordine pronto: AA"])
        self.assertEqual((self.loss, self.cash), (12.5, 4000.0))    # half the risk, only the free money
        self.hold("YY")
        self.check(["BB"], "2026-10-19 10:28", bar="10:20")
        self.assertIn("Nessun ordine: hai già XX e YY aperte", self.sent[-1][1])

    def test_a_freed_slot_gets_an_old_entry_that_still_stands(self):
        self.hold("XX")
        self.hold("YY")
        self.check(["AA", "BB"])
        self.sim["positions"].pop()
        self.save()
        self.check(["AA", "BB"])
        self.assertEqual(self.titles()[-1], "Ordine pronto: AA")
        n = len(self.sent)
        self.check(["AA", "BB"], "2026-10-19 10:20", bar="10:15")    # AA still waits for the tap
        self.assertEqual(len(self.sent), n)
        self.check(["AA", "BB"], "2026-10-19 10:28", bar="10:20")    # not taken: the next one, never AA again
        self.assertEqual(self.titles()[n:], ["Ordine pronto: BB"])

    def test_faded_stale_or_refused_entries_get_no_order(self):
        self.check(["AA"], over=-0.2)
        self.check(["BB"], bar="09:45")
        self.assertFalse(self.cmds)
        self.assertIn("Nessun ordine", self.sent[-1][1])
        self.codes[("size.py", "CC")] = 1                             # refused: the next candidate is tried
        self.check(["CC", "DD"])
        self.assertIn("Ordine pronto: DD", self.titles())

    def test_daily_limits_stop_new_orders(self):
        self.sim["days"]["2026-10-19"] = {"start_balance": 5000.0, "pnl": -60.0, "trades": 2, "paused": False}
        self.save()
        self.check(["AA"])
        self.assertIn("limite di perdita", self.sent[-1][1])
        self.sim["days"]["2026-10-19"].update(pnl=0.0, trades=3)
        self.save()
        self.check(["BB"])
        self.assertIn("3 operazioni oggi", self.sent[-1][1])
        self.assertFalse(self.cmds)

    def test_failed_time_machine_never_quotes_old_odds(self):
        common.write_json("trader/timemachine.json", {"mc": {"p_target": 0.77, "p_stop": 0.11}})
        self.codes["timemachine.py"] = 1
        self.check(["AA"])
        self.assertIn("Probabilità non disponibili", self.sent[0][1])
        self.codes.clear()
        self.check(["BB"], "2026-10-19 10:28", bar="10:20")
        self.assertIn("target 77%", self.sent[-1][1])


class Push(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.cwd = os.getcwd()
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.dir)

    @unittest.skipUnless(push.available(), "cryptography not installed")
    def test_a_browser_can_decrypt_the_message(self):
        # play the browser: its own key pair and auth secret, then RFC 8291 decryption
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives.kdf.hkdf import HKDF
        ua = ec.generate_private_key(ec.SECP256R1())
        ua_pub = ua.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        auth = os.urandom(16)
        keys = {"p256dh": base64.urlsafe_b64encode(ua_pub).rstrip(b"=").decode(),
                "auth": base64.urlsafe_b64encode(auth).rstrip(b"=").decode()}
        body = push.encrypt(keys, b'{"title":"Ordine pronto"}')
        salt, idlen = body[:16], body[20]
        as_pub = body[21:21 + idlen]
        shared = ua.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
        ikm = HKDF(hashes.SHA256(), 32, auth, b"WebPush: info\x00" + ua_pub + as_pub).derive(shared)
        cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
        nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
        plain = AESGCM(cek).decrypt(nonce, body[21 + idlen:], None)
        self.assertEqual(plain, b'{"title":"Ordine pronto"}\x02')

    @unittest.skipUnless(push.available(), "cryptography not installed")
    def test_vapid_key_is_kept_and_subscriptions_checked(self):
        k1 = push.public_key()
        self.assertEqual(k1, push.public_key())
        self.assertEqual(len(base64.urlsafe_b64decode(k1 + "=")), 65)
        with self.assertRaises(ValueError):
            push.subscribe({"endpoint": "http://evil", "keys": {"p256dh": "x", "auth": "y"}})
        sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "x", "auth": "y"}}
        self.assertEqual(push.subscribe(sub), 1)
        self.assertEqual(push.subscribe(sub), 1)  # same device twice is one device


class Server(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server
        cls.dir = tempfile.mkdtemp()
        cls.cwd = os.getcwd()
        os.chdir(cls.dir)
        os.makedirs("trader/state")
        orders, risk = orders_and_risk()
        common.write_json("trader/orders.json", orders)
        common.write_json("trader/state/risk.json", risk)
        propsim.main(["init"])
        os.environ["DASH_NOW"] = "2026-10-19 10:16"
        os.environ["DASH_OFFLINE_QUOTES"] = QUOTES
        server.Handler.password = "pw"
        cls.srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = "http://127.0.0.1:%d" % cls.srv.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        os.chdir(cls.cwd)
        shutil.rmtree(cls.dir)
        os.environ.pop("DASH_NOW", None)
        os.environ.pop("DASH_OFFLINE_QUOTES", None)

    def req(self, path, body=None, auth="pw", header=True):
        r = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode())
        if auth:
            r.add_header("Authorization", "Basic " + base64.b64encode(("u:" + auth).encode()).decode())
        if header:
            r.add_header("X-Trader-Dashboard", "1")
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, json.loads(resp.read() or b"null") if path.startswith("/api") else None
        except urllib.error.HTTPError as e:
            return e.code, None

    def test_password_and_cross_site_guard(self):
        self.assertEqual(self.req("/api/state", auth=None)[0], 401)
        self.assertEqual(self.req("/api/state", auth="wrong")[0], 401)
        self.assertEqual(self.req("/api/sim/confirm", {"index": 1}, header=False)[0], 403)
        self.assertEqual(self.req("/")[0], 200)

    def test_login_page_sets_a_cookie_that_opens_the_app(self):
        import http.client
        port = self.srv.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request("GET", "/")
        r = c.getresponse(); r.read()
        self.assertEqual((r.status, r.getheader("Location")), (303, "/login"))
        c.request("POST", "/api/login", body='{"password": "nope"}', headers={"X-Trader-Dashboard": "1"})
        r = c.getresponse(); r.read()
        self.assertEqual(r.status, 401)
        c.request("POST", "/api/login", body='{"password": "pw"}', headers={"X-Trader-Dashboard": "1"})
        r = c.getresponse(); r.read()
        self.assertEqual(r.status, 200)
        cookie = r.getheader("Set-Cookie").split(";")[0]
        self.assertIn("HttpOnly", r.getheader("Set-Cookie"))
        c.request("GET", "/api/state", headers={"Cookie": cookie})
        r = c.getresponse(); r.read()
        self.assertEqual(r.status, 200)
        c.request("POST", "/api/login", body='{"password": " pw "}', headers={"X-Trader-Dashboard": "1"})
        r = c.getresponse(); r.read()
        self.assertEqual(r.status, 200)  # a stray space from the phone keyboard is ignored
        c.request("GET", "/api/state", headers={"Cookie": "trader_session=forged"})
        r = c.getresponse(); r.read()
        self.assertEqual(r.status, 401)

    def test_too_many_wrong_passwords_lock_the_address(self):
        import server
        server._fails["203.0.113.9"] = (server.MAX_FAILS, __import__("time").time())
        try:
            r = urllib.request.Request(self.base + "/api/login", data=b'{"password": "pw"}',
                                       headers={"X-Trader-Dashboard": "1", "X-Forwarded-For": "203.0.113.9"})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(r)
            self.assertEqual(cm.exception.code, 429)
        finally:
            server._fails.clear()

    def test_state_and_simulated_confirm(self):
        code, st = self.req("/api/state")
        self.assertEqual(code, 200)
        self.assertTrue(st["sim"]["pending"][0]["can_confirm"])
        self.assertEqual(self.req("/api/sim/confirm", {"index": 1, "fingerprint": "another-order"})[0], 400)
        self.assertEqual(self.req("/api/sim/confirm", {"index": 1})[0], 400)  # which order was on screen?
        code, res = self.req("/api/sim/confirm", {"index": 1, "fingerprint": st["sim"]["pending"][0]["fingerprint"]})
        self.assertEqual(code, 200, res)
        self.assertEqual(res["result"]["symbol"], "TSLA")
        code, st = self.req("/api/state")
        self.assertEqual(len(st["sim"]["positions"]), 1)
        self.assertFalse(st["sim"]["pending"][0]["can_confirm"])


if __name__ == "__main__":
    unittest.main()
