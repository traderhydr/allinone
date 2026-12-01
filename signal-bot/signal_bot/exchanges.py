"""Public market-data clients for Binance (spot / USD-M futures) and BloFin (perpetual swaps).

Only public candle endpoints are used, so no exchange API keys are needed or accepted.
Every client returns *closed* candles only, oldest first.
"""
from __future__ import annotations

import http.client
import json
import logging
import math
import time
import urllib.error
import urllib.request
from typing import List, NamedTuple, Optional

TIMEFRAME_MS = {
    "1m": 60_000,
    "3m": 180_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "2h": 7_200_000,
    "4h": 14_400_000,
    "6h": 21_600_000,
    "12h": 43_200_000,
    "1d": 86_400_000,
}

BLOFIN_BAR = {
    "1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
    "1h": "1H", "2h": "2H", "4h": "4H", "6h": "6H", "12h": "12H", "1d": "1D",
}

USER_AGENT = "algo-signal-bot/0.2"
log = logging.getLogger("signal_bot")


class Candle(NamedTuple):
    ts: int  # open time, milliseconds
    open: float
    high: float
    low: float
    close: float
    volume: float


class ExchangeError(RuntimeError):
    pass


class RateLimited(ExchangeError):
    """HTTP 429 / 418: the exchange asked us to slow down. `retry_after` is in seconds."""

    def __init__(self, message: str, retry_after: float):
        super().__init__(message)
        self.retry_after = retry_after


def _retry_after(err: urllib.error.HTTPError, default: float) -> float:
    try:
        return max(1.0, float(err.headers.get("Retry-After", default)))
    except (TypeError, ValueError, AttributeError):
        return default


def http_get_json(url: str, timeout: float = 15.0, retries: int = 3):
    """GET a URL and decode JSON, retrying transient failures. Tests replace this function.

    Rate-limit answers (429, and Binance's 418 IP ban) are never retried here: hammering a limit that
    is already hit is how a temporary block turns into a ban. They raise RateLimited instead."""
    last: Optional[Exception] = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 451:
                raise ExchangeError("HTTP 451: this exchange blocks requests from this region/IP") from e
            if e.code in (400, 404):  # bad symbol / interval, retrying will not help
                raise ExchangeError(f"HTTP {e.code} from {url.split('?')[0]}: {e.reason}") from e
            if e.code in (418, 429):
                wait = _retry_after(e, 300.0 if e.code == 418 else 60.0)
                raise RateLimited(f"HTTP {e.code} rate limit from {url.split('?')[0]}", wait) from e
            last = e
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as e:
            last = e  # network trouble, a connection dropped mid-read, or a body that is not JSON
        time.sleep(1.5 * (attempt + 1))
    raise ExchangeError(f"request failed after {retries} attempts: {type(last).__name__}: {last}")


def clean_candles(rows: List[Candle]) -> List[Candle]:
    """Oldest first, one candle per timestamp, and nothing impossible (non-finite or non-positive prices,
    a high below the low or outside the body). Bad rows are dropped rather than fed to the indicators."""
    out: List[Candle] = []
    seen = set()
    dropped = 0
    for c in sorted(rows, key=lambda r: r.ts):
        prices = (c.open, c.high, c.low, c.close)
        ok = (all(math.isfinite(x) for x in prices) and math.isfinite(c.volume) and min(prices) > 0
              and c.high >= max(c.open, c.close, c.low) and c.low <= min(c.open, c.close, c.high))
        if c.ts in seen or not ok:
            dropped += 1
            continue
        seen.add(c.ts)
        out.append(c)
    if dropped:
        log.warning("dropped %d invalid or duplicate candle(s)", dropped)
    return out


def _check_tf(timeframe: str) -> None:
    if timeframe not in TIMEFRAME_MS:
        raise ExchangeError(f"unsupported timeframe {timeframe!r}; use one of {', '.join(TIMEFRAME_MS)}")


