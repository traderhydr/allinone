"""`--check`: a read-only health check to run before (or after) starting the bot. Nothing is posted."""
from __future__ import annotations

import time
from typing import Dict

from .config import BotConfig
from .exchanges import TIMEFRAME_MS, ExchangeError, make_client
from .indicators import analyse
from .notifier import NotifyError, TelegramNotifier


def run_check(cfg: BotConfig, out=print) -> int:
    """Returns 0 when every series and Telegram work, 1 otherwise."""
    problems = 0
    clients: Dict = {}
    now_ms = int(time.time() * 1000)
    out(f"config OK: {len(cfg.pairs)} pair(s), leverage {cfg.leverage.display if cfg.leverage else 'off'}, "
        f"history {cfg.history}, confirm {'on' if cfg.strategy.confirm else 'off'}")
    for pair in cfg.pairs:
        ckey = (pair.exchange, pair.market)
        if ckey not in clients:
            clients[ckey] = make_client(pair.exchange, pair.market)
            if hasattr(clients[ckey], "clock_offset_ms"):
                try:
                    offset = clients[ckey].clock_offset_ms()
                    flag = "" if abs(offset) < 5000 else "   <-- fix this machine's clock (sudo timedatectl set-ntp true)"
                    out(f"clock vs {clients[ckey].label}: {offset / 1000:+.2f}s{flag}")
                except Exception as e:  # noqa: BLE001 - a check should report, not crash
                    out(f"clock vs {clients[ckey].label}: could not be read ({type(e).__name__})")
        client = clients[ckey]
        for tf in pair.timeframes or cfg.timeframes:
            label = f"{client.label} {pair.symbol} {tf}"
            try:
                candles = client.candles(pair.symbol, tf, cfg.history)
                if len(candles) < 60:
                    raise ExchangeError(f"only {len(candles)} candles")
                an = analyse(candles, cfg.strategy)
                signals = sum(an.buy) + sum(an.sell)
                days = len(candles) * TIMEFRAME_MS[tf] / 86_400_000
                last = candles[-1]
                atr = an.atr[-1]
                tp1_pct = (atr * cfg.strategy.tp_atr[0] / last.close * 100) if cfg.strategy.level_mode.upper() == "ATR" \
                    else cfg.strategy.tp_pct[0]
                needed = cfg.min_tp1_fee_ratio * cfg.round_trip_fee_pct
                note = "" if (cfg.min_tp1_fee_ratio <= 0 or tp1_pct >= needed) else f"   <-- TP1 ~{tp1_pct:.2f}% is below the {needed:.2f}% fee floor: most signals here will be skipped"
                age_min = (now_ms - (last.ts + TIMEFRAME_MS[tf])) / 60000
                out(f"OK    {label}: {len(candles)} candles, newest closed {age_min:.0f} min ago, "
                    f"~{signals / days:.1f} raw signals/day, TP1 ~{tp1_pct:.2f}%{note}")
            except ExchangeError as e:
                problems += 1
                out(f"FAIL  {label}: {e}")
            except Exception as e:  # noqa: BLE001
                problems += 1
                out(f"FAIL  {label}: unexpected {type(e).__name__}: {e}")
    try:
        out("Telegram: " + TelegramNotifier.from_env().check())
    except NotifyError as e:
        problems += 1
        out(f"FAIL  Telegram: {e}")
    out("everything looks fine" if not problems else f"{problems} problem(s) found")
    return 0 if not problems else 1
