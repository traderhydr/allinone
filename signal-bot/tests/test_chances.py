import unittest
from unittest import mock

from signal_bot import runner, trades
from signal_bot.chances import ChancePool, Outcome, simulate
from signal_bot.config import ConfigError, parse_config
from signal_bot.exchanges import Candle
from signal_bot.indicators import Analysis, StrategyConfig, levels_at
from signal_bot.messages import signal_message
from tests.helpers import TF, flat
from tests.test_runner_notifier import fake_analyse_factory, series

STRAT = StrategyConfig()  # ATR mode, TP 1 / 2 / 3 ATR, stop 1.5 ATR


def bot_cfg(cooldown=0, **extra):
    return parse_config({"pairs": [{"exchange": "binance", "symbol": "BTCUSDT"}], "cooldown_bars": cooldown, **extra})


def analysis(n, buy=(), sell=(), atr=2.0):
    return Analysis([i in buy for i in range(n)], [i in sell for i in range(n)], [atr] * n)


def candles_with(moves, start=100):
    """flat history followed by (high, low) candles; the signal candle closes at 100."""
    base = flat(start)
    return base + [Candle(base[-1].ts + (k + 1) * TF, 100, h, l, 100, 1) for k, (h, l) in enumerate(moves)]


class SimulateTests(unittest.TestCase):
    def run_sim(self, moves, buy=(), sell=(), cooldown=0):
        c = candles_with(moves)
        return simulate(c, analysis(len(c), buy, sell), bot_cfg(cooldown), TF)

    def test_trade_reaching_tp2_then_stopped(self):
        # entry 100, ATR 2: stop 97, TPs 102 / 104 / 106
        out = self.run_sim([(100.5, 99.5), (104.5, 99), (101, 96)], buy={100})
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0].hits, (True, True, False))
        self.assertEqual(out[0].direction, 1)

    def test_trade_reaching_tp3(self):
        out = self.run_sim([(100.5, 99.5), (106.5, 100)], buy={100})
        self.assertEqual(out[0].hits, (True, True, True))

    def test_stopped_first_counts_as_no_hits(self):
        out = self.run_sim([(100.5, 99.5), (105, 96)], buy={100})  # stop wins when both are touched
        self.assertEqual(out[0].hits, (False, False, False))

    def test_unfinished_trade_is_not_counted(self):
        self.assertEqual(self.run_sim([(100.5, 99.5), (102.5, 99)], buy={100}), [])

    def test_same_direction_repeat_is_ignored_and_a_replaced_trade_is_not_counted(self):
        out = self.run_sim([(100.5, 99.5), (100.5, 99.5), (100.5, 99.5), (96, 93)], buy={100, 101}, sell={102})
        # BUY at 100, BUY at 101 ignored, SELL at 102 replaces the long (never counted), short stopped? no:
        # price falls to 93 -> the short reaches TP1..TP3 (98 / 96 / 94 is not reached: low 93 <= 94)
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0].direction, out[0].hits), (-1, (True, True, True)))

    def test_cooldown(self):
        out = self.run_sim([(100.5, 99.5), (106.5, 99.5), (100.5, 99.5)], buy={100, 102}, cooldown=3)
        self.assertEqual(len(out), 1)  # the second buy is inside the cooldown

    def test_matches_what_the_live_code_opens(self):
        """simulate() and process_series() must apply the same rules."""
        moves = [(100.5, 99.5), (100.5, 99.5), (101, 96), (100.5, 99.5), (106.5, 100), (100.5, 99.5)]
        c = candles_with(moves)
        buy, sell = {100, 101, 103}, {105}
        sim = simulate(c, analysis(len(c), buy, sell), bot_cfg(), TF)
        cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTCUSDT"}], "follow_ups": True,
                            "max_signal_age_bars": 100, "show_chances": False})
        state, out = {"k": {"last_ts": c[99].ts, "trade": None}}, []
        with mock.patch.object(runner, "analyse", fake_analyse_factory(buy, sell)):
            runner.process_series("k", "BTCUSDT", "15m", "v", c, state, cfg, out.append)
        opened = sum(1 for m in out if "LONG" in m.splitlines()[1] or "SHORT" in m.splitlines()[1])
        finished = sum(1 for m in out if "Stop hit" in m or "TP3 hit" in m)
        self.assertEqual(opened, 3)                      # buys at 100, 103 and the sell at 105 (101 was a repeat)
        self.assertEqual(len(sim), finished)


