"""The dashboard's automatic forex simulation: clock, strategies, news filter, sizing, limits."""

import datetime
import json
import math
import os
import shutil
import sys
import tempfile
import unittest

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "dashboard"))
import forexsim as fx  # noqa: E402

UTC = datetime.datetime


def bars(start, n, f, step=5):
    """n 5-minute bars from `start`; f(i) gives the close, high/low are +-2 pips around open/close."""
    out, prev = [], f(0)
    for i in range(n):
        c = f(i)
        out.append({"t": start + datetime.timedelta(minutes=step * i), "o": prev,
                    "h": max(prev, c) + 0.0002, "l": min(prev, c) - 0.0002, "c": c})
        prev = c
    return out


def yahoo_json(bs):
    ts = [int(b["t"].replace(tzinfo=datetime.timezone.utc).timestamp()) for b in bs]
    q = {k: [b[k[0]] for b in bs] for k in ("open", "high", "low", "close")}
    return json.dumps({"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [q]}}]}})


class Clock(unittest.TestCase):
    def test_rome_time_and_forex_week(self):
        self.assertEqual(fx.rome(UTC(2026, 12, 21, 7, 0)).hour, 8)        # winter: UTC+1
        self.assertEqual(fx.rome(UTC(2026, 7, 1, 7, 0)).hour, 9)          # summer: UTC+2
        self.assertFalse(fx.fx_open(UTC(2026, 12, 19, 12)))               # Saturday
        self.assertFalse(fx.fx_open(UTC(2026, 12, 20, 21)))               # Sunday 22:00 Rome
        self.assertTrue(fx.fx_open(UTC(2026, 12, 20, 22, 30)))            # Sunday 23:30 Rome
        self.assertFalse(fx.fx_open(UTC(2026, 12, 25, 22, 30)))           # Friday 23:30 Rome
        rules = fx.load_rules("/nonexistent")
        self.assertTrue(fx.can_enter(UTC(2026, 12, 21, 9), rules))
        self.assertFalse(fx.can_enter(UTC(2026, 12, 21, 18), rules))      # 19:00 Rome
        self.assertFalse(fx.can_enter(UTC(2026, 12, 25, 9), rules))       # Christmas


class Money(unittest.TestCase):
    def test_pnl_and_size_for_usd_base_and_quote(self):
        self.assertAlmostEqual(fx.pnl_usd("EURUSD", "long", 100000, 1.1000, 1.1010), 100.0)
        self.assertAlmostEqual(fx.pnl_usd("EURUSD", "short", 100000, 1.1000, 1.1010), -100.0)
        self.assertAlmostEqual(fx.pnl_usd("USDJPY", "long", 100000, 150.00, 150.10), 10000 / 150.10)
        u = fx.units_for("EURUSD", 50, 0.0020, 1.1)       # 20 pips for 50 $ -> 25,000 units
        self.assertEqual(u, 25000)
        u = fx.units_for("USDJPY", 50, 0.20, 150.0)       # 20 pips on USDJPY
        self.assertEqual(u, 37000)
        self.assertLessEqual(fx.pnl_usd("USDJPY", "long", u, 150.0, 149.8) * -1, 50.0)


class Strategies(unittest.TestCase):
    def test_trend_pullback_fires_long(self):
        start = UTC(2026, 12, 21, 0, 0)
        # steady climb, then a dip to the 20 EMA and a bullish bar back up
        b = bars(start, 300, lambda i: 1.1000 + 0.00005 * i)
        b15 = fx.resample(b)
        last = b15[-1]
        closes = [x["c"] for x in b15]
        e20 = fx.ema(closes, 20)[-1]
        last.update(o=e20 - 0.0001, l=e20 - 0.0003, c=e20 + 0.0004, h=e20 + 0.0005)
        sig = fx.signal_trend("EURUSD", b15)
        self.assertEqual(sig["trend"], "rialzo")
        self.assertEqual((sig["status"], sig["side"]), ("segnale", "long"))
        self.assertGreater(sig["stop_dist"], 0)

    def test_flat_market_waits(self):
        b = bars(UTC(2026, 12, 21), 300, lambda i: 1.1 + 0.0003 * math.sin(i / 3))
        self.assertNotEqual(fx.signal_trend("EURUSD", fx.resample(b))["status"], "segnale")

    def test_london_breakout(self):
        day = UTC(2026, 12, 21, 0, 0)       # 01:00 Rome
        asia = bars(day, 84, lambda i: 1.1000 + 0.0010 * math.sin(i / 5))      # range ~ 24 pips
        brk = bars(day + datetime.timedelta(hours=7), 6, lambda i: 1.1015 + 0.0005 * i)
        all_ = asia + brk
        now = day + datetime.timedelta(hours=7, minutes=16)  # 08:16 Rome
        sig = fx.signal_london("EURUSD", all_, fx.completed(fx.resample(all_), now), now)
        self.assertEqual((sig["status"], sig["side"]), ("segnale", "long"))
        late = day + datetime.timedelta(hours=11)
        self.assertIn("fuori orario", fx.signal_london("EURUSD", all_, fx.resample(all_), late)["status"])


class Tick(unittest.TestCase):
    def setUp(self):
        self.rules = fx.load_rules("/nonexistent")
        self.now = UTC(2026, 12, 21, 9, 0)
        self.state = fx.new_state(self.rules, self.now)

    def _pos(self, **kw):
        p = {"id": 1, "pair": "EURUSD", "strategy": "trend", "side": "long", "units": 25000, "lots": 0.25,
             "entry": 1.1000, "stop": 1.0980, "target": 1.1040, "risk_usd": 50, "opened_at": "2026-12-21T08:00:00Z",
             "checked": "2026-12-21T08:00:00Z"}
        p.update(kw)
        self.state["positions"].append(p)
        return p

    def test_target_hit_books_profit_minus_commission(self):
        self._pos()
        b = bars(UTC(2026, 12, 21, 8, 0), 12, lambda i: 1.1000 + 0.0005 * i)
        out = fx.tick(self.state, self.rules, {"EURUSD": b}, {"events": []}, self.now)
        self.assertEqual(out["closed"][0]["reason"], "target")
        self.assertAlmostEqual(out["closed"][0]["pnl"], 100 - 1.25, places=2)
        self.assertAlmostEqual(self.state["balance"], 10098.75, places=2)

    def test_news_closes_and_blocks(self):
        self._pos()
        b = bars(UTC(2026, 12, 21, 8, 0), 12, lambda i: 1.1001)
        cal = {"events": [{"utc": "2026-12-21T09:03:00Z", "cur": "USD", "title": "CPI m/m", "impact": "High"}]}
        out = fx.tick(self.state, self.rules, {"EURUSD": b}, cal, self.now)
        self.assertTrue(out["closed"][0]["reason"].startswith("notizia"))
        self.assertIsNotNone(fx.news_near(cal, "USDJPY", self.now, 30, 30, ["High"]))
        self.assertIsNone(fx.news_near(cal, "EURGBP", self.now, 30, 30, ["High"]))

    def test_daily_brake_and_max_loss(self):
        self._pos(units=300000)        # 3 lots: a 15-pip drop is -450 $
        b = bars(UTC(2026, 12, 21, 8, 0), 6, lambda i: 1.0999 - 0.0001 * i)
        b[-1]["c"] = 1.0985
        out = fx.tick(self.state, self.rules, {"EURUSD": b}, {"events": []}, self.now)
        self.assertEqual(out["closed"][0]["reason"], "limite")
        self.assertEqual(self.state["status"], "attiva")
        self.assertTrue(self.state["days"]["2026-12-21"]["paused"])
        st = fx.new_state(self.rules, self.now)
        st["balance"] = 9050.0
        st["days"]["2026-12-21"] = {"start_balance": 9050.0, "pnl": 0, "trades": 0, "paused": False}
        st["positions"].append(dict(self.state["closed"][0], id=9, checked="2026-12-21T08:00:00Z"))
        fx.tick(st, self.rules, {"EURUSD": b}, {"events": []}, self.now)
        self.assertEqual(st["status"], "fallita")

    def test_end_of_day_flat(self):
        self._pos()
        b = bars(UTC(2026, 12, 21, 20, 0), 12, lambda i: 1.1005)
        out = fx.tick(self.state, self.rules, {"EURUSD": b}, {"events": []}, UTC(2026, 12, 21, 20, 40))
        self.assertEqual(out["closed"][0]["reason"], "fine giornata")


class Authorize(unittest.TestCase):
    """Like a manual MT5 account: a signal waits for Autorizza; one strategy per week."""

    def setUp(self):
        self.tmp, self.cwd = tempfile.mkdtemp(), os.getcwd()
        os.chdir(self.tmp)
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        day = UTC(2026, 12, 28, 0, 0)    # week 2: strategy B (london)
        asia = bars(day, 84, lambda i: 1.1000 + 0.0010 * math.sin(i / 5))
        brk = bars(day + datetime.timedelta(hours=7), 6, lambda i: 1.1015 + 0.0005 * i)
        for p in fx.DEFAULT_RULES["pairs"]:
            with open(os.path.join(self.data, p + ".json"), "w") as fh:
                fh.write(yahoo_json(asia + brk if p == "EURUSD" else bars(day, 90, lambda i: 1.3)))
        self.t0 = day + datetime.timedelta(hours=7, minutes=16)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.tmp)

    def test_week_plan(self):
        r = fx.load_rules("/nonexistent")
        self.assertEqual(fx.active_strategies(r, UTC(2026, 12, 23, 9)), ["trend"])
        self.assertEqual(fx.active_strategies(r, UTC(2026, 12, 28, 9)), ["london"])
        self.assertEqual(fx.active_strategies(r, UTC(2027, 1, 5, 9)), ["trend", "london"])

    def test_signal_waits_then_approve_opens(self):
        doc = fx.run_tick(self.t0, self.data)
        self.assertEqual(doc["result"]["opened"], [])
        o = doc["result"]["pending"][0]
        self.assertTrue(o["ticket"].startswith("BUY 0.") and "EURUSD" in o["ticket"])
        self.assertEqual(o["strategy"], "london")
        res = fx.authorize(o["id"], True, self.t0 + datetime.timedelta(minutes=2), self.data)
        self.assertEqual((res["result"]["pair"], res["result"]["side"]), ("EURUSD", "long"))
        with self.assertRaises(fx.FxError):        # one yes, one trade
            fx.authorize(o["id"], True, self.t0 + datetime.timedelta(minutes=3), self.data)
        st = fx.load_state(fx.load_rules(), self.t0)
        self.assertEqual([x["outcome"] for x in st["orders_log"]], ["autorizzato"])

    def test_reject_and_expiry(self):
        o = fx.run_tick(self.t0, self.data)["result"]["pending"][0]
        fx.authorize(o["id"], False, self.t0, self.data)
        st = fx.load_state(fx.load_rules(), self.t0)
        self.assertEqual((st["pending"], st["orders_log"][-1]["outcome"]), ([], "rifiutato"))
        # a fresh order left alone expires after 10 minutes and can't be authorized late
        st["seen_bars"] = {}
        with open(fx.STATE_PATH, "w") as fh:
            json.dump(st, fh)
        o = fx.run_tick(self.t0, self.data)["result"]["pending"][0]
        late = self.t0 + datetime.timedelta(minutes=11)
        with self.assertRaises(fx.FxError):
            fx.authorize(o["id"], True, late, self.data)

    def test_test_b_runs_beside_a_with_a_closer_target(self):
        doc = fx.run_tick(self.t0, self.data)
        a, b = doc["result"]["pending"][0], doc["b"]["result"]["pending"][0]
        self.assertEqual((a["pair"], a["side"]), (b["pair"], b["side"]))         # the same signal
        self.assertEqual(a["sl"], b["sl"])
        risk = a["price"] - a["sl"]
        self.assertGreater(a["tp"] - b["tp"], 0.5 * risk)                          # 2R against 1R
        self.assertAlmostEqual(abs(b["tp"] - b["price"]), abs(b["price"] - b["sl"]), delta=0.00025)
        rb = fx.load_rules(acct="b")
        self.assertEqual((rb["target_r"], rb["max_open"], rb["max_trades_per_day"]), (1, 3, 8))
        # B's yes opens only in B; A's order still waits
        pos = fx.authorize(b["id"], True, self.t0 + datetime.timedelta(minutes=1), self.data, "b")["result"]
        self.assertEqual(pos["target"], b["tp"] if abs(pos["entry"] - b["price"]) < 1e-9 else pos["target"])
        sa, sb = fx.load_state(fx.load_rules(), self.t0), fx.load_state(rb, self.t0)
        self.assertEqual((len(sa["positions"]), len(sa["pending"])), (0, 1))
        self.assertEqual((len(sb["positions"]), sum(d["trades"] for d in sb["days"].values())), (1, 1), sb["days"])
        self.assertTrue(os.path.exists("trader/state/forex-b.json"))
        with self.assertRaises(fx.FxError):          # an id of B is not an order of A
            fx.authorize(b["id"] + 50, True, self.t0, self.data, "a")
        # trader/forex-b.json changes Test B only
        with open(fx.ACCOUNTS["b"]["rules"], "w") as fh:
            json.dump({"target_r": 1.5}, fh)
        self.assertEqual((fx.load_rules(acct="b")["target_r"], fx.load_rules()["target_r"]), (1.5, 2))

    def test_each_test_notifies_with_its_name(self):
        import scheduler
        sent = []
        old = scheduler.notify
        scheduler.notify = lambda title, body, **kw: sent.append((title, kw.get("url"), kw.get("tag")))
        try:
            scheduler.handle("forex", json.dumps(fx.run_tick(self.t0, self.data)), self.t0)
        finally:
            scheduler.notify = old
        self.assertEqual([t[0].split(" · ")[0] for t in sent], ["Test A", "Test B"])
        self.assertEqual([t[1] for t in sent], ["/forex", "/forex#b"])
        self.assertNotEqual(sent[0][2], sent[1][2])

    def test_dashboard_shows_both_tests_and_compares_them(self):
        import server
        fx.run_tick(self.t0, self.data)
        st = fx.load_state(fx.load_rules(acct="b"), self.t0)
        st["closed"] = [{"pnl": p, "risk_usd": 50.0, "strategy": "london", "pair": "EURUSD", "reason": "stop", "target": 1.2,
                         "entry": 1.1, "opened_at": "2026-12-21T08:00:00Z", "closed_at": "2026-12-21T09:00:00Z"} for p in (50.0, -50.0, 50.0)]
        st["balance"] = 10050.0
        with open(fx.state_path("b"), "w") as fh:
            json.dump(st, fh)
        a, b = server.forex_state(self.t0), server.forex_state(self.t0, "b")
        self.assertEqual((a["label"], b["label"], a["compare"]["target_r"], b["compare"]["target_r"]),
                         ("Test A", "Test B", 2, 1))
        c = b["compare"]
        self.assertEqual((c["trades"], c["win_rate"], c["avg_r"], c["pnl"]), (3, 67, 0.33, 50.0))

    def test_trend_week_ignores_strategy_b(self):
        os.makedirs("trader", exist_ok=True)
        with open(fx.RULES_PATH, "w") as fh:
            json.dump({"schedule": [{"from": "2026-12-28", "to": "2027-01-03", "strategies": ["trend"]}]}, fh)
        doc = fx.run_tick(self.t0, self.data)
        self.assertEqual(doc["result"]["pending"], [])
        st = fx.load_state(fx.load_rules(), self.t0)
        self.assertEqual(st["signals"]["EURUSD"]["london"]["status"], "non usata questa settimana")


def ff_calendar(*events):
    """ForexFactory-shaped calendar: (UTC time, currency, impact)."""
    return json.dumps([{"date": t.strftime("%Y-%m-%dT%H:%M:%S+00:00"), "country": c, "title": "Evento " + c,
                        "impact": imp, "forecast": "", "previous": ""} for t, c, imp in events])


class MavenSignal(unittest.TestCase):
    """Test C's strategy: the 1-hour and 15-minute trends agree and the last bar is a clean pullback."""

    def build(self, slope60=0.0010):
        t = UTC(2026, 12, 21, 0, 0)
        b60 = bars(t, 60, lambda i: 1.10 + slope60 * i, step=60)
        b15 = bars(t, 69, lambda i: 1.10 + 0.0004 * i, step=15)
        e = fx.ema([b["c"] for b in b15], 20)[-1]
        c = e + 0.0003
        b15.append({"t": b15[-1]["t"] + datetime.timedelta(minutes=15), "o": e + 0.0001, "h": c + 0.00005,
                    "l": e - 0.0003, "c": c})
        return b15, b60

    def test_clean_pullback_in_an_uptrend_is_a_signal_with_a_1r_plan(self):
        b15, b60 = self.build()
        rules = fx.load_rules("/nonexistent", acct="c")
        sig = fx.signal_maven("EURUSD", b15, b60, rules)
        self.assertEqual((sig["status"], sig["side"]), ("segnale", "long"), sig)
        self.assertAlmostEqual(sig["stop_dist"] / fx.pip("EURUSD"), 1.2 * sig["atr_pips"], delta=0.2)

    def test_no_signal_when_the_hour_disagrees_or_the_spread_is_too_wide(self):
        b15, b60 = self.build(slope60=-0.0010)
        rules = fx.load_rules("/nonexistent", acct="c")
        self.assertEqual(fx.signal_maven("EURUSD", b15, b60, rules)["status"], "in attesa")
        b15, b60 = self.build()
        wide = dict(rules, spread_pips={"default": 5})
        self.assertIn("spread", fx.signal_maven("EURUSD", b15, b60, wide)["status"])
        self.assertEqual(fx.signal_maven("EURUSD", b15[:40], b60, rules)["status"], "dati insufficienti")


class MavenAccount(unittest.TestCase):
    """Test C: a 5,000 $ paper account with Maven's limits; every signal is taken in the paper account and
    told to Rocco, who places it by hand; closed by itself after 90 minutes."""

    def setUp(self):
        self.tmp, self.cwd = tempfile.mkdtemp(), os.getcwd()
        os.chdir(self.tmp)
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        day = UTC(2026, 12, 22, 0, 0)
        for p in fx.DEFAULT_RULES["pairs"]:
            with open(os.path.join(self.data, p + ".json"), "w") as fh:
                fh.write(yahoo_json(bars(day, 100, lambda i: 1.1000)))
        self.t0 = day + datetime.timedelta(hours=8, minutes=5)          # 09:05 Rome
        self.calendar(self.t0 + datetime.timedelta(days=2))
        self.old = fx.signal_maven
        fx.signal_maven = lambda pair, b15, b60, rules: (
            {"status": "segnale", "side": "long", "stop_dist": 0.0010, "bar": "b1"} if pair == "EURUSD"
            else {"status": "in attesa"})

    def calendar(self, when, cur="USD"):
        with open(os.path.join(self.data, "calendar.json"), "w") as fh:
            fh.write(ff_calendar((when, cur, "High")))

    def tearDown(self):
        fx.signal_maven = self.old
        os.chdir(self.cwd)
        shutil.rmtree(self.tmp)

    def test_signal_opens_in_paper_with_25_dollars_and_a_90_minute_limit(self):
        doc = fx.run_tick(self.t0, self.data)
        self.assertEqual(doc["result"]["opened"] + doc["b"]["result"]["opened"], [])     # A and B untouched
        p = doc["c"]["result"]["opened"][0]
        self.assertEqual((p["pair"], p["side"], p["strategy"], p["risk_usd"]), ("EURUSD", "long", "maven", 12.5))
        self.assertAlmostEqual(p["target"] - p["entry"], p["entry"] - p["stop"], places=5)    # 1R
        self.assertEqual((p["close_by"], p["valid_until"]), ("2026-12-22T09:35:00Z", "2026-12-22T08:15:00Z"))
        self.assertEqual(p["lots"], 0.11)       # 12.50 $ / (10 + 0.8 pips spread) on EURUSD
        self.assertEqual((doc["c"]["summary"]["max_loss_floor"], doc["c"]["summary"]["daily_floor"]), (4850.0, 4900.0))
        self.assertIsNone(doc["c"]["summary"]["target_usd"])            # Instant: no profit target
        later = self.t0 + datetime.timedelta(minutes=91)
        doc = fx.run_tick(later, self.data)
        self.assertEqual([c["reason"] for c in doc["c"]["result"]["closed"]], ["tempo massimo (90 min)"])
        self.assertEqual(doc["c"]["result"]["opened"], [])       # the same bar never signals twice

    def test_no_signal_with_news_before_the_time_stop_ends_or_without_a_calendar(self):
        self.calendar(self.t0 + datetime.timedelta(minutes=100))  # A would still trade (30 min window), C must not
        doc = fx.run_tick(self.t0, self.data)
        self.assertEqual(doc["c"]["result"]["opened"], [])
        st = fx.load_state(fx.load_rules(acct="c"), self.t0)
        self.assertTrue(st["signals"]["EURUSD"]["maven"]["status"].startswith("bloccato dalla notizia"))
        os.remove(os.path.join(self.data, "calendar.json"))
        os.remove(fx.state_path("a"))
        os.remove(fx.state_path("c"))
        fx.run_tick(self.t0, self.data)
        st = fx.load_state(fx.load_rules(acct="c"), self.t0)
        self.assertIn("calendario", st["signals"]["EURUSD"]["maven"]["status"])

    def test_instant_rules_and_no_signal_near_the_limits_or_over_1_percent_open_risk(self):
        rules = fx.load_rules(acct="c")
        self.assertEqual((rules["max_trades_per_day"], rules["account_size"], rules["target_r"], rules["daily_loss_pct"],
                          rules["max_loss_pct"]), (3, 5000, 1, 2, 3))
        st = fx.new_state(rules, self.t0)
        self.assertIsNone(fx.entry_block(st, rules, "EURUSD", self.t0))
        st["balance"] = 4870.0                       # 20 $ above the 4,850 floor: less than 2 trades of 12.50 $
        self.assertIn("dai limiti Maven", fx.entry_block(st, rules, "EURUSD", self.t0))
        st = fx.new_state(rules, self.t0)
        st["positions"] = [{"pair": "GBPUSD", "risk_usd": 40.0, "side": "long", "units": 1000, "entry": 1.3}]
        self.assertIn("rischio aperto", fx.entry_block(st, rules, "EURUSD", self.t0, last={"GBPUSD": 1.3}))
        st = fx.new_state(rules, self.t0)
        st["balance"], st["days"] = 5100.0, {"2026-12-21": {"pnl": 60.0}, "2026-12-22": {"pnl": 40.0}}
        self.assertEqual(fx.consistency(st, rules), {"best_day": 60.0, "share": 60, "ok": False})

    def test_maven_limits_trailing_max_loss_and_daily_loss_reset_at_utc_midnight(self):
        rules = fx.load_rules(acct="c")
        st = fx.new_state(rules, self.t0)
        st["balance"] = 5200.0
        self.assertEqual(fx._check_limits(st, rules, {}, self.t0), (None, None))
        self.assertEqual(fx.max_loss_floor(st, rules), 5050.0)     # follows the best equity seen
        st["balance"] = 5050.0
        self.assertEqual(fx._check_limits(st, rules, {}, self.t0 + datetime.timedelta(days=1))[0], "fallita")
        st = fx.new_state(rules, self.t0)
        self.assertEqual(fx.daily_floor(st, rules, self.t0, 5000.0), 4900.0)
        st["balance"] = 4900.0
        self.assertIn("giornaliera", fx._check_limits(st, rules, {}, self.t0)[1])
        nxt = UTC(2026, 12, 23, 0, 1)                                   # 01:01 Rome, a new UTC day
        self.assertEqual(fx.daily_floor(st, rules, nxt, 4900.0), 4802.0)

    def test_notifications_say_everything_to_place_it_by_hand(self):
        import scheduler
        sent = []
        old = scheduler.notify
        scheduler.notify = lambda title, body, **kw: sent.append((title, body, kw.get("url")))
        try:
            scheduler.handle("forex", json.dumps(fx.run_tick(self.t0, self.data)), self.t0)
            scheduler.handle("forex", json.dumps(fx.run_tick(self.t0 + datetime.timedelta(minutes=91), self.data)),
                             self.t0)
        finally:
            scheduler.notify = old
        c = [x for x in sent if x[0].startswith("Test C")]
        self.assertEqual([x[0] for x in c], ["Test C · SEGNALE BUY EURUSD", "Test C · CHIUDI ORA EURUSD"])
        body = c[0][1]
        for part in ("SL 1.", "TP 1.", "0,11 lotti", "rischio 12,50 $", "Valido fino alle 09:15", "entro le 10:35",
                     "Margine: 149 $ dal limite massimo, 99 $ dal limite di oggi", "Nessun segnale è garantito"):
            self.assertIn(part, body)
        self.assertEqual(c[0][2], "/forex#c")


class PracticeTrade(unittest.TestCase):
    """A practice order works at any hour the forex market is open and never counts in the results."""

    def setUp(self):
        self.tmp, self.cwd = tempfile.mkdtemp(), os.getcwd()
        os.chdir(self.tmp)
        self.data = os.path.join(self.tmp, "data")
        os.makedirs(self.data)
        self.t0 = UTC(2026, 12, 20, 23, 20)        # Sunday 00:20 Rome... Monday: forex open, entries closed
        for p in fx.DEFAULT_RULES["pairs"]:
            with open(os.path.join(self.data, p + ".json"), "w") as fh:
                fh.write(yahoo_json(bars(UTC(2026, 12, 20, 18, 0), 70, lambda i: 1.1700 + 0.00001 * i)))

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.tmp)

    def test_practice_order_authorize_autoclose_and_not_counted(self):
        o = fx.make_test_order(self.t0, self.data, notify=False)
        self.assertEqual((o["strategy"], o["test"], o["risk_usd"]), ("prova", True, 10.0))
        pos = fx.authorize(o["id"], True, self.t0 + datetime.timedelta(minutes=1), self.data)["result"]
        self.assertTrue(pos["test"])
        st = fx.load_state(fx.load_rules(), self.t0)
        self.assertEqual(st["days"].get("2026-12-21", {}).get("trades", 0), 0)
        later = self.t0 + datetime.timedelta(minutes=6)       # a tick after 3 minutes closes it
        doc = fx.run_tick(later, self.data)
        self.assertEqual([c["reason"] for c in doc["result"]["closed"]], ["prova finita"])
        st = fx.load_state(fx.load_rules(), later)
        self.assertEqual((st["balance"], st["closed"], st["positions"], len(st["tests"])), (10000.0, [], [], 1))
        self.assertEqual(doc["summary"]["trades"], 0)
        self.assertEqual(doc["summary"]["profit"], 0.0)

    def test_closed_market_and_double_test_refused(self):
        with self.assertRaises(fx.FxError):
            fx.make_test_order(UTC(2026, 12, 26, 12), self.data, notify=False)    # Saturday
        fx.make_test_order(self.t0, self.data, notify=False)
        with self.assertRaises(fx.FxError):
            fx.make_test_order(self.t0, self.data, notify=False)


