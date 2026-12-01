"""Checks that decide whether a signal is worth posting, shared by the live bot, the hit-chance statistics and
the backtester so all three apply exactly the same rules."""
from __future__ import annotations

from typing import Optional

from .config import BotConfig
from .indicators import Levels, levels_at
from .leverage import est_liquidation, stop_beyond_liquidation


def reject_reason(lv: Levels, cfg: BotConfig) -> Optional[str]:
    """None when the signal is fine, otherwise a short reason it should be skipped."""
    if cfg.min_tp1_fee_ratio > 0:
        tp1_pct = abs(lv.tps[0] - lv.entry) / lv.entry * 100
        needed = cfg.min_tp1_fee_ratio * cfg.round_trip_fee_pct
        if tp1_pct < needed:
            return (f"TP1 is only {tp1_pct:.3f}% from entry, less than {needed:.3f}% "
                    f"({cfg.min_tp1_fee_ratio:g}x the {cfg.round_trip_fee_pct:g}% round-trip fee), so it could not even pay the fees")
    if cfg.leverage and cfg.skip_stop_beyond_liquidation:
        liq = est_liquidation(lv.direction, lv.entry, cfg.leverage)
        if stop_beyond_liquidation(lv.direction, lv.sl, liq):
            return (f"the stop ({lv.sl:.8g}) is beyond the estimated liquidation price ({liq:.8g}) at "
                    f"{cfg.leverage.display}, so the position would be liquidated before the stop")
    return None


def new_levels(open_dir: Optional[int], last_signal_ts: Optional[int], candle_ts: int, close: float, direction: int,
               atr: float, cfg: BotConfig, tf_ms: int) -> Optional[Levels]:
    """Levels for a signal that should become a trade, or None when it is ignored: a repeat of the direction
    already open, inside the cooldown, ATR not ready, or rejected by `reject_reason`."""
    if open_dir == direction:
        return None
    if last_signal_ts is not None and candle_ts - last_signal_ts < cfg.cooldown_bars * tf_ms:
        return None
    lv = levels_at(close, direction, atr, cfg.strategy)
    if not (lv.entry == lv.entry and lv.sl == lv.sl):
        return None
    return None if reject_reason(lv, cfg) else lv
