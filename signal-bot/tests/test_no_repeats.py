import copy
import json
import os
import tempfile
import unittest
from unittest import mock

from signal_bot import runner
from signal_bot.indicators import Analysis
from signal_bot.config import parse_config
from signal_bot.notifier import NotifyError
from tests.helpers import TF, flat
from tests.test_runner_notifier import fake_analyse_factory, series

CFG = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTC-USDT"}], "timeframes": ["15m"], "follow_ups": True, "max_signal_age_bars": 100})
KEY = "k"


def run(candles, state, send, buy_at=(), sell_at=(), cfg=CFG, save=None):
    with mock.patch.object(runner, "analyse", fake_analyse_factory(set(buy_at), set(sell_at))):
        return runner.process_series(KEY, "BTC-USDT", "15m", "Binance Futures", candles, state, cfg, send, 0, save)


def started():
    state = {}
    run(flat(100), state, lambda m: None)  # first sight: records the latest candle, sends nothing
    return state


class FlakySender:
    """Delivers messages, but raises NotifyError on the call numbers listed in `fail_on` (1-based)."""

    def __init__(self, fail_on=()):
        self.fail_on, self.calls, self.delivered = set(fail_on), 0, []

    def __call__(self, text):
        self.calls += 1
        if self.calls in self.fail_on:
            raise NotifyError("telegram down")
        self.delivered.append(text)


class SameDirectionTests(unittest.TestCase):
    def test_second_buy_while_long_is_open_is_ignored(self):
        state, out = started(), []
        run(series([(100.5, 99.5), (100.5, 99.5), (100.5, 99.5)]), state, out.append, buy_at={100, 102})
        self.assertEqual(sum("LONG" in m for m in out), 1)
        self.assertEqual(state[KEY]["trade"]["entry_ts"], series([(0, 0)] * 1)[100].ts)  # still the first trade

    def test_same_direction_is_allowed_again_once_the_trade_closed(self):
        state, out = started(), []
        # BUY, stop-out candle, BUY again -> two trades are legitimate
        run(series([(100.5, 99.5), (101, 96), (100.5, 99.5)]), state, out.append, buy_at={100, 102})
        self.assertEqual(sum("LONG" in m for m in out), 2)

    def test_opposite_signal_still_reverses(self):
        state, out = started(), []
        run(series([(100.5, 99.5), (100.5, 99.5)]), state, out.append, buy_at={100}, sell_at={101})
        self.assertEqual([("LONG" in m, "SHORT" in m) for m in out], [(True, False), (False, True)])

    def test_cooldown_blocks_signals_right_after_the_previous_one(self):
        cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTC-USDT"}], "cooldown_bars": 3, "max_signal_age_bars": 100})
        state, out = started(), []
        # BUY at 100, opposite SELL at 101 (inside cooldown, ignored), SELL at 104 (3 bars later, allowed)
        run(series([(100.5, 99.5)] * 5), state, out.append, buy_at={100}, sell_at={101, 104}, cfg=cfg)
        self.assertEqual([("LONG" in m, "SHORT" in m) for m in out], [(True, False), (False, True)])

    def test_cooldown_validation(self):
        from signal_bot.config import ConfigError
        with self.assertRaises(ConfigError):
            parse_config({"pairs": [{"exchange": "binance", "symbol": "X"}], "cooldown_bars": -1})


