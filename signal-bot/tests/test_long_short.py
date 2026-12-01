import unittest

from signal_bot import indicators as ind
from signal_bot.chances import simulate
from signal_bot.config import ConfigError, parse_config
from signal_bot.indicators import StrategyConfig
from tests.helpers import TF, random_walk

BASE = {"pairs": [{"exchange": "binance", "symbol": "BTCUSDT"}]}


class LongShortSwitches(unittest.TestCase):
    def analyses(self, **kw):
        c = random_walk(1500, seed=11)
        return ind.analyse(c, StrategyConfig(sensitivity=0.6, braid=False, **kw))

    def test_both_on_by_default(self):
        cfg = StrategyConfig()
        self.assertTrue(cfg.long_signals and cfg.short_signals)

    def test_short_off_means_no_sells_and_the_buys_are_untouched(self):
        both, no_short = self.analyses(), self.analyses(short_signals=False)
        self.assertGreater(sum(both.sell), 0)
        self.assertEqual(sum(no_short.sell), 0)
        self.assertEqual(both.buy, no_short.buy)

    def test_long_off_means_no_buys_and_the_sells_are_untouched(self):
        both, no_long = self.analyses(), self.analyses(long_signals=False)
        self.assertEqual(sum(no_long.buy), 0)
        self.assertEqual(both.sell, no_long.sell)

    def test_works_together_with_the_confirmation_filter(self):
        a = self.analyses(confirm=True, short_signals=False)
        b = self.analyses(confirm=True)
        self.assertEqual(sum(a.sell), 0)
        self.assertEqual(a.buy, b.buy)

    def test_a_disabled_side_is_not_in_the_statistics_either(self):
        c = random_walk(2500, seed=12)
        cfg = parse_config({**BASE, "strategy": {"sensitivity": 0.6, "braid": False, "short_signals": False}, "min_tp1_fee_ratio": 0,
                            "skip_stop_beyond_liquidation": False})
        an = ind.analyse(c, cfg.strategy)
        outcomes = simulate(c, an, cfg, TF)
        self.assertGreater(len(outcomes), 10)
        self.assertTrue(all(o.direction == 1 for o in outcomes))

    def test_config_validation(self):
        cfg = parse_config({**BASE, "strategy": {"long_signals": False}})
        self.assertFalse(cfg.strategy.long_signals)
        self.assertTrue(cfg.strategy.short_signals)
        with self.assertRaises(ConfigError):
            parse_config({**BASE, "strategy": {"long_signals": False, "short_signals": False}})
        for bad in ({"long_signals": "yes"}, {"short_signals": 1}, {"be_after_tp1": "true"}):
            with self.assertRaises(ConfigError, msg=str(bad)):
                parse_config({**BASE, "strategy": bad})


if __name__ == "__main__":
    unittest.main()