class Diary(unittest.TestCase):
    def test_context_excursions_and_report(self):
        rules = fx.load_rules("/nonexistent")
        now = UTC(2026, 12, 21, 9, 0)                          # 10:00 Rome
        state = fx.new_state(rules, now)
        cal = {"events": [{"utc": "2026-12-21T12:30:00Z", "cur": "USD", "title": "CPI m/m", "impact": "High"}]}
        sig = {"status": "segnale", "side": "long", "stop_dist": 0.0020, "trend": "rialzo", "atr_pips": 12.0}
        ctx = fx.build_context(sig, "EURUSD", cal, now, rules)
        self.assertEqual((ctx["rome_time"], ctx["trend"], ctx["next_news"], ctx["next_news_min"]),
                         ("10:00", "rialzo", "USD CPI m/m", 210))
        self.assertNotIn("stop_dist", ctx)
        pos = fx.enter(state, rules, "EURUSD", "trend", sig, 1.1000, now, context=ctx)
        # goes 15 pips in favour, then back through the stop
        b = [{"t": now + datetime.timedelta(minutes=5), "o": 1.1008, "h": 1.1025, "l": 1.1008, "c": 1.1020},
             {"t": now + datetime.timedelta(minutes=10), "o": 1.1020, "h": 1.1020, "l": 1.0970, "c": 1.0975}]
        closed = fx.manage(state, rules, {"EURUSD": b}, {"events": []}, now + datetime.timedelta(minutes=12))
        t = closed[0]
        self.assertEqual((t["reason"], t["context"]["trend"]), ("stop", "rialzo"))
        self.assertGreaterEqual(t["mfe_pips"], 14)
        self.assertGreaterEqual(t["mae_pips"], 20)
        rep = fx.diary(state, rules)
        self.assertEqual((rep["trades"], rep["by_strategy"]["trend"]["trades"], rep["by_pair"]["EURUSD"]["wins"]), (1, 1, 0))
        self.assertEqual(rep["by_hour"]["10:00"]["trades"], 1)
        self.assertIn("troppo poche", rep["caveat"])
        self.assertEqual(rep["stops"], {"count": 1, "after_half_way_to_target": 1})
        text = fx.format_diary(rep)
        self.assertIn("Diario forex simulato: 1 operazioni chiuse", text)
        self.assertIn("EURUSD", text)

    def test_empty_report_does_not_crash(self):
        rules = fx.load_rules("/nonexistent")
        text = fx.format_diary(fx.diary(fx.new_state(rules, UTC(2026, 12, 21)), rules))
        self.assertIn("0 operazioni", text)