class StaleSignalTests(unittest.TestCase):
    """After downtime the bot must not post old signals: an auto-trading bot reading the channel would
    enter at a price from hours ago."""
    DEFAULT = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTC-USDT"}], "follow_ups": True})  # max age 1 bar

    def test_default_is_one_candle(self):
        self.assertEqual(self.DEFAULT.max_signal_age_bars, 1)

    def test_old_signals_are_skipped_but_the_newest_is_posted(self):
        state, out = started(), []
        # bot was down for 6 candles: signals on candles 100 (5 bars old) and 103 (2 bars old); 105 is the newest
        run(series([(100.5, 99.5)] * 6), state, out.append, buy_at={100}, sell_at={103}, cfg=self.DEFAULT)
        self.assertEqual(len(out), 0)                        # both are older than one candle
        out = []
        state = started()
        run(series([(100.5, 99.5)] * 6), state, out.append, buy_at={100, 105}, cfg=self.DEFAULT)
        self.assertEqual(len(out), 1)                        # only the newest candle's signal
        self.assertEqual(state[KEY]["trade"]["entry_ts"], series([(0, 0)] * 6)[105].ts)

    def test_one_candle_old_is_still_allowed(self):
        state, out = started(), []
        run(series([(100.5, 99.5), (100.5, 99.5)]), state, out.append, buy_at={100}, cfg=self.DEFAULT)
        self.assertEqual(len(out), 1)

    def test_stale_signal_does_not_open_a_phantom_trade(self):
        state, out = started(), []
        run(series([(100.5, 99.5)] * 5), state, out.append, buy_at={101}, cfg=self.DEFAULT)
        self.assertIsNone(state[KEY]["trade"])               # nothing was posted, so nothing is tracked
        run(series([(100.5, 99.5)] * 5), state, out.append, buy_at={101}, cfg=self.DEFAULT)
        self.assertEqual(out, [])

    def test_a_removed_symbol_that_comes_back_does_not_replay_old_signals(self):
        old = {"k": {"last_ts": 0, "trade": None}}           # state left over from long ago
        out = []
        run(series([(100.5, 99.5)] * 3), old, out.append, buy_at={30, 60, 90}, cfg=self.DEFAULT)
        self.assertEqual(out, [])

    def test_queued_signal_that_became_stale_is_dropped_and_its_trade_forgotten(self):
        slot = {"trade": {"entry_ts": 1000, "dir": 1}, "outbox": [
            {"text": "OLD SIGNAL", "ts": 1000, "signal": True},
            {"text": "a target message", "ts": 1000, "signal": False},
        ]}
        sent = []
        n = runner.flush_outbox(slot, sent.append, None, now_ms=10_000_000, max_age_ms=1_000_000)
        self.assertEqual(sent, ["a target message"])         # events are never dropped
        self.assertIsNone(slot["trade"])
        self.assertEqual(n, 1)

    def test_fresh_queued_signal_is_sent_and_old_string_items_still_work(self):
        slot = {"outbox": [{"text": "FRESH", "ts": 9_500_000, "signal": True}, "legacy text"]}
        sent = []
        runner.flush_outbox(slot, sent.append, None, now_ms=10_000_000, max_age_ms=1_000_000)
        self.assertEqual(sent, ["FRESH", "legacy text"])

    def test_config_validation(self):
        from signal_bot.config import ConfigError
        with self.assertRaises(ConfigError):
            parse_config({"pairs": [{"exchange": "binance", "symbol": "X"}], "max_signal_age_bars": -1})


class FollowUpSwitchTests(unittest.TestCase):
    OFF = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTC-USDT"}], "max_signal_age_bars": 100})  # follow_ups defaults to off

    def test_only_the_signal_is_posted_when_follow_ups_are_off(self):
        state, out = started(), []
        run(series([(100.5, 99.5), (102.5, 99), (104.5, 100), (106.5, 100)]), state, out.append, buy_at={100}, cfg=self.OFF)
        self.assertEqual(len(out), 1)
        self.assertIn("LONG", out[0])
        self.assertIsNone(state[KEY]["trade"])          # the bot still followed the trade to TP3

    def test_repeat_protection_still_works_when_follow_ups_are_off(self):
        state, out = started(), []
        run(series([(100.5, 99.5), (100.5, 99.5), (100.5, 99.5)]), state, out.append, buy_at={100, 102}, cfg=self.OFF)
        self.assertEqual(len(out), 1)                    # second BUY ignored: the first trade is still open
        out2 = []
        run(series([(100.5, 99.5), (101, 96), (100.5, 99.5)]), started(), out2.append, buy_at={100, 102}, cfg=self.OFF)
        self.assertEqual(len(out2), 2)                   # stopped out in between, so a new BUY is a new trade


