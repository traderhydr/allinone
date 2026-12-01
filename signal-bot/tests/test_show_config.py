import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO

from signal_bot import runner
from signal_bot.config import effective_settings, parse_config


class ShowConfigTests(unittest.TestCase):
    def test_marks_what_is_yours_and_what_is_a_default(self):
        raw = {"pairs": [{"exchange": "binance", "symbol": "BTCUSDT"}], "history": 800, "strategy": {"sensitivity": 5, "be_after_tp1": True}}
        rows = {n: (v, src) for n, v, src in effective_settings(raw, parse_config(raw))}
        self.assertEqual(rows["history"], ("800", "your config"))
        self.assertEqual(rows["strategy.sensitivity"], ("5", "your config"))
        self.assertEqual(rows["strategy.be_after_tp1"], ("True", "your config"))
        self.assertEqual(rows["min_tp1_fee_ratio"], ("1.0", "default"))
        self.assertEqual(rows["skip_stop_beyond_liquidation"], ("True", "default"))
        self.assertEqual(rows["strategy.long_signals"], ("True", "default"))
        self.assertEqual(rows["leverage"], ("Cross (15x)", "default"))
        self.assertEqual(rows["breakeven_statement"], ("(multi-line text)", "default"))

    def test_covers_every_strategy_setting_and_the_pairs(self):
        raw = {"pairs": [{"exchange": "binance", "symbol": s} for s in ("A", "B", "C", "D", "E", "F", "G", "H")]}
        names = [n for n, _, _ in effective_settings(raw, parse_config(raw))]
        for needed in ("pairs", "strategy.confirm", "strategy.short_signals", "show_chances", "cooldown_bars"):
            self.assertIn(needed, names)
        self.assertIn("8: A, B, C, D, E, F ...", effective_settings(raw, parse_config(raw))[0][1])

    def test_leverage_off_is_shown(self):
        raw = {"pairs": [{"exchange": "binance", "symbol": "A"}], "leverage": None}
        rows = {n: v for n, v, _ in effective_settings(raw, parse_config(raw))}
        self.assertEqual(rows["leverage"], "off")

    def test_cli_prints_a_table_and_exits_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.json")
            json.dump({"pairs": [{"exchange": "binance", "symbol": "BTCUSDT"}]}, open(path, "w"))
            buf = StringIO()
            with redirect_stdout(buf):
                rc = runner.main(["--config", path, "--show-config"])
        self.assertEqual(rc, 0)
        text = buf.getvalue()
        self.assertIn("min_tp1_fee_ratio", text)
        self.assertIn("(default: not in your config.json)", text)
        self.assertNotIn("TELEGRAM", text)


if __name__ == "__main__":
    unittest.main()