class ChartData(unittest.TestCase):
    def test_chart_bars_validates_symbols_and_reads_bars(self):
        import server
        tmp = tempfile.mkdtemp()
        try:
            with open(os.path.join(tmp, "EURUSD.json"), "w") as fh:
                fh.write(yahoo_json(bars(UTC(2026, 12, 21, 8, 0), 12, lambda i: 1.1 + 0.0001 * i)))
            with open(os.path.join(tmp, "TSLA.json"), "w") as fh:
                fh.write(yahoo_json(bars(UTC(2026, 12, 21, 14, 30), 5, lambda i: 300 + i)))
            os.environ["DASH_OFFLINE_CHART"] = tmp
            fxdoc = server.chart_bars("fx", "EURUSD")
            self.assertEqual((len(fxdoc["bars"]), fxdoc["bars"][0]["t"]), (12, "2026-12-21T08:00:00Z"))
            self.assertAlmostEqual(fxdoc["last"], 1.1011)
            self.assertEqual(server.chart_bars("stock", "TSLA")["last"], 304)
            for bad in (("fx", "XXXYYY"), ("stock", "<script>"), ("stock", "A" * 20), ("crypto", "BTC")):
                with self.assertRaises(ValueError):
                    server.chart_bars(*bad)
        finally:
            os.environ.pop("DASH_OFFLINE_CHART", None)
            server._chart_cache.clear()
            shutil.rmtree(tmp)


