"""Checks that decide whether a signal is worth posting, shared by the live bot, the hit-chance statistics and
the backtester so all three apply exactly the same rules."""
from __future__ import annotations

from typing import Optional

from .config import BotConfig
from .indicators import Levels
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