class BinanceClient:
    CLOCK_CHECK_EVERY_S = 3600
    CLOCK_WARN_MS = 5000

    def __init__(self, market: str = "futures"):
        if market not in ("spot", "futures"):
            raise ExchangeError("binance market must be 'spot' or 'futures'")
        self.market = market
        if market == "futures":
            self.base, self.path, self.max_limit = "https://fapi.binance.com", "/fapi/v1/klines", 1500
            self.time_path = "/fapi/v1/time"
        else:
            self.base, self.path, self.max_limit = "https://api.binance.com", "/api/v3/klines", 1000
            self.time_path = "/api/v3/time"
        self._offset_ms = 0
        self._offset_checked = 0.0

    @property
    def label(self) -> str:
        return "Binance Futures" if self.market == "futures" else "Binance Spot"

    @staticmethod
    def native_symbol(symbol: str) -> str:
        return symbol.replace("-", "").replace("/", "").upper()

    def clock_offset_ms(self) -> int:
        """Exchange time minus this machine's time, refreshed hourly. A clock that runs ahead would make an
        unfinished candle look closed, so the offset is applied when deciding which candles are closed."""
        now = time.time()
        if now - self._offset_checked < self.CLOCK_CHECK_EVERY_S:
            return self._offset_ms
        self._offset_checked = now
        try:
            before = time.time() * 1000
            server = int(http_get_json(f"{self.base}{self.time_path}", retries=1)["serverTime"])
            after = time.time() * 1000
            self._offset_ms = int(server - (before + after) / 2)
            if abs(self._offset_ms) > self.CLOCK_WARN_MS:
                log.warning("this machine's clock differs from %s by %.1fs; enable time sync "
                            "(sudo timedatectl set-ntp true). The difference is corrected for, but fix the clock.",
                            self.label, self._offset_ms / 1000)
        except (ExchangeError, KeyError, TypeError, ValueError):
            pass  # keep the previous offset; the candle request below will surface a real outage
        return self._offset_ms

    def candles(self, symbol: str, timeframe: str, limit: int = 500, now_ms: Optional[int] = None,
                end_ms: Optional[int] = None) -> List[Candle]:
        _check_tf(timeframe)
        if now_ms is None:
            now_ms = int(time.time() * 1000) + self.clock_offset_ms()
        url = (f"{self.base}{self.path}?symbol={self.native_symbol(symbol)}"
               f"&interval={timeframe}&limit={min(limit, self.max_limit)}")
        if end_ms is not None:
            url += f"&endTime={int(end_ms)}"
        rows = http_get_json(url)
        if not isinstance(rows, list):
            raise ExchangeError(f"unexpected Binance response: {str(rows)[:120]}")
        out = []
        try:
            for r in rows:
                if int(r[6]) >= now_ms:  # close time in the future: still forming
                    continue
                out.append(Candle(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])))
        except (IndexError, TypeError, ValueError) as e:
            raise ExchangeError(f"malformed Binance candle data ({type(e).__name__})") from e
        return clean_candles(out)


class BlofinClient:
    base = "https://openapi.blofin.com"
    max_limit = 1440
    label = "BloFin"

    @staticmethod
    def native_symbol(symbol: str) -> str:
        s = symbol.upper().replace("/", "-")
        if "-" in s:
            return s
        for quote in ("USDT", "USDC", "USD"):  # BTCUSDT -> BTC-USDT
            if s.endswith(quote) and len(s) > len(quote):
                return f"{s[:-len(quote)]}-{quote}"
        return s

    def candles(self, symbol: str, timeframe: str, limit: int = 500, now_ms: Optional[int] = None,
                end_ms: Optional[int] = None) -> List[Candle]:
        _check_tf(timeframe)
        url = (f"{self.base}/api/v1/market/candles?instId={self.native_symbol(symbol)}"
               f"&bar={BLOFIN_BAR[timeframe]}&limit={min(limit, self.max_limit)}")
        if end_ms is not None:  # "after" = records earlier than this timestamp (per BloFin's docs; untested)
            url += f"&after={int(end_ms) + 1}"
        body = http_get_json(url)
        if not isinstance(body, dict) or str(body.get("code")) != "0":
            msg = body.get("msg") if isinstance(body, dict) else str(body)[:120]
            raise ExchangeError(f"BloFin error: {msg}")
        out = []
        try:
            for r in body.get("data", []):
                # [ts, open, high, low, close, vol, volCurrency, volCurrencyQuote, confirm]; confirm "1" = closed
                if len(r) > 8 and str(r[8]) != "1":
                    continue
                out.append(Candle(int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])))
        except (IndexError, TypeError, ValueError) as e:
            raise ExchangeError(f"malformed BloFin candle data ({type(e).__name__})") from e
        return clean_candles(out)  # BloFin returns newest first; this sorts oldest first


def make_client(exchange: str, market: Optional[str] = None):
    exchange = exchange.lower()
    if exchange == "binance":
        return BinanceClient(market or "futures")
    if exchange == "blofin":
        return BlofinClient()
    raise ExchangeError(f"unknown exchange {exchange!r}; use 'binance' or 'blofin'")
