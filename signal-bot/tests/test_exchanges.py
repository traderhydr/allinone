import unittest
from unittest import mock

from signal_bot import exchanges
from signal_bot.exchanges import BinanceClient, BlofinClient, ExchangeError

NOW = 1_700_000_000_000


class BinanceTests(unittest.TestCase):
    def test_parses_and_drops_unclosed_candle(self):
        rows = [
            [NOW - 3_000_000, "10", "12", "9", "11", "5", NOW - 2_100_001, "0", 1, "0", "0", "0"],
            [NOW - 2_100_000, "11", "13", "10", "12", "6", NOW - 1_200_001, "0", 1, "0", "0", "0"],
            [NOW - 1_200_000, "12", "14", "11", "13", "7", NOW + 1, "0", 1, "0", "0", "0"],  # still forming
        ]
        with mock.patch.object(exchanges, "http_get_json", return_value=rows) as get:
            out = BinanceClient("futures").candles("btc-usdt", "15m", 500, now_ms=NOW)
        url = get.call_args[0][0]
        self.assertTrue(url.startswith("https://fapi.binance.com/fapi/v1/klines?symbol=BTCUSDT&interval=15m&limit=500"))
        self.assertEqual(len(out), 2)
        self.assertEqual((out[0].open, out[0].high, out[0].low, out[0].close, out[0].volume), (10.0, 12.0, 9.0, 11.0, 5.0))
        self.assertLess(out[0].ts, out[1].ts)

    def test_spot_endpoint_and_limit_cap(self):
        with mock.patch.object(exchanges, "http_get_json", return_value=[]) as get:
            BinanceClient("spot").candles("ETHUSDT", "1h", 5000, now_ms=NOW)
        self.assertTrue(get.call_args[0][0].startswith("https://api.binance.com/api/v3/klines?symbol=ETHUSDT&interval=1h&limit=1000"))

    def test_error_payload(self):
        with mock.patch.object(exchanges, "http_get_json", return_value={"code": -1121, "msg": "Invalid symbol."}):
            with self.assertRaises(ExchangeError):
                BinanceClient().candles("NOPE", "15m")

    def test_bad_market_and_timeframe(self):
        with self.assertRaises(ExchangeError):
            BinanceClient("margin")
        with self.assertRaises(ExchangeError):
            BinanceClient().candles("BTCUSDT", "7m")


class BlofinTests(unittest.TestCase):
    BODY = {"code": "0", "msg": "success", "data": [
        ["1700000900000", "13", "14", "12", "13.5", "9", "9", "9", "0"],  # newest, unconfirmed
        ["1700000000000", "12", "13", "11", "12.5", "8", "8", "8", "1"],
        ["1699999100000", "11", "12", "10", "11.5", "7", "7", "7", "1"],
    ]}

    def test_parses_sorts_and_drops_unconfirmed(self):
        with mock.patch.object(exchanges, "http_get_json", return_value=self.BODY) as get:
            out = BlofinClient().candles("BTCUSDT", "1h", 300)
        url = get.call_args[0][0]
        self.assertIn("instId=BTC-USDT", url)
        self.assertIn("bar=1H", url)
        self.assertIn("limit=300", url)
        self.assertEqual([c.ts for c in out], [1699999100000, 1700000000000])
        self.assertEqual(out[1].close, 12.5)

    def test_api_error(self):
        with mock.patch.object(exchanges, "http_get_json", return_value={"code": "51001", "msg": "Instrument ID does not exist"}):
            with self.assertRaisesRegex(ExchangeError, "Instrument ID"):
                BlofinClient().candles("BTC-USDT", "15m")

    def test_symbol_mapping(self):
        self.assertEqual(BlofinClient.native_symbol("btcusdt"), "BTC-USDT")
        self.assertEqual(BlofinClient.native_symbol("eth/usdt"), "ETH-USDT")
        self.assertEqual(BlofinClient.native_symbol("SOL-USDT"), "SOL-USDT")


