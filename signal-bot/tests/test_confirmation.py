import math
import unittest

from signal_bot import indicators as ind
from signal_bot.config import ConfigError, parse_config
from signal_bot.exchanges import Candle
from signal_bot.indicators import StrategyConfig
from tests.helpers import TF, random_walk


def trend(n, slope, noise=0.4):
    """Steady drift with a little deterministic wobble."""
    out, price = [], 100.0
    for i in range(n):
        o = price
        c = o + slope + noise * math.sin(i * 1.3)
        out.append(Candle(i * TF, o, max(o, c) + 0.3, min(o, c) - 0.3, c, 100.0))
        price = c
    return out


class RmaRsiDmiTests(unittest.TestCase):
    def test_rma_skips_leading_nan_like_pine(self):
        out = ind.rma([float("nan"), 1, 2, 3, 4], 2)
        self.assertTrue(math.isnan(out[0]) and math.isnan(out[1]))   # needs 2 real values first
        self.assertEqual(out[2:], [1.5, 2.25, 3.125])                # SMA of 1, 2 then Wilder smoothing

    def test_rsi_hand_checked(self):
        out = ind.rsi([10, 11, 10, 11], 2)
        self.assertAlmostEqual(out[2], 50.0)   # up 0.5, down 0.5
        self.assertAlmostEqual(out[3], 75.0)   # up 0.75, down 0.25

    def test_rsi_extremes(self):
        self.assertEqual(ind.rsi(list(range(1, 40)), 14)[-1], 100.0)
        self.assertEqual(ind.rsi(list(range(40, 1, -1)), 14)[-1], 0.0)

    def test_dmi_direction_and_strength(self):
        up = trend(300, +0.5)
        plus, minus, adx = ind.dmi([c.high for c in up], [c.low for c in up], [c.close for c in up], 14, 14)
        self.assertGreater(plus[-1], minus[-1])
        self.assertGreater(adx[-1], 25)
        dn = trend(300, -0.5)
        plus, minus, adx = ind.dmi([c.high for c in dn], [c.low for c in dn], [c.close for c in dn], 14, 14)
        self.assertGreater(minus[-1], plus[-1])
        self.assertGreater(adx[-1], 25)

    def test_dmi_flat_market_has_weak_adx(self):
        flat = trend(300, 0.0, noise=0.5)
        _, _, adx = ind.dmi([c.high for c in flat], [c.low for c in flat], [c.close for c in flat], 14, 14)
        self.assertLess(adx[-1], 16)

    def test_dmi_is_nan_until_enough_bars(self):
        c = trend(60, 0.5)
        plus, minus, adx = ind.dmi([x.high for x in c], [x.low for x in c], [x.close for x in c], 14, 14)
        self.assertTrue(math.isnan(plus[5]) and math.isnan(adx[20]))
        self.assertFalse(math.isnan(adx[-1]))


class ConfirmationTests(unittest.TestCase):
    CFG = StrategyConfig(confirm=True)

    def test_uptrend_confirms_longs_only(self):
        long_ok, short_ok = ind.confirmation(trend(400, +0.5), self.CFG)
        self.assertTrue(long_ok[-1])
        self.assertFalse(short_ok[-1])

    def test_downtrend_confirms_shorts_only(self):
        long_ok, short_ok = ind.confirmation(trend(400, -0.5), self.CFG)
        self.assertTrue(short_ok[-1])
        self.assertFalse(long_ok[-1])

    def test_flat_market_confirms_nothing(self):
        long_ok, short_ok = ind.confirmation(trend(400, 0.0, noise=0.5), self.CFG)
        self.assertFalse(long_ok[-1] or short_ok[-1])

    def test_nothing_is_confirmed_before_the_indicators_have_warmed_up(self):
        long_ok, short_ok = ind.confirmation(trend(400, +0.5), self.CFG)
        self.assertFalse(any(long_ok[:20]) or any(short_ok[:20]))

    def test_long_ema_check_can_be_switched_off(self):
        c = trend(400, +0.5)
        strict = ind.confirmation(c, StrategyConfig(confirm=True))[0]
        relaxed = ind.confirmation(c, StrategyConfig(confirm=True, confirm_long=0))[0]
        self.assertGreaterEqual(sum(relaxed), sum(strict))

    def test_filter_only_removes_signals(self):
        c = random_walk(1000, seed=3)
        raw = ind.analyse(c, StrategyConfig(sensitivity=0.6, braid=False))
        filt = ind.analyse(c, StrategyConfig(sensitivity=0.6, braid=False, confirm=True))
        long_ok, short_ok = ind.confirmation(c, StrategyConfig(confirm=True))
        self.assertLessEqual(sum(filt.buy), sum(raw.buy))
        self.assertLessEqual(sum(filt.sell), sum(raw.sell))
        for i in range(len(c)):
            if filt.buy[i]:
                self.assertTrue(raw.buy[i] and long_ok[i])
            if filt.sell[i]:
                self.assertTrue(raw.sell[i] and short_ok[i])
            if raw.buy[i] and long_ok[i]:
                self.assertTrue(filt.buy[i])      # nothing that passes is lost

    def test_off_by_default_changes_nothing(self):
        c = random_walk(600, seed=4)
        a = ind.analyse(c, StrategyConfig(sensitivity=0.6))
        b = ind.analyse(c, StrategyConfig(sensitivity=0.6, confirm=False))
        self.assertEqual((a.buy, a.sell), (b.buy, b.sell))
        self.assertFalse(StrategyConfig().confirm)


class ConfigTests(unittest.TestCase):
    BASE = {"pairs": [{"exchange": "binance", "symbol": "BTCUSDT"}]}

    def test_settings_are_accepted(self):
        cfg = parse_config({**self.BASE, "strategy": {"confirm": True, "confirm_fast": 10, "confirm_slow": 30, "confirm_long": 0}})
        self.assertTrue(cfg.strategy.confirm)
        self.assertEqual((cfg.strategy.confirm_fast, cfg.strategy.confirm_slow, cfg.strategy.confirm_long), (10, 30, 0))

    def test_bad_settings_are_rejected(self):
        for bad in ({"confirm": "yes"}, {"confirm": True, "confirm_fast": 60, "confirm_slow": 55},
                    {"confirm": True, "confirm_rsi": 0}, {"confirm": True, "confirm_long": -1}):
            with self.assertRaises(ConfigError, msg=str(bad)):
                parse_config({**self.BASE, "strategy": bad})

    def test_example_configs_have_it_off(self):
        import json, os
        for name in ("config.example.json", "config.futures.example.json", "config.top20.example.json"):
            raw = json.load(open(os.path.join(os.path.dirname(__file__), "..", name)))
            self.assertFalse(parse_config(raw).strategy.confirm)


if __name__ == "__main__":
    unittest.main()
