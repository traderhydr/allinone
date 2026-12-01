"""Estimated chance that each take-profit is reached before the stop.

Two ingredients, blended:

* a simple model: for a price moving with no drift, the chance of reaching a target at distance T before
  a stop at distance S is S / (S + T), so TP1 1 ATR away with the stop 1.5 ATR away is 60%;
* what this engine's own past trades actually did: every finished trade (stopped or TP3 reached) found in
  the candles of every watched symbol counts as one observation.

estimate = (hits + prior * model) / (trades + prior). With no history it equals the model; with many
finished trades it follows the results. Only trades that were already finished when the signal appeared
are used, so the number never leans on the future.

It is an estimate from a short, noisy sample, not a promise.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

from . import rules, trades
from .config import BotConfig
from .exchanges import Candle
from .indicators import Analysis


@dataclass(frozen=True)
class Outcome:
    direction: int
    entry_ts: int
    resolved_ts: int
    hits: Tuple[bool, bool, bool]  # which of TP1..TP3 were reached before the trade ended


def simulate(candles: Sequence[Candle], analysis: Analysis, cfg: BotConfig, tf_ms: int) -> List[Outcome]:
    """Replay the signal rules over `candles` and return every trade that finished (stop or TP3).
    Same rules as the live bot: a same-direction signal while a trade is open is ignored, an opposite one
    replaces it (the replaced trade is not counted), the cooldown applies, and so do the fee and
    liquidation checks."""
    strategy = cfg.strategy
    out: List[Outcome] = []
    trade = None
    last_sig = None
    for i, c in enumerate(candles):
        if trade:
            events = trades.advance(trade, c, strategy)
            if trades.is_finished(events):
                out.append(Outcome(trade["dir"], trade["entry_ts"], c.ts, tuple(trade["hit"])))
                trade = None
        if analysis.buy[i] or analysis.sell[i]:
            d = 1 if analysis.buy[i] else -1
            lv = rules.new_levels(trade["dir"] if trade else None, last_sig, c.ts, c.close, d, analysis.atr[i], cfg, tf_ms)
            if lv:
                trade = trades.open_trade(lv, c.ts)
                last_sig = c.ts
    return out


class ChancePool:
    """Finished-trade results from every watched series, kept in memory (rebuilt from candles on start)."""

    def __init__(self, prior: int = 20):
        if prior < 1:
            raise ValueError("prior must be at least 1")
        self.prior = prior
        self._series: Dict[str, List[Outcome]] = {}

    def update(self, key: str, outcomes: List[Outcome]) -> None:
        self._series[key] = outcomes

    def counts(self, before_ts: int) -> Tuple[int, List[int]]:
        n, k = 0, [0, 0, 0]
        for outs in self._series.values():
            for o in outs:
                if o.resolved_ts <= before_ts:
                    n += 1
                    for j in range(3):
                        k[j] += 1 if o.hits[j] else 0
        return n, k

    @staticmethod
    def model(trade: Dict, be_after_tp1: bool = False) -> List[float]:
        """Chance of each target before the trade ends, for a price with no drift.

        Normally the stop stays put, so a target at distance T with the stop at S is reached with chance
        S / (S + T). With the stop moved to entry after TP1, TP2 and TP3 must be reached before price falls back
        to the entry: from TP1 that is d1 / d2 for TP2 and then d2 / d3 for TP3, so the chances multiply:
        p1, p1 x d1/d2, p1 x d1/d3."""
        entry = trade["entry"]
        stop_dist = abs(entry - trade["sl"])
        d = [abs(tp - entry) for tp in trade["tps"]]
        p1 = stop_dist / (stop_dist + d[0])
        if not be_after_tp1:
            return [p1] + [stop_dist / (stop_dist + x) for x in d[1:]]
        return [p1, p1 * d[0] / d[1], p1 * d[0] / d[2]]

    def estimate(self, trade: Dict, before_ts: int, be_after_tp1: bool = False) -> Tuple[Tuple[int, int, int], int]:
        """((p1, p2, p3) in whole percent, number of finished trades used) for a freshly opened trade."""
        model = self.model(trade, be_after_tp1)
        n, k = self.counts(before_ts)
        m = self.prior
        pct = tuple(min(99, max(1, round(100 * (k[j] + m * model[j]) / (n + m)))) for j in range(3))
        return pct, n  # type: ignore[return-value]