class HardeningTests(unittest.TestCase):
    def test_clean_candles_drops_the_impossible_and_sorts(self):
        good = exchanges.Candle(2000, 10, 12, 9, 11, 5)
        rows = [good, exchanges.Candle(1000, 10, 12, 9, 11, 5),
                exchanges.Candle(2000, 10, 12, 9, 11, 5),              # duplicate timestamp
                exchanges.Candle(3000, 10, 9, 11, 10, 5),              # high below low
                exchanges.Candle(4000, float("nan"), 12, 9, 11, 5),    # not a number
                exchanges.Candle(5000, 0, 12, 0, 11, 5),               # zero price
                exchanges.Candle(6000, 10, 12, 9, float("inf"), 5)]
        with self.assertLogs("signal_bot", "WARNING"):
            out = exchanges.clean_candles(rows)
        self.assertEqual([c.ts for c in out], [1000, 2000])

    def test_malformed_rows_become_an_exchange_error(self):
        with mock.patch.object(exchanges, "http_get_json", return_value=[[1, "x"]]):
            with self.assertRaisesRegex(ExchangeError, "malformed Binance"):
                BinanceClient().candles("BTCUSDT", "15m", now_ms=NOW)
        with mock.patch.object(exchanges, "http_get_json", return_value={"code": "0", "data": [["1700000000000", "a"]]}):
            with self.assertRaisesRegex(ExchangeError, "malformed BloFin"):
                BlofinClient().candles("BTC-USDT", "15m")

    def test_end_time_paging_parameters(self):
        with mock.patch.object(exchanges, "http_get_json", return_value=[]) as get:
            BinanceClient().candles("BTCUSDT", "15m", 1000, now_ms=NOW, end_ms=1699999999999)
        self.assertIn("&endTime=1699999999999", get.call_args[0][0])
        with mock.patch.object(exchanges, "http_get_json", return_value={"code": "0", "data": []}) as get:
            BlofinClient().candles("BTC-USDT", "15m", 100, end_ms=1699999999999)
        self.assertIn("&after=1700000000000", get.call_args[0][0])

    def test_rate_limit_is_not_retried_and_carries_retry_after(self):
        import io
        import urllib.error
        err = urllib.error.HTTPError("http://x", 429, "Too Many Requests", {"Retry-After": "42"}, io.BytesIO(b""))
        with mock.patch.object(exchanges.urllib.request, "urlopen", side_effect=err) as op, \
                mock.patch.object(exchanges.time, "sleep") as sleep:
            with self.assertRaises(exchanges.RateLimited) as cm:
                exchanges.http_get_json("https://x/y?z=1")
        self.assertEqual(cm.exception.retry_after, 42)
        self.assertEqual(op.call_count, 1)                    # no retry
        sleep.assert_not_called()
        err = urllib.error.HTTPError("http://x", 418, "teapot", {}, io.BytesIO(b""))
        with mock.patch.object(exchanges.urllib.request, "urlopen", side_effect=err):
            with self.assertRaises(exchanges.RateLimited) as cm:
                exchanges.http_get_json("https://x/y")
        self.assertEqual(cm.exception.retry_after, 300)        # an IP ban gets a long default

    def test_dropped_connections_and_bad_json_are_retried_then_reported(self):
        import http.client
        for exc in (ConnectionResetError("reset"), http.client.IncompleteRead(b"ab"), ValueError("not json")):
            with mock.patch.object(exchanges.urllib.request, "urlopen", side_effect=exc) as op, \
                    mock.patch.object(exchanges.time, "sleep"):
                with self.assertRaises(ExchangeError, msg=repr(exc)):
                    exchanges.http_get_json("https://x/y", retries=2)
            self.assertEqual(op.call_count, 2)

    def test_clock_offset_is_applied_and_cached(self):
        client = BinanceClient()
        with mock.patch.object(exchanges, "http_get_json", return_value={"serverTime": int(exchanges.time.time() * 1000) - 8000}) as get, \
                self.assertLogs("signal_bot", "WARNING") as logs:
            offset = client.clock_offset_ms()
        self.assertTrue(-8500 < offset < -7500)                # this machine's clock is 8 s ahead
        self.assertTrue(any("clock differs" in line for line in logs.output))
        self.assertEqual(client.clock_offset_ms(), offset)     # cached for an hour
        self.assertEqual(get.call_count, 1)

    def test_a_clock_that_runs_ahead_does_not_make_a_forming_candle_look_closed(self):
        client = BinanceClient()
        client._offset_ms, client._offset_checked = -8000, exchanges.time.time()   # machine is 8 s ahead of Binance
        real_now = int(exchanges.time.time() * 1000)
        close_time = real_now - 3000                           # closed 3 s ago by the local clock, 5 s from now by Binance's
        row = [close_time - 900_000 + 1, "10", "12", "9", "11", "5", close_time, "0", 1, "0", "0", "0"]
        with mock.patch.object(exchanges, "http_get_json", return_value=[row]):
            self.assertEqual(client.candles("BTCUSDT", "15m"), [])


class FactoryTests(unittest.TestCase):
    def test_make_client(self):
        self.assertEqual(exchanges.make_client("Binance", "spot").label, "Binance Spot")
        self.assertEqual(exchanges.make_client("blofin").label, "BloFin")
        with self.assertRaises(ExchangeError):
            exchanges.make_client("kraken")


if __name__ == "__main__":
    unittest.main()
