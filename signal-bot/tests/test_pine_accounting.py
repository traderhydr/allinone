"""The past-trades bookkeeping in pulse-signals.pine, transliterated line by line into Python and checked against
the backtester. The Pine file itself cannot run here, so this guards the *design* of the accounting (shares closed at
each target, the stop, the stop moved to entry, the close on an opposite signal, the fee) against a second,
independently written implementation."""
import unittest

from signal_bot import rules
from signal_bot.backtest import run_backtest
from signal_bot.config import parse_config
from signal_bot.indicators import analyse
from tests.helpers import TF, random_walk


def pine_accounting(candles, analysis, cfg, split1, split2, fee_pct):
    """Mirrors the Pine code: management first (stop, then TP1, TP2, TP3), then the new signal."""
    sp1w = min(split1, 100) / 100
    sp2w = min(split2, 100 - min(split1, 100)) / 100
    records = []                                   # (entry_ts, net, why)
    t_open, t_dir, t_entry, t_sl, t_tps = False, 0, 0.0, 0.0, (0, 0, 0)
    t_h = [False] * 3
    gross, left, t_bar, last_sig, entry_ts = 0.0, 1.0, None, None, None
    be = cfg.strategy.be_after_tp1
    for i, c in enumerate(candles):
        if t_open and i > t_bar:
            eff_sl = t_entry if (be and t_h[0]) else t_sl
            stopped = c.low <= eff_sl if t_dir == 1 else c.high >= eff_sl
            if stopped:
                gross += left * t_dir * (eff_sl - t_entry) / t_entry * 100
                records.append((entry_ts, gross - fee_pct, "Stop"))
                t_open = False
            else:
                if not t_h[0] and (c.high >= t_tps[0] if t_dir == 1 else c.low <= t_tps[0]):
                    t_h[0] = True
                    gross += sp1w * t_dir * (t_tps[0] - t_entry) / t_entry * 100
                    left -= sp1w
                if not t_h[1] and (c.high >= t_tps[1] if t_dir == 1 else c.low <= t_tps[1]):
                    t_h[1] = True
                    gross += sp2w * t_dir * (t_tps[1] - t_entry) / t_entry * 100
                    left -= sp2w
                if not t_h[2] and (c.high >= t_tps[2] if t_dir == 1 else c.low <= t_tps[2]):
                    t_h[2] = True
                    gross += left * t_dir * (t_tps[2] - t_entry) / t_entry * 100
                    records.append((entry_ts, gross - fee_pct, "TP3"))
                    t_open = False
        if analysis.buy[i] or analysis.sell[i]:
            d = 1 if analysis.buy[i] else -1
            lv = rules.new_levels(t_dir if t_open else None, last_sig, c.ts, c.close, d, analysis.atr[i], cfg, TF)
            if lv:
                if t_open:                          # opposite signal: leave the old trade at this close
                    gross += left * t_dir * (c.close - t_entry) / t_entry * 100
                    records.append((entry_ts, gross - fee_pct, "Reversed"))
                gross, left = 0.0, 1.0
                t_open, t_dir, t_entry, t_sl, t_tps = True, d, lv.entry, lv.sl, lv.tps
                t_h, t_bar, last_sig, entry_ts = [False] * 3, i, c.ts, c.ts
    return records


class PineAccountingMatchesTheBacktester(unittest.TestCase):
    def compare(self, seed, be=False, fee=0.10, split=(33.3, 33.3), vol=0.004):
        cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "X"}], "strategy": {"sensitivity": 0.6, "be_after_tp1": be},
                            "round_trip_fee_pct": fee, "min_tp1_fee_ratio": 0})
        candles = random_walk(2500, seed=seed)
        an = analyse(candles, cfg.strategy)
        pine = pine_accounting(candles, an, cfg, split[0], split[1], fee)
        split3 = 100 - split[0] - split[1]
        bt, _ = run_backtest(candles, an, cfg, TF, split=(split[0] / 100, split[1] / 100, split3 / 100), fee_side_pct=fee / 2, slip_side_pct=0.0)
        self.assertGreater(len(bt), 20, "the comparison needs a meaningful number of trades")
        self.assertEqual(len(pine), len(bt))
        why = {"stop": "Stop", "tp3": "TP3", "reversal": "Reversed"}
        for (ts, net, w), r in zip(pine, bt):
            self.assertEqual(ts, r.entry_ts)
            self.assertEqual(w, why[r.reason])
            self.assertAlmostEqual(net, r.net_pct, places=9)

    def test_default_thirds(self):
        for seed in (1, 2, 3):
            self.compare(seed)

    def test_stop_moved_to_entry_after_tp1(self):
        for seed in (4, 5):
            self.compare(seed, be=True)

    def test_other_splits_and_fees(self):
        self.compare(6, fee=0.2, split=(50, 30))
        self.compare(7, fee=0.0, split=(100, 0))
        self.compare(8, split=(0, 0))                 # everything rides to TP3 or the stop


if __name__ == "__main__":
    unittest.main()