class PoolTests(unittest.TestCase):
    TRADE = trades.open_trade(levels_at(100.0, 1, 2.0, STRAT), 0)  # stop 3 away; targets 2 / 4 / 6 away

    def test_no_history_gives_the_plain_model(self):
        pct, n = ChancePool().estimate(self.TRADE, 10**12)
        self.assertEqual(n, 0)
        self.assertEqual(pct, (60, 43, 33))                       # 3 / (3 + 2), 3 / (3 + 4), 3 / (3 + 6)

    def test_results_pull_the_estimate_away_from_the_model(self):
        pool = ChancePool(prior=20)
        pool.update("a", [Outcome(1, i, i + 1, (True, False, False)) for i in range(80)])   # TP1 always, never TP2
        pct, n = pool.estimate(self.TRADE, 10**12)
        self.assertEqual(n, 80)
        self.assertEqual(pct, (92, 9, 7))                          # (80 + 20*.6)/100, (0 + 20*.4286)/100, (0 + 20*.3333)/100

    def test_estimates_never_rise_from_tp1_to_tp3(self):
        pool = ChancePool()
        pool.update("a", [Outcome(1, 0, 1, (True, True, False)), Outcome(-1, 0, 2, (True, False, False)),
                          Outcome(1, 0, 3, (False, False, False))])
        p1, p2, p3 = pool.estimate(self.TRADE, 10**12)[0]
        self.assertGreaterEqual(p1, p2)
        self.assertGreaterEqual(p2, p3)

    def test_only_trades_finished_before_the_signal_are_used(self):
        pool = ChancePool()
        pool.update("a", [Outcome(1, 0, 100, (True, True, True)), Outcome(1, 0, 500, (True, True, True))])
        self.assertEqual(pool.estimate(self.TRADE, 99)[1], 0)
        self.assertEqual(pool.estimate(self.TRADE, 100)[1], 1)
        self.assertEqual(pool.estimate(self.TRADE, 500)[1], 2)

    def test_series_are_pooled_and_an_update_replaces_not_adds(self):
        pool = ChancePool()
        pool.update("a", [Outcome(1, 0, 1, (True, False, False))])
        pool.update("b", [Outcome(1, 0, 1, (True, False, False))])
        self.assertEqual(pool.counts(10)[0], 2)
        pool.update("a", [Outcome(1, 0, 1, (True, False, False)), Outcome(1, 0, 2, (False, False, False))])
        self.assertEqual(pool.counts(10)[0], 3)

    def test_percentages_stay_between_1_and_99(self):
        pool = ChancePool(prior=1)
        pool.update("a", [Outcome(1, 0, i, (True, True, True)) for i in range(1000)])
        self.assertEqual(max(pool.estimate(self.TRADE, 10**12)[0]), 99)
        pool.update("a", [Outcome(1, 0, i, (False, False, False)) for i in range(1000)])
        self.assertEqual(min(pool.estimate(self.TRADE, 10**12)[0]), 1)

    def test_prior_must_be_positive(self):
        with self.assertRaises(ValueError):
            ChancePool(prior=0)


class MessageAndIntegrationTests(unittest.TestCase):
    def test_line_is_last_and_free_of_cornix_keywords(self):
        t = trades.open_trade(levels_at(100.0, 1, 2.0, STRAT), 0)
        text = signal_message("BTCUSDT", "15m", "v", t, None, (60, 43, 33))
        self.assertEqual(text.splitlines()[-1], "Est. hit chance: 60% / 43% / 33%")
        self.assertNotIn("Est. hit chance", signal_message("BTCUSDT", "15m", "v", t))
        last = text.splitlines()[-1].lower()
        self.assertFalse(any(w in last for w in ("tp", "target", "take", "stop", "entry", "leverage")))

    def test_line_comes_after_the_leverage_line(self):
        from signal_bot.leverage import Leverage
        t = trades.open_trade(levels_at(100.0, 1, 2.0, STRAT), 0)
        lines = signal_message("BTCUSDT", "15m", "v", t, Leverage(), (60, 43, 33)).splitlines()
        self.assertEqual(lines[-2:], ["Leverage: Cross (15x)", "Est. hit chance: 60% / 43% / 33%"])

    def make_signal(self, show, pool):
        cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTCUSDT"}], "show_chances": show,
                            "max_signal_age_bars": 100})
        state, out = {"k": {"last_ts": flat(100)[-1].ts, "trade": None}}, []
        with mock.patch.object(runner, "analyse", fake_analyse_factory({100})):
            runner.process_series("k", "BTCUSDT", "15m", "v", series([(100.5, 99.5)]), state, cfg, out.append, 0, None, pool)
        return out

    def test_signal_carries_the_estimate_when_enabled(self):
        out = self.make_signal(True, ChancePool())
        self.assertEqual(len(out), 1)
        self.assertIn("Est. hit chance: ", out[0].splitlines()[-1])

    def test_nothing_added_when_disabled_or_without_a_pool(self):
        self.assertNotIn("Est. hit chance", self.make_signal(False, ChancePool())[0])
        self.assertNotIn("Est. hit chance", self.make_signal(True, None)[0])

    def test_config(self):
        base = {"pairs": [{"exchange": "binance", "symbol": "X"}]}
        cfg = parse_config(base)
        self.assertTrue(cfg.show_chances)
        self.assertEqual(cfg.chance_prior, 20)
        for bad in ({"show_chances": "yes"}, {"chance_prior": 0}):
            with self.assertRaises(ConfigError):
                parse_config({**base, **bad})


if __name__ == "__main__":
    unittest.main()