class LiquidationRuleTests(unittest.TestCase):
    """ATR 5 on a price of 100 puts the stop 7.5% away, past the ~6.2% liquidation estimate at 15x."""

    @staticmethod
    def wide_atr(candles, c):
        n = len(candles)
        return Analysis([i == 100 for i in range(n)], [False] * n, [5.0] * n)

    def run_with(self, **extra):
        cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTC-USDT"}], "max_signal_age_bars": 100, **extra})
        state, out = started(), []
        with mock.patch.object(runner, "analyse", self.wide_atr):
            runner.process_series(KEY, "BTCUSDT", "15m", "v", series([(100.5, 99.5)]), state, cfg, out.append)
        return state, out

    def test_signal_is_skipped_by_default_and_the_reason_is_logged(self):
        with self.assertLogs("signal_bot", "INFO") as logs:
            state, out = self.run_with()
        self.assertEqual(out, [])
        self.assertIsNone(state[KEY]["trade"])
        self.assertTrue(any("beyond the estimated liquidation" in line for line in logs.output))

    def test_it_can_be_switched_off(self):
        state, out = self.run_with(skip_stop_beyond_liquidation=False)
        self.assertEqual(len(out), 1)
        self.assertNotIn("liquidation", out[0])           # the channel text never carries it

    def test_no_check_without_leverage(self):
        self.assertEqual(len(self.run_with(leverage=None)[1]), 1)


class FeeRuleTests(unittest.TestCase):
    """ATR 0.05 on a price of 100: TP1 is only 0.05% away, below the 0.10% round-trip fee."""

    @staticmethod
    def tiny_atr(candles, c):
        n = len(candles)
        return Analysis([i == 100 for i in range(n)], [False] * n, [0.05] * n)

    def run_with(self, **extra):
        cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTC-USDT"}], "max_signal_age_bars": 100, **extra})
        state, out = started(), []
        with mock.patch.object(runner, "analyse", self.tiny_atr):
            runner.process_series(KEY, "BTCUSDT", "15m", "v", series([(100.5, 99.5)]), state, cfg, out.append)
        return state, out

    def test_signal_whose_tp1_cannot_pay_the_fees_is_skipped(self):
        with self.assertLogs("signal_bot", "INFO") as logs:
            state, out = self.run_with()
        self.assertEqual(out, [])
        self.assertIsNone(state[KEY]["trade"])
        self.assertIsNone(state[KEY].get("last_signal_ts"))   # a skipped signal does not start a cooldown
        self.assertTrue(any("could not even pay the fees" in line for line in logs.output))

    def test_off_when_the_ratio_is_zero(self):
        self.assertEqual(len(self.run_with(min_tp1_fee_ratio=0)[1]), 1)

    def test_a_higher_fee_or_ratio_is_stricter(self):
        ok = self.run_with(round_trip_fee_pct=0.04)            # TP1 0.05% >= 0.04%
        self.assertEqual(len(ok[1]), 1)
        with self.assertLogs("signal_bot", "INFO"):
            self.assertEqual(self.run_with(round_trip_fee_pct=0.04, min_tp1_fee_ratio=2)[1], [])

    def test_hit_chance_statistics_use_the_same_rules(self):
        from signal_bot.chances import simulate
        c = candles_for_sim()
        cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "X"}]})
        an = Analysis([i == 100 for i in range(len(c))], [False] * len(c), [0.05] * len(c))
        self.assertEqual(simulate(c, an, cfg, TF), [])


def candles_for_sim():
    return series([(100.5, 99.5), (103, 99.99), (110, 100)])


