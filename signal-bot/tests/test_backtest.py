import io
import unittest
from unittest import mock

from signal_bot import backtest
from signal_bot.backtest import TradeResult, fetch_history, run_backtest, summarize
from signal_bot.config import parse_config
from signal_bot.exchanges import Candle
from signal_bot.indicators import Analysis
from tests.helpers import TF, flat

THIRDS = (1 / 3, 1 / 3, 1 / 3)


def cfg(**extra):
    base = {"pairs": [{"exchange": "binance", "symbol": "BTCUSDT"}], "round_trip_fee_pct": 0.10, "min_tp1_fee_ratio": 0}
    base.update(extra)
    return parse_config(base)


def candles_with(moves, start=10):
    base = flat(start)
    return base + [Candle(base[-1].ts + (k + 1) * TF, 100, h, l, c, 1) for k, (h, l, c) in enumerate(moves)]


def analysis_for(n, buy=(), sell=(), atr=2.0):
    return Analysis([i in buy for i in range(n)], [i in sell for i in range(n)], [atr] * n)


def run(moves, buy=(), sell=(), config=None, **kw):
    c = candles_with(moves)
    return run_backtest(c, analysis_for(len(c), buy, sell), config or cfg(), TF, **kw)


# entry 100, ATR 2: stop 97, TPs 102 / 104 / 106; fee 0.05 per side, no slippage unless stated
class AccountingTests(unittest.TestCase):
    def test_all_three_targets(self):
        res, _ = run([(100.5, 99.5, 100), (106.5, 100, 106)], buy={10})
        self.assertEqual(len(res), 1)
        self.assertAlmostEqual(res[0].gross_pct, (2 + 4 + 6) / 3)            # a third at each target
        self.assertAlmostEqual(res[0].net_pct, 4.0 - 0.10)                   # minus a round-trip of fees
        self.assertEqual((res[0].reason, res[0].hits), ("tp3", (True, True, True)))

    def test_tp1_then_stop(self):
        res, _ = run([(100.5, 99.5, 100), (102.5, 99, 100), (101, 96, 97)], buy={10})
        self.assertAlmostEqual(res[0].gross_pct, 1 / 3 * 2 + 2 / 3 * -3)     # -1.3333
        self.assertAlmostEqual(res[0].net_pct, -1.43333333)
        self.assertEqual((res[0].reason, res[0].hits), ("stop", (True, False, False)))

    def test_stop_first_when_a_bar_touches_both(self):
        res, _ = run([(100.5, 99.5, 100), (110, 96, 100)], buy={10})
        self.assertAlmostEqual(res[0].net_pct, -3.0 - 0.10)
        self.assertEqual(res[0].hits, (False, False, False))

    def test_short_mirrors_the_long(self):
        res, _ = run([(100.5, 99.5, 100), (101, 93, 94)], sell={10})
        self.assertAlmostEqual(res[0].gross_pct, 4.0)
        res, _ = run([(100.5, 99.5, 100), (103.5, 100, 103)], sell={10})
        self.assertAlmostEqual(res[0].net_pct, -3.0 - 0.10)

    def test_slippage_hits_the_entry_and_the_stop(self):
        res, _ = run([(100.5, 99.5, 100), (101, 96, 97)], buy={10}, slip_side_pct=0.1)
        entry, stop = 100 * 1.001, 97 * 0.999
        self.assertAlmostEqual(res[0].gross_pct, (stop - entry) / entry * 100)
        self.assertAlmostEqual(res[0].net_pct, (stop - entry) / entry * 100 - 0.10)

    def test_targets_are_limit_orders_so_slippage_does_not_apply_to_them(self):
        free, _ = run([(100.5, 99.5, 100), (106.5, 100, 106)], buy={10})
        slipped, _ = run([(100.5, 99.5, 100), (106.5, 100, 106)], buy={10}, slip_side_pct=0.1)
        self.assertLess(slipped[0].gross_pct, free[0].gross_pct)             # only the worse entry costs
        self.assertAlmostEqual(slipped[0].gross_pct, ((102 - 100.1) + (104 - 100.1) + (106 - 100.1)) / 3 / 100.1 * 100)

    def test_stop_moved_to_entry_after_tp1(self):
        config = cfg(strategy={"be_after_tp1": True})
        res, _ = run([(100.5, 99.5, 100), (102.5, 99.5, 100), (101, 99.5, 100)], buy={10}, config=config)
        self.assertAlmostEqual(res[0].gross_pct, 1 / 3 * 2)                  # TP1 third, rest out at the entry
        self.assertEqual(res[0].reason, "stop")

    def test_opposite_signal_closes_at_that_candles_close(self):
        res, info = run([(100.5, 99.5, 100), (101.5, 99.5, 101)], buy={10}, sell={11})
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0].reason, "reversal")
        self.assertAlmostEqual(res[0].gross_pct, 1.0)                        # long from 100, left at 101
        self.assertTrue(info.open_at_end)                                    # the new short is still open

    def test_split_other_than_thirds(self):
        res, _ = run([(100.5, 99.5, 100), (102.5, 99, 100), (101, 96, 97)], buy={10}, split=(0.5, 0.3, 0.2))
        self.assertAlmostEqual(res[0].gross_pct, 0.5 * 2 + 0.5 * -3)

    def test_unfinished_trade_is_not_reported(self):
        res, info = run([(100.5, 99.5, 100), (102.5, 99.5, 100)], buy={10})
        self.assertEqual(res, [])
        self.assertTrue(info.open_at_end)

    def test_trades_inside_the_warm_up_are_not_counted(self):
        c = candles_with([(100.5, 99.5, 100), (106.5, 100, 106)])
        res, _ = run_backtest(c, analysis_for(len(c), {10}), cfg(), TF, count_from_ts=c[11].ts)
        self.assertEqual(res, [])


