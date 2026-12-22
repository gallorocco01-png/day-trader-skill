"""The trader-fx-* skills: same engine as the Forex app, offline, on made-up prices."""

import contextlib
import datetime
import io
import json
import os
import random
import sys
import tempfile
import unittest

from _load import ROOT

sys.path.insert(0, os.path.join(ROOT, "dashboard"))
import common  # noqa: E402
import forexsim as fx  # noqa: E402
import fxkit as kit  # noqa: E402

UTC, MIN = datetime.datetime, datetime.timedelta(minutes=1)
SCRIPTS = {"scanner": "fxscan", "news": "fxnews", "entry": "fxentry", "exit": "fxexit", "timemachine": "fxtime",
           "risk": "fxrisk", "budget": "fxsize", "broker": "fxbroker", "alerts": "fxalerts", "analyst": "fxmacro",
           "cot": "fxcot"}
M = {k: common.load("trader-fx-" + k, v + ".py") for k, v in SCRIPTS.items()}
NOW = UTC(2026, 12, 15, 9, 0)          # Tuesday, 10:00 Rome


def yahoo(bs):
    ts = [int(b["t"].replace(tzinfo=datetime.timezone.utc).timestamp()) for b in bs]
    q = {k: [b[k[0]] for b in bs] for k in ("open", "high", "low", "close")}
    return json.dumps({"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [q]}}]}})


def walk(start, end, price, seed, vol=0.00015, step=5):
    rng, out, t = random.Random(seed), [], start
    while t <= end:
        if fx.fx_open(t):
            o, c = price, price * (1 + rng.gauss(0, vol))
            out.append({"t": t, "o": o, "h": max(o, c) * (1 + vol / 4), "l": min(o, c) * (1 - vol / 4), "c": c})
            price = c
        t += step * MIN
    return out


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.getcwd()
        os.chdir(self.tmp.name)
        os.mkdir("data")
        self.calendar([("2027-01-10T14:00:00+00:00", "USD", "CPI m/m")])
        self.r = kit.rules()

    def tearDown(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def calendar(self, evs):
        with open("data/calendar.json", "w") as fh:
            json.dump([{"title": t, "country": c, "date": d, "impact": "High", "forecast": "0.3%", "previous": "0.2%"}
                       for d, c, t in evs], fh)

    def prices(self, bs, pair="EURUSD", name="%s.json"):
        with open("data/" + name % pair, "w") as fh:
            fh.write(yahoo(bs))

    def flat(self, price=1.1000, end=NOW, pair="EURUSD", **last):
        """Quiet bars at one price; the last one can be given a high, low or close."""
        bs = []
        for i in range(400, -1, -1):
            t = end - 5 * i * MIN
            bs.append({"t": t, "o": price, "h": price + 0.0003, "l": price - 0.0003, "c": price})
        bs[-1].update(last)
        self.prices(bs, pair)
        return bs

    def run_(self, skill, *argv, now=NOW):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = M[skill].main([str(x) for x in argv] + ["--offline", "data", "--now", now.isoformat() + "Z"])
        return code, out.getvalue()

    def order(self, *exit_args, now=NOW):
        self.run_("exit", "plan", "--write", *(exit_args or (
            "--pair", "EURUSD", "--side", "long", "--stop", "pips:20")), now=now)
        self.run_("budget", "--write", now=now)
        return common.read_json(kit.ORDER)


class Kit(Case):
    def test_pairs_and_clock(self):
        self.assertEqual(kit.pair("eur/usd"), "EURUSD")
        self.assertEqual(kit.pair("USDJPY"), "USDJPY")
        for bad in ("USDEUR", "EURGBP", "TSLA"):
            with self.assertRaises(kit.FxError):
                kit.pair(bad)
        for t in (UTC(2026, 12, 15, 9), UTC(2026, 7, 1, 9)):
            self.assertEqual(kit.rome_to_utc(fx.rome(t)), t)
        self.assertEqual(kit.parse_now("2026-12-15 10:00"), NOW)

    def test_plan_is_what_forexsim_would_open(self):
        for p, sd, price, dist in (("EURUSD", "long", 1.1, 0.002), ("USDJPY", "short", 150.0, 0.2)):
            st = fx.new_state(self.r, NOW)
            pos = fx.enter(st, self.r, p, "trend", {"side": sd, "stop_dist": dist}, price, NOW)
            pl = kit.plan(p, sd, price, self.r, stop_dist=dist)
            self.assertEqual([pos[k] for k in ("entry", "stop", "target")], [pl[k] for k in ("entry", "stop", "target")])

    def test_old_price_and_closed_market_are_refused(self):
        bs = self.flat()
        with self.assertRaisesRegex(kit.FxError, "troppo vecchio"):
            kit.last_price("EURUSD", bs, NOW + 40 * MIN)
        with self.assertRaisesRegex(kit.FxError, "chiuso"):
            kit.last_price("EURUSD", bs, UTC(2026, 12, 19, 12))


class ExitAndSize(Case):
    def test_short_plan_and_refusals(self):
        self.flat()
        base = ("plan", "--pair", "EURUSD", "--side", "short", "--json")
        pl = json.loads(self.run_("exit", *base, "--stop", "pips:15", "--target", "1.5R")[1])
        self.assertTrue(pl["target"] < pl["entry"] < pl["stop"])
        self.assertAlmostEqual(pl["target_pips"] / pl["stop_pips"], 1.5, 1)
        for bad in (("--stop", "price:1.09"), ("--stop", "pips:1"), ("--stop", "pips:nan"),
                    ("--stop", "pips:15", "--target", "price:1.2")):
            with self.assertRaises(kit.FxError, msg=bad):
                self.run_("exit", *base, *bad)
        with self.assertRaisesRegex(kit.FxError, "resta fuori"):
            self.run_("exit", *base, "--stop", "pips:15", now=UTC(2026, 12, 15, 21))

    def test_loss_never_over_the_limit_on_any_pair(self):
        for p, price in (("EURUSD", 1.17), ("USDJPY", 155.2), ("USDCAD", 1.38), ("AUDUSD", 0.66)):
            for sd in ("long", "short"):
                pl = kit.plan(p, sd, price, self.r, stop_dist=17 * fx.pip(p))
                pl["created"] = common.iso_z(NOW)
                o = M["budget"].size(pl, self.r, 10000, 50)
                loss = kit.loss_at(p, sd, o["units"], o["entry"], o["stop"], self.r)
                self.assertTrue(40 < loss <= 50, (p, sd, loss))

    def test_margin_and_max_lots_can_decide(self):
        pl = kit.plan("EURUSD", "long", 1.1, self.r, stop_dist=0.0005)
        pl["created"] = common.iso_z(NOW)
        self.assertEqual(M["budget"].size(pl, self.r, 1000, 100)["bound_by"], "margine")
        o = M["budget"].size(pl, dict(self.r, max_lots=0.05), 10000, 50)
        self.assertEqual((o["bound_by"], o["lots"]), ("lotti massimi", 0.05))
        with self.assertRaisesRegex(kit.FxError, "0.01 lotti"):
            M["budget"].size(pl, self.r, 10000, 0.1)


class RiskAndBroker(Case):
    def test_whole_chain_long_then_target(self):
        self.flat()
        o = self.order()
        self.assertIn("NON PRONTO", self.run_("broker", "show")[1])
        with self.assertRaisesRegex(kit.FxError, "non ha controllato"):
            self.run_("broker", "approve", "--reply", "sì")
        self.assertEqual(self.run_("risk")[0], 0)
        self.assertIn("PRONTO: serve", self.run_("broker", "show")[1])
        for no in ("ok", "sì?", "sì ma aspetta", "no", "", "si GBPUSD", "sì vendi", "sì 5 lotti"):
            with self.assertRaisesRegex(kit.FxError, "sì chiaro", msg=no):
                self.run_("broker", "approve", "--reply", no)
        self.assertIn("SIMULATA", self.run_("broker", "approve", "--reply", "Sì, compra EURUSD")[1])
        pos = common.read_json(kit.ACCOUNT)["positions"][0]
        self.assertEqual((pos["units"], pos["stop"], pos["target"]), (o["units"], o["stop"], o["target"]))
        with self.assertRaisesRegex(kit.FxError, "già stato aperto"):
            self.run_("broker", "approve", "--reply", "sì")
        later = NOW + 60 * MIN
        self.flat(end=later, h=1.1100)
        out = self.run_("broker", "update", now=later)[1]
        self.assertIn("(target)", out)
        st = common.read_json(kit.ACCOUNT)
        self.assertAlmostEqual(st["balance"], 10000 + o["gain_usd"], 1)
        self.assertFalse(os.path.exists("trader/state/forex.json"), "the app's account must not be touched")
        self.assertFalse(os.path.exists("trader/forex.json"))

    def test_tampered_order_is_blocked(self):
        self.flat()
        o = self.order()
        common.write_json(kit.ORDER, dict(o, units=o["units"] * 10))
        self.assertEqual(self.run_("risk")[0], 2)
        reasons = " ".join(common.read_json(kit.RISK)["reasons"])
        self.assertIn("modificato", reasons)
        self.assertIn("massimo 50.00", reasons)

    def test_news_missing_calendar_and_old_plan_block(self):
        self.flat()
        self.order()
        self.calendar([("2026-12-15T09:20:00+00:00", "EUR", "Main Refinancing Rate")])
        self.assertEqual(self.run_("risk")[0], 2)
        self.assertIn("Main Refinancing", " ".join(common.read_json(kit.RISK)["reasons"]))
        self.calendar([])
        self.run_("risk")
        self.assertIn("calendario", " ".join(common.read_json(kit.RISK)["reasons"]))
        self.calendar([("2027-01-10T14:00:00+00:00", "USD", "CPI m/m")])
        self.run_("risk", now=NOW + 11 * MIN)
        self.assertIn("11 minuti fa", " ".join(common.read_json(kit.RISK)["reasons"]))

    def test_same_dollar_bet(self):
        self.flat()
        o = self.order()
        st = fx.new_state(self.r, NOW)
        cal = {"ok": True, "events": []}
        pos = {"id": 1, "pair": "GBPUSD", "side": "long", "units": 20000, "entry": 1.3, "risk_usd": 45}
        st["positions"] = [pos]
        bad, warn = M["risk"].check(o, st, self.r, cal, NOW)
        self.assertEqual(bad, [])
        self.assertIn("dollaro debole", warn[0])
        pos["risk_usd"] = 80
        self.assertIn("massimo 100.00", " ".join(M["risk"].check(o, st, self.r, cal, NOW)[0]))
        pos.update(pair="USDCAD")          # wins with a strong dollar: not the same bet
        self.assertEqual(M["risk"].check(o, st, self.r, cal, NOW), ([], []))

    def test_price_moved_away(self):
        self.flat()
        self.order()
        self.run_("risk")
        self.flat(c=1.1008, h=1.1008)
        with self.assertRaisesRegex(kit.FxError, "spostato troppo"):
            self.run_("broker", "approve", "--reply", "sì")

    def test_late_update_closes_when_it_should_have(self):
        self.flat()
        self.order()
        self.run_("risk")
        self.run_("broker", "approve", "--reply", "sì")
        nxt = UTC(2026, 12, 16, 9, 0)      # nobody looked until the next morning
        bs = self.flat(end=nxt)
        for b in bs:                       # after 21:30 Rome the price falls through the stop
            if b["t"] >= UTC(2026, 12, 15, 21):
                b.update(o=1.09, h=1.0903, l=1.0897, c=1.09)
        self.prices(bs)
        self.run_("broker", "update", now=nxt)
        c = common.read_json(kit.ACCOUNT)["closed"][0]
        self.assertEqual(c["reason"], "fine giornata")
        self.assertEqual(c["closed_at"], "2026-12-15T20:30:00Z")

    def test_news_closes_an_open_trade(self):
        self.flat()
        self.order()
        self.run_("risk")
        self.run_("broker", "approve", "--reply", "sì")
        self.calendar([("2026-12-15T10:00:00+00:00", "USD", "Non-Farm Employment Change")])
        later = NOW + 120 * MIN
        self.flat(end=later)
        self.run_("broker", "update", now=later)
        c = common.read_json(kit.ACCOUNT)["closed"][0]
        self.assertTrue(c["reason"].startswith("notizia"))
        self.assertEqual(c["closed_at"], "2026-12-15T09:55:00Z")


class ScanEntryNews(Case):
    def climb(self):
        """A steady climb whose last 15-minute bar dips to the 20 EMA and closes back above it."""
        bs, t = [], NOW - 5 * 360 * MIN
        while t < NOW - 15 * MIN:
            c = 1.1 + 0.00002 * len(bs)
            bs.append({"t": t, "o": c - 0.00002, "h": c + 0.0001, "l": c - 0.0001, "c": c})
            t += 5 * MIN
        e = fx.ema([b["c"] for b in fx.resample(bs)], 20)[-1]
        for o, l, c in ((e, e - 0.0004, e), (e, e, e + 0.0002), (e + 0.0002, e + 0.0001, e + 0.0008)):
            bs.append({"t": t, "o": o, "h": max(o, c) + 0.0001, "l": l, "c": c})
            t += 5 * MIN
        self.prices(bs)
        return bs

    def test_scan_entry_exit_agree_with_the_app(self):
        bs = self.climb()
        want = fx.signal_trend("EURUSD", fx.completed(fx.resample(bs), NOW))
        self.assertEqual((want["status"], want["side"]), ("segnale", "long"))
        code, out = self.run_("scanner", "now", "--pairs", "EURUSD", "GBPUSD", "--write")
        self.assertEqual(code, 0)
        self.assertIn("1 segnali", out)
        self.assertIn("Saltata GBPUSD", out)
        self.assertIn("COMPRA EURUSD", self.run_("entry", "watchlist")[1])
        pl = json.loads(self.run_("exit", "plan", "--json")[1])
        self.assertAlmostEqual(pl["stop_dist"], want["stop_dist"])
        self.assertEqual((pl["setup"], pl["target_r"]), ("trend", 2))

    def test_news_blocks_the_signal(self):
        self.climb()
        self.calendar([("2026-12-15T09:10:00+00:00", "USD", "CPI m/m"), ("2026-12-15T09:50:00+00:00", "EUR", "GDP")])
        out = self.run_("entry", "check", "EURUSD")[1]
        self.assertIn("bloccato dalla notizia", out)
        self.assertFalse(os.path.exists(kit.ENTRY))
        out = self.run_("news", "--pairs", "EURUSD", "USDJPY")[1]
        self.assertIn("EURUSD: BLOCCATA fino alle 15/12 11:20 per USD CPI m/m", out)   # the two blocks join
        self.assertIn("USDJPY: BLOCCATA fino alle 15/12 10:40", out)
        out = self.run_("news", "--pairs", "EURUSD", now=NOW - 60 * MIN)[1]
        self.assertIn("EURUSD: libera", out)

    def test_level(self):
        bs = self.flat(price=1.1)
        for b in bs[-4:-1]:
            b.update(c=1.1012, h=1.1013)
        self.prices(bs)
        out = self.run_("entry", "check", "EURUSD", "--level", "1.1010", "--side", "long")[1]
        self.assertIn("COMPRA EURUSD", out)
        out = self.run_("entry", "check", "EURUSD", "--level", "1.1030", "--side", "long")[1]
        self.assertIn("mancano 18.0 pip", out)

    def test_watch_stops_at_until(self):
        self.flat()
        clock = iter([NOW, NOW + MIN, NOW + 61 * MIN])
        a = M["entry"].argparse.Namespace(until="11:00", every=60, offline="data", level=None, setup="auto", side=None)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            M["entry"].watch("EURUSD", a, self.r, clock=lambda: next(clock), sleep=lambda s: None)
        self.assertIn("Fine: nessuna entrata", out.getvalue())

    def test_daily_setups_mirror_for_shorts(self):
        def day(i, c):
            return {"t": UTC(2026, 12, 14) - datetime.timedelta(days=i), "o": c, "h": c, "l": c, "c": c}
        self.prices([day(i, 1.1 + (0.02 if i == 0 else 0.001 * (i % 2))) for i in range(70, -1, -1)], "EURUSD", "%s-1d-180d.json")
        self.prices([day(i, 1.3 - (0.02 if i == 0 else 0.001 * (i % 2))) for i in range(70, -1, -1)], "GBPUSD", "%s-1d-180d.json")
        doc = json.loads(self.run_("scanner", "daily", "--pairs", "EURUSD", "GBPUSD", "--json")[1])
        got = {(h["pair"], h["strategy"], h["side"]) for h in doc["hits"]}
        self.assertIn(("EURUSD", "breakout_20d", "long"), got)
        self.assertIn(("GBPUSD", "breakout_20d", "short"), got)


class TimeMachine(Case):
    @classmethod
    def setUpClass(cls):
        cls.bs = walk(NOW - datetime.timedelta(days=58), NOW, 1.10, 3)

    def test_history_walk_matches_the_app(self):
        tm, n = M["timemachine"], 0
        r = dict(self.r, commission_per_lot=0)
        for at, sd, price, dist, i in tm.past_signals("EURUSD", self.bs, "trend", NOW, r)[:40]:
            pl = kit.plan("EURUSD", sd, price, r, stop_dist=dist)
            res = tm.walk(pl, self.bs[i:], r)
            o = {"pair": "EURUSD", "side": sd, "price": price, "lots": 1, "created": common.iso_z(at),
                 "sl": pl["stop"], "tp": pl["target"]}
            w = fx.whatif(o, self.bs, r, NOW)
            if res:
                n += 1
                self.assertEqual(w["result"], {"chiusura": "fine giornata"}.get(res[0], res[0]))
        self.assertGreater(n, 10)

    def test_past_signals_are_what_the_app_saw(self):
        tm = M["timemachine"]
        for strat in kit.STRATEGIES:
            got = tm.past_signals("EURUSD", self.bs, strat, NOW, self.r)
            self.assertTrue(got, strat)
            for at, sd, price, dist, i in got[-3:]:
                seen = [b for b in self.bs if at - datetime.timedelta(days=5) <= b["t"] < at]
                s = kit.signals("EURUSD", seen, at, {}, self.r)[strat]
                self.assertEqual((s["status"], s.get("side")), ("segnale", sd))
                self.assertAlmostEqual(s["stop_dist"], dist, 5)

    def test_luck_is_called_luck(self):
        f = lambda rs: M["timemachine"].stats([{"outcome": "stop", "R": x} for x in rs])["clear"]  # noqa: E731
        self.assertTrue(f([-1, -0.8] * 50))
        self.assertFalse(f([-1, 1.1] * 50))
        self.assertFalse(f([-1] * 5))

    def test_run_and_history(self):
        self.prices(self.bs[-1400:])
        self.prices(self.bs, name="%s-5m-60d.json")
        self.run_("exit", "plan", "--pair", "EURUSD", "--side", "short", "--stop", "pips:15", "--write")
        doc = json.loads(self.run_("timemachine", "run", "--replays", "1500", "--json")[1])
        mc = doc["mc"]
        self.assertAlmostEqual(mc["p_target"] + mc["p_stop"] + mc["p_neither"], 1, 3)
        self.assertGreater(mc["p_stop"], mc["p_target"])       # 2R on a random walk: the stop is nearer
        self.assertEqual(mc["r_at_target"], 2)
        doc = json.loads(self.run_("timemachine", "history", "--pairs", "EURUSD", "--json")[1])["history"]
        for d in doc.values():
            self.assertEqual(list(d), ["1R", "1.5R", "2R"])
        t1, t2 = doc["trend"]["1R"], doc["trend"]["2R"]
        self.assertGreater(t1["target"] / t1["trades"], t2["target"] / t2["trades"])


class AlertsMacroCot(Case):
    def test_price_alert_rings_once_even_if_touched_between_checks(self):
        self.flat(h=1.1100)                               # the bar already running: its high may be old
        self.run_("alerts", "add", "price", "EURUSD", "above", "1.1050", now=NOW + MIN)
        self.assertIn("Niente", self.run_("alerts", "check", now=NOW + 2 * MIN)[1])
        t1 = NOW + 7 * MIN
        self.flat(end=NOW + 5 * MIN)
        self.assertIn("Niente", self.run_("alerts", "check", now=t1)[1])
        bs = self.flat(end=NOW + 30 * MIN)
        next(b for b in bs if b["t"] == NOW + 5 * MIN)["h"] = 1.1060      # touched at 10:08, after that check
        self.prices(bs)
        self.assertIn("EURUSD ha toccato 1.10500", self.run_("alerts", "check", now=NOW + 30 * MIN)[1])
        self.assertIn("Niente", self.run_("alerts", "check", now=NOW + 31 * MIN)[1])

    def test_sessions_news_and_bad_input(self):
        out = self.run_("alerts", "sessions")[1]
        for line in ("Tokyo     apre alle 01:00", "Londra    apre alle 09:00", "New York  apre alle 14:00"):
            self.assertIn(line, out)
        out = self.run_("alerts", "sessions", now=UTC(2026, 3, 16, 9))[1]
        self.assertIn("New York  apre alle 13:00", out)   # New York changes its clocks before Rome does
        self.calendar([("2026-12-15T09:20:00+00:00", "EUR", "GDP")])
        self.run_("alerts", "add", "news", "EURUSD")
        self.run_("alerts", "add", "time", "10:05")
        out = self.run_("alerts", "check", now=NOW + 6 * MIN)[1]
        self.assertIn("esce EUR GDP", out)
        self.assertIn("Sono le 10:05", out)
        self.assertIn("Niente", self.run_("alerts", "check", now=NOW + 7 * MIN)[1])
        for bad in (("price", "EURUSD", "over", "1"), ("session", "roma"), ("time", "25:00"), ("news",), ()):
            with self.assertRaises(kit.FxError, msg=bad):
                self.run_("alerts", "add", *bad)

    def test_strength(self):
        st = M["analyst"].strength({"EURUSD": [1.0] * 5 + [1.01, 1.02], "USDJPY": [150.0] * 7})
        self.assertGreater(st["EUR"][1], st["USD"][1])
        self.assertEqual(st["USD"][5], st["JPY"][5])
        self.assertAlmostEqual(sum(st[c][5] for c in st), 0, 1)
        rd = M["analyst"].reading
        self.assertIn("un bene", rd({"forecast": "210K", "previous": "230K", "title": "Unemployment Claims", "cur": "USD"}))
        self.assertIn("un male", rd({"forecast": "0.1%", "previous": "0.3%", "title": "CPI m/m", "cur": "USD"}))
        self.assertIn("nessuna", rd({"forecast": "", "previous": "0.3%", "title": "CPI", "cur": "USD"}))

    def test_cot(self):
        rows = [{"report_date_as_yyyy_mm_dd": (UTC(2026, 12, 8) - datetime.timedelta(weeks=i)).isoformat() + ".000",
                 "noncomm_positions_long_all": str(1000 - 10 * i), "noncomm_positions_short_all": "900"} for i in range(40)]
        with open("data/cot-EUR.json", "w") as fh:
            json.dump(rows, fh)
        x = json.loads(self.run_("cot", "--currencies", "eur", "--json")[1])["rows"][0]
        self.assertEqual((x["net"], x["change"], x["position"], x["days_old"]), (100, 10, 100, 7))
        self.assertIn("affollata al rialzo", x["reading"])
        rows.insert(0, dict(rows[0], report_date_as_yyyy_mm_dd="2026-12-10T00:00:00.000", noncomm_positions_long_all="1050"))
        x = M["cot"].analyse("EUR", rows, NOW)            # two days after the last one: the change is still a week's
        self.assertEqual((x["previous"], x["change"]), ("2026-12-01", 60))

    def test_central_bank_feeds(self):
        with open("data/bank-USD.xml", "w") as fh:
            fh.write("<rss><channel><item><title>FOMC statement</title><link>https://x.test/a</link>"
                     "<pubDate>Mon, 14 Dec 2026 19:00:00 GMT</pubDate></item></channel></rss>")
        out = self.run_("news", "--banks", "--pairs", "USDJPY")[1]
        self.assertIn("Fed: FOMC statement", out)


class Docs(unittest.TestCase):
    def test_every_stock_skill_has_a_forex_one_that_says_it_is_simulated(self):
        for name, script in SCRIPTS.items():
            with open(os.path.join(ROOT, "trader-fx-" + name, "SKILL.md"), encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("name: trader-fx-%s\n" % name, text)
            self.assertIn(script + ".py", text)
            for must in ("FOREX", "non è consulenza finanziaria", "nessuna può mandare un ordine reale"):
                self.assertIn(must, " ".join(text.split()), name)
            head = text.split("---")[1]
            self.assertLess(len(" ".join(head.split())), 1024, name)


if __name__ == "__main__":
    unittest.main()