class LiveQuotes(unittest.TestCase):
    def test_live_prices_and_open_profit(self):
        import server
        tmp = tempfile.mkdtemp()
        try:
            for pair, px in (("EURUSD", 1.1), ("GBPUSD", 1.27), ("USDJPY", 150.0), ("AUDUSD", 0.65), ("USDCAD", 1.35)):
                with open(os.path.join(tmp, pair + ".json"), "w") as fh:
                    json.dump({"chart": {"result": [{"meta": {"regularMarketPrice": px}}]}}, fh)
            os.environ["DASH_OFFLINE_QUOTES_FX"] = tmp
            server._quote_cache.update(t=0, doc=None)
            doc = server.fx_quotes(UTC(2026, 12, 21, 9, 0))
            self.assertEqual(doc["prices"]["EURUSD"], 1.1)
            self.assertEqual(doc["errors"], {})
            os.remove(os.path.join(tmp, "USDJPY.json"))
            server._quote_cache.update(t=0, doc=None)
            doc = server.fx_quotes(UTC(2026, 12, 21, 9, 0))
            self.assertIn("USDJPY", doc["errors"])
            self.assertIn("GBPUSD", doc["prices"])
        finally:
            os.environ.pop("DASH_OFFLINE_QUOTES_FX", None)
            server._quote_cache.update(t=0, doc=None)
            shutil.rmtree(tmp)