class RobustnessTests(unittest.TestCase):
    CFG2 = parse_config({"pairs": [{"exchange": "binance", "symbol": "BADUSDT"}, {"exchange": "binance", "symbol": "GOODUSDT"}]})

    class Mixed:
        label = "Fake"

        def __init__(self, bad_exc):
            self.bad_exc = bad_exc

        def candles(self, symbol, tf, limit):
            if symbol == "BADUSDT":
                raise self.bad_exc
            return flat(100)

    def run_pass(self, exc, backoff=None):
        state = {}
        backoff = {} if backoff is None else backoff
        runner.run_pass(self.CFG2, state, lambda m: None, clients={("binance", None): self.Mixed(exc)}, now_ms=0, backoff=backoff)
        return state, backoff

    def test_unexpected_exceptions_are_contained_and_other_series_still_run(self):
        for exc in (ValueError("bad float"), KeyError("x"), OSError("socket reset"), ZeroDivisionError()):
            with self.assertLogs("signal_bot", "ERROR"):
                state, backoff = self.run_pass(exc)
            self.assertEqual(list(state), ["binance:-:GOODUSDT:15m"], msg=repr(exc))
            self.assertEqual(backoff["binance:-:BADUSDT:15m"][0], 1)

    def test_rate_limit_pauses_the_whole_exchange(self):
        from signal_bot.exchanges import RateLimited
        with self.assertLogs("signal_bot", "ERROR"):
            state, backoff = self.run_pass(RateLimited("HTTP 429", 120))
        self.assertEqual(state, {})                                # GOODUSDT was never asked
        self.assertEqual(backoff[("pause", ("binance", None))][1], 120_000)

    def test_a_stop_request_ends_the_pass_early(self):
        state = {}
        runner.run_pass(self.CFG2, state, lambda m: None, clients={("binance", None): self.Mixed(ValueError())}, now_ms=0,
                        backoff={}, should_stop=lambda: True)
        self.assertEqual(state, {})


class PruneStateTests(unittest.TestCase):
    def test_removed_series_are_forgotten(self):
        cfg = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTCUSDT"}]})
        state = {"binance:-:BTCUSDT:15m": {"last_ts": 1}, "binance:-:OLDUSDT:15m": {"last_ts": 1, "outbox": [{"text": "x", "ts": 1, "signal": True}]}}
        self.assertEqual(runner.prune_state(state, cfg), ["binance:-:OLDUSDT:15m"])
        self.assertEqual(list(state), ["binance:-:BTCUSDT:15m"])
        self.assertEqual(runner.series_keys(cfg), ["binance:-:BTCUSDT:15m"])