class RulesTests(unittest.TestCase):
    def test_repeats_and_fee_floor_are_skipped_and_counted(self):
        config = cfg(min_tp1_fee_ratio=1.0)
        c = candles_with([(100.5, 99.5, 100)] * 3)
        small = analysis_for(len(c), {10}, atr=0.04)                          # TP1 0.04% < 0.10%
        res, info = run_backtest(c, small, config, TF)
        self.assertEqual((res, info.raw_signals, info.skipped), ([], 1, 1))
        res, info = run_backtest(c, analysis_for(len(c), {10, 11}), cfg(), TF)
        self.assertEqual((info.raw_signals, info.skipped), (2, 1))            # the second buy is a repeat

    def test_same_rules_as_the_live_statistics(self):
        from signal_bot.chances import simulate
        c = candles_with([(100.5, 99.5, 100), (106.5, 100, 106), (100.5, 99.5, 100), (101, 96, 97)])
        an = analysis_for(len(c), {10, 12}, {13})
        live = simulate(c, an, cfg(), TF)
        res, _ = run_backtest(c, an, cfg(), TF)
        finished = [r for r in res if r.reason != "reversal"]
        self.assertEqual([(o.entry_ts, o.hits) for o in live], [(r.entry_ts, r.hits) for r in finished])


class SummaryTests(unittest.TestCase):
    def test_numbers(self):
        mk = lambda net, t, hits=(True, False, False): TradeResult(1, t, t, net, net, hits, "stop")
        s = summarize([mk(2, 1), mk(-1, 2, (False,) * 3), mk(-3, 3, (False,) * 3), mk(4, 4, (True, True, True))], leverage=10)
        self.assertEqual(s["n"], 4)
        self.assertEqual(s["win_rate"], 50)
        self.assertAlmostEqual(s["avg_net"], 0.5)
        self.assertAlmostEqual(s["profit_factor"], 6 / 4)
        self.assertAlmostEqual(s["total_net"], 2)
        self.assertAlmostEqual(s["max_dd"], 4)                                # equity 2, 1, -2, 2 -> falls 4 from the peak of 2
        self.assertEqual((s["tp1"], s["tp2"], s["tp3"]), (50, 25, 25))
        self.assertAlmostEqual(s["avg_roe"], 5)

    def test_edge_cases(self):
        self.assertEqual(summarize([]), {"n": 0})
        win = TradeResult(1, 1, 1, 1.0, 1.0, (True,) * 3, "tp3")
        self.assertEqual(summarize([win])["profit_factor"], float("inf"))


class FetchHistoryTests(unittest.TestCase):
    class Fake:
        """Serves `total` candles, newest page first, honouring end_ms and limit like an exchange."""

        def __init__(self, total):
            self.all = [Candle(i * TF, 1, 2, 0.5, 1.5, 1) for i in range(total)]
            self.calls = []

        def candles(self, symbol, tf, limit, end_ms=None, **kw):
            self.calls.append((limit, end_ms))
            rows = [c for c in self.all if end_ms is None or c.ts <= end_ms]
            return rows[-min(limit, 1000):]

    def test_pages_backwards_and_returns_the_newest_bars_in_order(self):
        client = self.Fake(2500)
        out = fetch_history(client, "X", "15m", 2200, sleep=lambda s: None)
        self.assertEqual(len(out), 2200)
        self.assertEqual([c.ts for c in out], sorted({c.ts for c in out}))
        self.assertEqual(out[-1].ts, 2499 * TF)
        self.assertEqual(len(client.calls), 3)

    def test_stops_when_the_exchange_has_nothing_older(self):
        out = fetch_history(self.Fake(300), "X", "15m", 5000, sleep=lambda s: None)
        self.assertEqual(len(out), 300)

    def test_stops_when_paging_makes_no_progress(self):
        class Stuck:
            def candles(self, *a, **kw):
                return [Candle(5 * TF, 1, 2, 0.5, 1.5, 1)]
        self.assertEqual(len(fetch_history(Stuck(), "X", "15m", 100, sleep=lambda s: None)), 1)