class MissedTrades(unittest.TestCase):
    def order(self, side="long"):
        # entry 1.1000 + 1 pip spread; stop 20 pips away, target 40
        return {"pair": "EURUSD", "side": side, "price": 1.1000, "lots": 0.25, "created": "2026-12-21T12:00:00Z",
                "sl": 1.0979 if side == "long" else 1.1021, "tp": 1.1041 if side == "long" else 1.0959}

    def test_what_would_have_happened(self):
        rules = fx.load_rules("/nonexistent")
        up = bars(UTC(2026, 12, 21, 12, 0), 12, lambda i: 1.1000 + 0.0005 * i)
        w = fx.whatif(self.order(), up, rules, UTC(2026, 12, 21, 13))
        self.assertEqual(w["result"], "target")
        self.assertGreater(w["pnl"], 0)
        w = fx.whatif(self.order("short"), up, rules, UTC(2026, 12, 21, 13))
        self.assertEqual(w["result"], "stop")
        self.assertLess(w["pnl"], 0)
        flat = bars(UTC(2026, 12, 21, 12, 0), 3, lambda i: 1.1000)
        self.assertEqual(fx.whatif(self.order(), flat, rules, UTC(2026, 12, 21, 12, 20))["result"], "ancora aperta")
        self.assertIsNone(fx.whatif(self.order(), [], rules, UTC(2026, 12, 21, 12, 20)))