class DeliveryTests(unittest.TestCase):
    def test_failed_send_is_kept_and_delivered_exactly_once_later(self):
        state = started()
        candles = series([(100.5, 99.5), (102.5, 99), (104.5, 100)])  # BUY, TP1, TP2
        sender = FlakySender(fail_on={2})                               # BUY ok, TP1 fails
        with self.assertRaises(NotifyError):
            run(candles, state, sender, buy_at={100})
        self.assertEqual(len(sender.delivered), 1)
        self.assertEqual(len(state[KEY]["outbox"]), 2)                  # TP1 and TP2 still queued, in order

        # next pass: nothing new on the exchange, the queue is flushed first
        cfg_pairs = parse_config({"pairs": [{"exchange": "binance", "symbol": "BTC-USDT"}]})
        key = "binance:-:BTC-USDT:15m"
        state[key] = state.pop(KEY)
        client = mock.Mock(label="Binance Futures", candles=mock.Mock(return_value=candles))
        with mock.patch.object(runner, "analyse", fake_analyse_factory({100})):
            runner.run_pass(cfg_pairs, state, sender, clients={("binance", None): client}, now_ms=0, backoff={})
        texts = sender.delivered
        self.assertEqual([("LONG" in m, "TP1 hit" in m, "TP2 hit" in m) for m in texts],
                         [(True, False, False), (False, True, False), (False, False, True)])
        self.assertEqual(state[key]["outbox"], [])
        with mock.patch.object(runner, "analyse", fake_analyse_factory({100})):
            runner.run_pass(cfg_pairs, state, sender, clients={("binance", None): client}, now_ms=10**12, backoff={})
        self.assertEqual(len(sender.delivered), 3)                      # nothing is sent a second time

    def test_state_is_saved_before_anything_is_sent_and_after_each_delivery(self):
        state, snapshots = started(), []
        sender = FlakySender()

        def save():
            snapshots.append(copy.deepcopy(state[KEY]))
        run(series([(100.5, 99.5), (102.5, 99)]), state, sender, buy_at={100}, save=save)
        # first save happens before delivery: it already holds both messages and the advanced last_ts
        self.assertEqual(len(snapshots[0]["outbox"]), 2)
        self.assertEqual(snapshots[0]["last_ts"], series([(0, 0)] * 2)[101].ts)
        self.assertEqual([len(x["outbox"]) for x in snapshots], [2, 1, 0])

    def test_restart_after_a_crash_resumes_the_outbox_without_duplicates(self):
        state, delivered = started(), []

        def dying_send(text):
            if len(delivered) == 1:
                raise KeyboardInterrupt           # process killed while the 2nd message is being sent
            delivered.append(text)

        persisted = {}

        def save():
            persisted["state"] = json.dumps(state)
        with self.assertRaises(KeyboardInterrupt):
            run(series([(100.5, 99.5), (102.5, 99)]), state, dying_send, buy_at={100}, save=save)

        restarted = json.loads(persisted["state"])                       # what state.json held at the crash
        self.assertEqual(len(restarted[KEY]["outbox"]), 1)
        runner.flush_outbox(restarted[KEY], delivered.append)
        self.assertEqual(len(delivered), 2)                              # BUY once, TP1 once
        self.assertEqual(sum("LONG" in m for m in delivered), 1)

    def test_nothing_is_lost_when_telegram_fails_on_a_stop_message(self):
        state = started()
        sender = FlakySender(fail_on={2})
        with self.assertRaises(NotifyError):
            run(series([(100.5, 99.5), (101, 96)]), state, sender, buy_at={100})      # BUY ok, stop fails
        self.assertIsNone(state[KEY]["trade"])                           # trade is closed in state...
        self.assertEqual(len(state[KEY]["outbox"]), 1)                   # ...and its message is still queued
        runner.flush_outbox(state[KEY], sender)
        self.assertIn("Stop hit", sender.delivered[-1])


class LockTests(unittest.TestCase):
    @unittest.skipIf(runner.fcntl is None, "needs fcntl")
    def test_second_instance_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "state.json.lock")
            first = runner.acquire_lock(path)
            self.assertIsNotNone(first)
            self.assertIsNone(runner.acquire_lock(path))
            first.close()
            again = runner.acquire_lock(path)
            self.assertIsNotNone(again)
            again.close()

    @unittest.skipIf(runner.fcntl is None, "needs fcntl")
    def test_main_exits_with_3_when_already_running(self):
        with tempfile.TemporaryDirectory() as d:
            cfg_path = os.path.join(d, "config.json")
            json.dump({"pairs": [{"exchange": "binance", "symbol": "BTC-USDT"}]}, open(cfg_path, "w"))
            holder = runner.acquire_lock(os.path.join(d, "state.json.lock"))
            with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "c"}):
                self.assertEqual(runner.main(["--config", cfg_path, "--once"]), 3)
                # a dry run does not need the lock, so it may run next to the service
                with mock.patch.object(runner, "run_pass", return_value=0):
                    self.assertEqual(runner.main(["--config", cfg_path, "--once", "--dry-run"]), 0)
            holder.close()


if __name__ == "__main__":
    unittest.main()