class MarginTests(unittest.TestCase):
    def test_money_follows_margin_times_leverage(self):
        from signal_bot.backtest import format_margin
        mk = lambda net, t: TradeResult(1, t, t, net, net, (True, False, False), "stop")
        s = summarize([mk(2, 1), mk(-1, 2), mk(-3, 3), mk(4, 4)], leverage=10)       # total +2 %, worst drawdown 4 %
        text = format_margin([("1h", s, backtest.RunInfo())], margin=100, leverage=10)    # position 1000
        self.assertIn("position 1000 USDT", text)
        self.assertIn("total +20.00 USDT over 4 trades", text)                       # 1000 x 2 / 100
        self.assertIn("avg +5.00 per trade", text)                                   # 1000 x 0.5 / 100
        self.assertIn("+5.0% of margin per trade", text)
        self.assertIn("worst drawdown -40.00 USDT", text)                            # 1000 x 4 / 100
        self.assertIn("no finished trades", format_margin([("4h", {"n": 0}, backtest.RunInfo())], 100, 10))

    def test_flag_adds_the_section_only_when_given(self):
        import json, os, tempfile
        from tests.helpers import random_walk

        def fake_fetch(client, symbol, tf, bars, **kw):
            return random_walk(bars, seed=3)
        outputs = {}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            json.dump({"pairs": [{"exchange": "binance", "symbol": "AAAUSDT"}], "strategy": {"sensitivity": 0.6}}, open(path, "w"))
            for extra in ([], ["--margin", "50"]):
                lines = []
                with mock.patch.object(backtest, "fetch_history", fake_fetch):
                    backtest.main(["--config", path, "--days", "60", "--timeframes", "1h"] + extra, out=lines.append)
                outputs[bool(extra)] = "\n".join(lines)
        self.assertNotIn("margin per trade", outputs[False])
        self.assertIn("With 50 USDT margin per trade at 15x (position 750 USDT", outputs[True])


class CliTests(unittest.TestCase):
    def test_report_for_two_timeframes(self):
        import json, os, tempfile
        from tests.helpers import random_walk

        def fake_fetch(client, symbol, tf, bars, **kw):
            return random_walk(bars, seed=hash((symbol, tf)) % 1000)
        lines = []
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            json.dump({"pairs": [{"exchange": "binance", "symbol": "AAAUSDT"}, {"exchange": "binance", "symbol": "BBBUSDT"}],
                       "strategy": {"sensitivity": 0.6}}, open(path, "w"))
            with mock.patch.object(backtest, "fetch_history", fake_fetch):
                rc = backtest.main(["--config", path, "--days", "30", "--timeframes", "15m,1h", "--per-symbol"], out=lines.append)
        text = "\n".join(lines)
        self.assertEqual(rc, 0)
        self.assertIn("Backtest of 2 pair(s), 30 days", text)
        self.assertIn("fee 0.05%/side", text)
        self.assertRegex(text, r"\n15m +\d+")
        self.assertRegex(text, r"\n1h +\d+")
        self.assertIn("AAAUSDT", text)
        self.assertTrue(any(w in text for w in ("not a promise", "30 finished trades", "No timeframe made money")))

    def test_never_names_a_best_timeframe_when_everything_lost_money(self):
        import json, os, tempfile
        from tests.helpers import random_walk

        def fake_fetch(client, symbol, tf, bars, **kw):
            return random_walk(bars, seed=5)
        lines = []
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            json.dump({"pairs": [{"exchange": "binance", "symbol": "AAAUSDT"}], "strategy": {"sensitivity": 0.6}}, open(path, "w"))
            # a huge fee makes every trade a loser, whatever the data
            with mock.patch.object(backtest, "fetch_history", fake_fetch):
                backtest.main(["--config", path, "--days", "400", "--timeframes", "15m", "--fee", "5"], out=lines.append)
        text = "\n".join(lines)
        self.assertIn("No timeframe made money on average", text)
        self.assertNotIn("Highest average net", text)

    def test_bad_arguments(self):
        import json, os, tempfile
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            json.dump({"pairs": [{"exchange": "binance", "symbol": "AAAUSDT"}]}, open(path, "w"))
            with self.assertLogs("signal_bot", "ERROR"):
                self.assertEqual(backtest.main(["--config", path, "--split", "50,50,50"], out=lambda s: None), 2)
            with self.assertLogs("signal_bot", "ERROR"):
                self.assertEqual(backtest.main(["--config", path, "--timeframes", "7m"], out=lambda s: None), 2)
            with self.assertLogs("signal_bot", "ERROR"):
                self.assertEqual(backtest.main(["--config", path, "--symbols", "ZZZUSDT"], out=lambda s: None), 2)


if __name__ == "__main__":
    unittest.main()