class PushLog(unittest.TestCase):
    def test_every_push_is_written_down(self):
        import push
        old = os.getcwd()
        tmp = tempfile.mkdtemp()
        try:
            os.chdir(tmp)
            os.makedirs("trader/state")
            push._log("prova", "forex", 1, [])
            with open("trader/state/pushlog.json") as fh:
                rows = json.load(fh)["log"]
            self.assertEqual((rows[0]["title"], rows[0]["app"], rows[0]["sent"]), ("prova", "forex", 1))
        finally:
            os.chdir(old)
            shutil.rmtree(tmp)


class ForexHtml(unittest.TestCase):
    def test_forex_page_carries_its_own_manifest_in_the_html(self):
        import server
        with open(os.path.join(server.STATIC, "index.html"), "rb") as fh:
            page = fh.read()
        fxp = server.as_forex(page)
        self.assertIn(b'href="/forex.webmanifest"', fxp)
        self.assertNotIn(b'href="/manifest.webmanifest"', fxp)
        self.assertIn(b"<title>Forex</title>", fxp)
        self.assertIn(b'content="Forex"', fxp)
        self.assertIn(b'href="/icon-forex-192.png"', fxp)
        self.assertIn(b'href="/manifest.webmanifest"', page)      # the stock page is untouched
        with open(os.path.join(server.STATIC, "login.html"), "rb") as fh:
            login = server.as_forex(fh.read(), login=True)
        self.assertIn(b'href="/forex.webmanifest"', login)
        self.assertIn("Forex \u00b7 Accesso".encode(), login)
        with self.assertRaises(ValueError):
            server.as_forex(b"<html></html>")


