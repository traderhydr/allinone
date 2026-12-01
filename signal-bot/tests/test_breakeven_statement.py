import json
import os
import random
import tempfile
import unittest
from unittest import mock

from signal_bot import runner, trades
from signal_bot.chances import ChancePool, simulate
from signal_bot.config import ConfigError, parse_config
from signal_bot.exchanges import Candle
from signal_bot.indicators import StrategyConfig, analyse, levels_at
from signal_bot.messages import DEFAULT_BREAKEVEN_STATEMENT, signal_message
from signal_bot.leverage import Leverage
from tests.helpers import TF
from tests.test_runner_notifier import fake_analyse_factory, series
from tests.helpers import flat

TRADE = trades.open_trade(levels_at(100.0, 1, 2.0, StrategyConfig()), 0)   # stop 3 away, targets 2 / 4 / 6 away


class MessageTests(unittest.TestCase):
    def test_statement_comes_after_leverage_and_before_the_chance_line(self):
        lines = signal_message("BTCUSDT", "15m", "v", TRADE, Leverage(), (60, 30, 20), DEFAULT_BREAKEVEN_STATEMENT).splitlines()
        self.assertEqual(lines[-5:], ["Leverage: Cross (15x)", "Trailing Configuration:", "Stop: Breakeven -", "Trigger: Target (1)",
                                      "Est. hit chance: 60% / 30% / 20%"])

    def test_nothing_added_without_a_statement(self):
        for st in (None, "", "  \n "):
            text = signal_message("BTCUSDT", "15m", "v", TRADE, Leverage(), None, st)
            self.assertNotIn("Trailing", text)
            self.assertEqual(text.splitlines()[-1], "Leverage: Cross (15x)")

    def test_statement_is_escaped_and_custom_text_is_used(self):
        text = signal_message("BTCUSDT", "15m", "v", TRADE, None, None, "Stop: <move> to entry & hold")
        self.assertEqual(text.splitlines()[-1], "Stop: &lt;move&gt; to entry &amp; hold")


class ModelTests(unittest.TestCase):
    def test_without_breakeven_each_target_is_independent(self):
        self.assertEqual([round(x, 4) for x in ChancePool.model(TRADE)], [0.6, round(3 / 7, 4), round(3 / 9, 4)])

    def test_with_breakeven_the_chances_multiply(self):
        # p1 = 3/5; TP2 needs d1/d2 = 2/4 more; TP3 needs d2/d3 = 4/6 on top of that
        self.assertEqual([round(x, 4) for x in ChancePool.model(TRADE, True)], [0.6, 0.3, 0.2])

    def test_estimate_uses_the_matching_model_when_there_is_no_history(self):
        self.assertEqual(ChancePool().estimate(TRADE, 10**12)[0], (60, 43, 33))
        self.assertEqual(ChancePool().estimate(TRADE, 10**12, True)[0], (60, 30, 20))

    def test_model_matches_a_simulation_on_a_market_with_no_drift(self):
        def walk(seed, bars=2500, vol=0.004):
            rnd, out, price = random.Random(seed), [], 100.0
            for i in range(bars):
                o = price
                c = max(1.0, o * (1 + rnd.gauss(0, vol)))
                out.append(Candle(i * TF, o, max(o, c) * (1 + abs(rnd.gauss(0, vol / 2))), min(o, c) * (1 - abs(rnd.gauss(0, vol / 2))), c, 100.0))
                price = c
            return out

        trade = {"entry": 100.0, "sl": 98.5, "tps": [101.0, 102.0, 103.0]}        # 1 / 2 / 3 ATR targets, 1.5 ATR stop
        for be in (False, True):
            cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "X"}], "strategy": {"sensitivity": 0.6, "be_after_tp1": be},
                                "min_tp1_fee_ratio": 0, "skip_stop_beyond_liquidation": False})
            n, k = 0, [0, 0, 0]
            for seed in range(30):
                c = walk(seed)
                for o in simulate(c, analyse(c, cfg.strategy), cfg, TF):
                    n += 1
                    for j in range(3):
                        k[j] += o.hits[j]
            self.assertGreater(n, 1500)
            for observed, predicted in zip((100 * x / n for x in k), (100 * x for x in ChancePool.model(trade, be))):
                self.assertAlmostEqual(observed, predicted, delta=4.5, msg=f"be_after_tp1={be}")


class ConfigAndRunnerTests(unittest.TestCase):
    BASE = {"pairs": [{"exchange": "binance", "symbol": "BTC-USDT"}], "max_signal_age_bars": 100}

    def signal_text(self, **extra):
        cfg = parse_config({**self.BASE, **extra})
        state, out = {"k": {"last_ts": flat(100)[-1].ts, "trade": None}}, []
        with mock.patch.object(runner, "analyse", fake_analyse_factory({100})):
            runner.process_series("k", "BTCUSDT", "15m", "v", series([(100.5, 99.5)]), state, cfg, out.append, 0, None, ChancePool())
        return out[0]

    def test_statement_is_added_only_when_the_stop_moves_to_entry(self):
        on = self.signal_text(strategy={"be_after_tp1": True})
        self.assertIn("Trailing Configuration:\nStop: Breakeven -\nTrigger: Target (1)", on)
        self.assertNotIn("Trailing", self.signal_text(strategy={"be_after_tp1": False}))
        self.assertNotIn("Trailing", self.signal_text())                              # off by default in the code

    def test_the_hit_chance_follows_the_same_switch(self):
        chance = lambda t: [int(x.strip("% ")) for x in t.splitlines()[-1].split(":")[1].split("/")]
        off = chance(self.signal_text(strategy={"be_after_tp1": False}))
        on = chance(self.signal_text(strategy={"be_after_tp1": True}))
        self.assertEqual(off[0], on[0])
        self.assertLess(on[1], off[1])
        self.assertLess(on[2], off[2])

    def test_custom_and_empty_statements(self):
        custom = self.signal_text(strategy={"be_after_tp1": True}, breakeven_statement="Move SL to entry after TP1")
        self.assertIn("Move SL to entry after TP1", custom)
        self.assertNotIn("Trailing", custom)
        self.assertNotIn("Breakeven", self.signal_text(strategy={"be_after_tp1": True}, breakeven_statement=""))

    def test_bad_statement_is_rejected(self):
        with self.assertRaises(ConfigError):
            parse_config({**self.BASE, "breakeven_statement": 5})

    def test_example_configs_switch_it_on_with_the_statement(self):
        for name in ("config.example.json", "config.futures.example.json", "config.top20.example.json"):
            raw = json.load(open(os.path.join(os.path.dirname(__file__), "..", name)))
            cfg = parse_config(raw)
            self.assertTrue(cfg.strategy.be_after_tp1, name)
            self.assertEqual(cfg.breakeven_statement, DEFAULT_BREAKEVEN_STATEMENT, name)


if __name__ == "__main__":
    unittest.main()
