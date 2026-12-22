"""The candidate Maven rule (pullback on M5 in the H1 trend) and its replay on past bars."""
import datetime
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dashboard"))
import forexbacktest as bt  # noqa: E402
import forexsim as fx  # noqa: E402

RULES = dict(fx.DEFAULT_RULES, **fx.PULLBACK_RULES)
T0 = datetime.datetime(2026, 12, 14)


def line(n, step, slope, wick=0.00005):
    out = []
    for i in range(n):
        o, c = 1.10 + slope * i, 1.10 + slope * (i + 1)
        out.append({"t": T0 + datetime.timedelta(minutes=step * i), "o": o, "h": max(o, c) + wick,
                    "l": min(o, c) - wick, "c": c})
    return out


def dip(bs):
    """Add a bar that touches the 20 EMA and closes back above it."""
    e = fx.ema([b["c"] for b in bs], 20)[-1]
    bs.append({"t": bs[-1]["t"] + datetime.timedelta(minutes=5), "o": e + 0.00005, "c": e + 0.0002,
               "h": e + 0.00022, "l": e - 0.0002})
    return bs


class Rule(unittest.TestCase):
    def test_pullback_in_the_trend_fires_with_a_stop_under_the_swing(self):
        m5 = dip(line(100, 5, 0.00005))
        s = fx.signal_pullback("EURUSD", m5, line(60, 60, 0.0005), RULES)
        self.assertEqual((s["status"], s.get("side")), ("segnale", "long"), s)
        low = min(b["l"] for b in m5[-24:])
        self.assertAlmostEqual(s["stop_dist"], max(m5[-1]["c"] - low + 0.0001, 0.0010), places=6)

    def test_no_signal_against_the_hour_or_in_the_middle_of_the_range(self):
        m5 = dip(line(100, 5, 0.00005))
        self.assertEqual(fx.signal_pullback("EURUSD", m5, line(60, 60, -0.0005), RULES)["status"], "in attesa")
        h1 = line(60, 60, 0.0005)
        c = m5[-1]["c"]
        h1[-5].update(h=c + 0.03, l=c - 0.03)
        self.assertIn("metà", fx.signal_pullback("EURUSD", m5, h1, RULES)["status"])

    def test_usd_side(self):
        self.assertEqual(fx.usd_side("EURUSD", "long"), -1)
        self.assertEqual(fx.usd_side("USDJPY", "long"), 1)

    def test_it_is_not_live(self):
        for a in fx.ACCOUNTS:
            self.assertNotIn("pullback", fx.load_rules("/nonexistent", acct=a)["strategies"])


class Replay(unittest.TestCase):
    def setUp(self):
        self.old = fx.signal_pullback
        side = {"EURUSD": "long", "GBPUSD": "short"}
        fx.signal_pullback = lambda p, m5, h1, r: {"status": "segnale", "side": side[p], "stop_dist": 0.0010,
                                                   "bar": m5[-1]["t"].isoformat()}
        rnd, self.bars = random.Random(1), {}
        for p in side:
            px, bs = 1.10, []
            for i in range(288 * 9):
                c = px + rnd.gauss(0, 0.0003)
                bs.append({"t": T0 + datetime.timedelta(minutes=5 * i), "o": px, "c": c,
                           "h": max(px, c) + 0.0001, "l": min(px, c) - 0.0001})
                px = c
            self.bars[p] = bs
        self.rules = dict(RULES, pairs=list(side))

    def tearDown(self):
        fx.signal_pullback = self.old

    def cal(self, *events):
        return {"events": [{"utc": u, "cur": c, "impact": "High", "title": "x"} for u, c in events]}

    def test_caps_fixed_lots_and_no_opposite_dollar_trades(self):
        ts = bt.replay(self.bars, self.cal(("2027-02-01T00:00:00Z", "USD")), self.rules)
        self.assertGreater(len(ts), 5)
        self.assertEqual({t["units"] for t in ts}, {1000})
        days = {}
        for t in ts:
            days[t["opened_at"][:10]] = days.get(t["opened_at"][:10], 0) + 1
            self.assertLessEqual(t["pnl"], t["risk_usd"] * 1.31)
        self.assertLessEqual(max(days.values()), 3)
        # EURUSD long and GBPUSD short bet opposite ways on the dollar: never open together
        for a in ts:
            for b in ts:
                if a["pair"] < b["pair"]:
                    self.assertFalse(a["opened_at"] < b["closed_at"] and b["opened_at"] < a["closed_at"])

    def test_news_blocks_an_hour_each_side_and_an_empty_calendar_blocks_all(self):
        news = "2026-12-18T09:00:00Z"
        for t in bt.replay(self.bars, self.cal((news, "USD")), self.rules):
            self.assertFalse("2026-12-18T08:00:00Z" <= t["opened_at"] <= "2026-12-18T10:00:00Z", t["opened_at"])
        self.assertEqual(bt.replay(self.bars, {"events": []}, self.rules), [])

    def test_report_is_strict(self):
        mk = lambda i, pnl: {"pnl": pnl, "risk_usd": 1.0, "pair": "EURUSD", "side": "long", "reason": "stop",
                             "opened_at": "%04d" % i}
        good = bt.report([mk(i, 1.2 if i % 4 else -1.0) for i in range(80)])
        self.assertTrue(good["ok"])
        self.assertFalse(bt.report([mk(i, 1.2 if i % 4 else -1.0) for i in range(20)])["ok"])
        self.assertFalse(bt.report([mk(i, 1.0 if i % 2 else -1.0) for i in range(80)])["ok"])


if __name__ == "__main__":
    unittest.main()
