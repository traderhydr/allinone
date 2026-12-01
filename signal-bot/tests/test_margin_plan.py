"""The 'what it is going to be' figures in pulse-signals.pine's panel, transliterated into Python and checked
against what the backtester books when price actually follows each scenario."""
import unittest

from signal_bot.backtest import run_backtest
from signal_bot.config import parse_config
from signal_bot.exchanges import Candle
from signal_bot.indicators import Analysis
from tests.helpers import TF, flat

ENTRY = 100.0   # ATR 2: stop 97, targets 102 / 104 / 106
FEE = 0.10


def plan_like_the_pine_panel(be, sp1w, sp2w, entry=ENTRY, sl=97.0, tps=(102.0, 104.0, 106.0), direction=1):
    sp3w = 1 - sp1w - sp2w
    pct = lambda px: direction * (px - entry) / entry * 100
    pTP1, pTP2, pTP3, pSL = pct(tps[0]), pct(tps[1]), pct(tps[2]), pct(sl)
    g_stop = pSL
    g_tp1 = sp1w * pTP1 + (0.0 if be else (1 - sp1w) * pSL)
    g_tp2 = sp1w * pTP1 + sp2w * pTP2 + (0.0 if be else sp3w * pSL)
    g_tp3 = sp1w * pTP1 + sp2w * pTP2 + sp3w * pTP3
    return [g - FEE for g in (g_stop, g_tp1, g_tp2, g_tp3)]


def money(margin, lev, pct):
    return margin * lev * pct / 100


def booked(path, be, split, direction=1):
    base = flat(10)
    candles = base + [Candle(base[-1].ts + (k + 1) * TF, 100, h, l, c, 1) for k, (h, l, c) in enumerate(path)]
    analysis = Analysis([i == 10 and direction == 1 for i in range(len(candles))],
                        [i == 10 and direction == -1 for i in range(len(candles))], [2.0] * len(candles))
    cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "X"}], "round_trip_fee_pct": FEE, "min_tp1_fee_ratio": 0,
                        "strategy": {"be_after_tp1": be}})
    results, _ = run_backtest(candles, analysis, cfg, TF, split, fee_side_pct=FEE / 2)
    assert len(results) == 1, results
    return results[0].net_pct


# price paths that make a long from 100 end in each of the four ways (stop 97, targets 102 / 104 / 106)
PATHS = {
    "stop": [(100.5, 99.5, 100), (100.5, 96.5, 97)],
    "tp1_then_stop": [(100.5, 99.5, 100), (102.5, 99.5, 101), (101, 96.5, 97)],      # back through the entry and on to the stop
    "tp2_then_stop": [(100.5, 99.5, 100), (104.5, 99.5, 103), (103, 96.5, 97)],
    "tp3": [(100.5, 99.5, 100), (106.5, 99.5, 106)],
}


class PanelProjectionMatchesTheBacktester(unittest.TestCase):
    def check(self, be, sp1, sp2):
        split = (sp1, sp2, 1 - sp1 - sp2)
        plan = plan_like_the_pine_panel(be, sp1, sp2)
        for (name, path), projected in zip(PATHS.items(), plan):
            self.assertAlmostEqual(booked(path, be, split), projected, places=9, msg=f"{name} be={be} split={split}")

    def test_stop_moved_to_entry_after_tp1(self):
        self.check(True, 1 / 3, 1 / 3)
        self.check(True, 0.5, 0.3)

    def test_stop_stays_where_it_was(self):
        self.check(False, 1 / 3, 1 / 3)
        self.check(False, 0.25, 0.25)

    def test_money_for_a_margin(self):
        # 100 margin at 15x = 1500 position; a result of -3.1% of the position is -46.50, +3.9% is +58.50
        plan = plan_like_the_pine_panel(True, 1 / 3, 1 / 3)
        self.assertAlmostEqual(money(100, 15, plan[0]), -46.5)
        self.assertAlmostEqual(money(100, 15, plan[3]), 58.5)
        self.assertAlmostEqual(money(100, 15, plan[1]), 100 * 15 * (2 / 3 - 0.1) / 100)   # TP1 third, rest out at the entry

    def test_known_numbers_for_the_default_levels(self):
        self.assertEqual([round(x, 4) for x in plan_like_the_pine_panel(True, 1 / 3, 1 / 3)], [-3.1, 0.5667, 1.9, 3.9])
        self.assertEqual([round(x, 4) for x in plan_like_the_pine_panel(False, 1 / 3, 1 / 3)], [-3.1, -1.4333, 0.9, 3.9])


if __name__ == "__main__":
    unittest.main()