class SeparateApp(unittest.TestCase):
    def test_push_goes_only_to_the_matching_app(self):
        import push
        from unittest import mock
        calls = []
        keys = {"p256dh": "k", "auth": "a"}
        subs = [{"endpoint": "https://push.example/old", "keys": keys},          # saved before the split
                {"endpoint": "https://push.example/stock", "keys": keys, "app": "azioni"},
                {"endpoint": "https://push.example/fx", "keys": keys, "app": "forex"}]

        class R:
            def read(self):
                return b""
        tmp, cwd = tempfile.mkdtemp(), os.getcwd()
        os.chdir(tmp)
        try:
            push.common.write_json(push.SUBS_PATH, {"subs": subs})
            with mock.patch.object(push, "available", lambda: True), \
                    mock.patch.object(push, "encrypt", lambda k, p: b"x"), \
                    mock.patch.object(push, "_vapid_header", lambda ep: "v"), \
                    mock.patch.object(push.urllib.request, "urlopen",
                                      lambda req, timeout=15: calls.append(req.full_url) or R()):
                push.send("t", "b", app="forex")
                self.assertEqual(calls, ["https://push.example/fx"])
                calls.clear()
                push.send("t", "b")          # stocks: also the subscription saved before the split
                self.assertEqual(sorted(calls), ["https://push.example/old", "https://push.example/stock"])
            self.assertEqual(len(push.subscriptions()), 3)
        finally:
            os.chdir(cwd)
            shutil.rmtree(tmp)

    def test_forex_app_files_are_served_and_notifications_open_it(self):
        import server
        for path in ("/forex.webmanifest", "/icon-forex.svg", "/icon-forex-192.png", "/icon-forex-512.png"):
            name = server.PUBLIC[path][0]
            self.assertTrue(os.path.exists(os.path.join(server.STATIC, name)), name)
        self.assertIn("/forex", server.PAGES)
        with open(os.path.join(server.STATIC, "forex.webmanifest")) as fh:
            m = json.load(fh)
        self.assertEqual((m["start_url"], m["scope"], m["short_name"]), ("/forex", "/", "Forex"))
        with open(os.path.join(ROOT, "dashboard", "scheduler.py")) as fh:
            self.assertNotIn("/#forex", fh.read())


class Offline(unittest.TestCase):
    def test_cli_tick_offline_opens_by_itself(self):
        tmp = tempfile.mkdtemp()
        cwd = os.getcwd()
        try:
            data = os.path.join(tmp, "data")
            os.makedirs(data)
            day = UTC(2026, 12, 21, 0, 0)
            asia = bars(day, 84, lambda i: 1.1000 + 0.0010 * math.sin(i / 5))
            brk = bars(day + datetime.timedelta(hours=7), 6, lambda i: 1.1015 + 0.0005 * i)
            for p in fx.DEFAULT_RULES["pairs"]:
                with open(os.path.join(data, p + ".json"), "w") as fh:
                    fh.write(yahoo_json(asia + brk if p == "EURUSD" else bars(day, 90, lambda i: 1.3)))
            with open(os.path.join(data, "calendar.json"), "w") as fh:
                json.dump([{"title": "CPI y/y", "country": "GBP", "date": "2026-12-21T04:00:00-05:00",
                            "impact": "High", "forecast": "2.1%", "previous": "2.0%"}], fh)
            os.chdir(tmp)
            os.makedirs("trader")
            with open(fx.RULES_PATH, "w") as fh:   # automatic entries, both strategies
                json.dump({"confirm": False, "schedule": []}, fh)
            doc = fx.run_tick(day + datetime.timedelta(hours=7, minutes=16), data)
            opened = doc["result"]["opened"]
            self.assertEqual([(o["pair"], o["strategy"], o["side"]) for o in opened], [("EURUSD", "london", "long")])
            self.assertLessEqual(abs(fx.pnl_usd("EURUSD", "long", opened[0]["units"], opened[0]["entry"],
                                                opened[0]["stop"])), 50.0)
            self.assertTrue(os.path.exists(fx.STATE_PATH) and os.path.exists(fx.RULES_PATH))
            with open(fx.STATE_PATH) as fh:
                self.assertEqual(json.load(fh)["calendar"]["events"][0]["utc"], "2026-12-21T09:00:00Z")
            # the same bar never opens twice
            again = fx.run_tick(day + datetime.timedelta(hours=7, minutes=21), data)
            self.assertEqual(again["result"]["opened"], [])
            fx.set_enabled(False)
            self.assertFalse(fx.load_rules()["enabled"])
            sat = fx.run_tick(UTC(2026, 12, 26, 12), data)   # Saturday: what is still open is closed
            self.assertEqual([c["reason"] for c in sat["result"]["closed"]], ["fine giornata"])
            self.assertEqual(fx.run_tick(UTC(2026, 12, 26, 12, 5), data)["market"], "chiuso")
        finally:
            os.chdir(cwd)
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
