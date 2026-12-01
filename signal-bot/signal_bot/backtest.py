"""Backtest the signal engine on real exchange history, with the same rules the live bot applies.

    python3 -m signal_bot.backtest --config config.json --days 60 --timeframes 15m,1h,4h

Each trade is followed exactly as the bot follows it (stop checked first, targets in order, the stop moves to
the entry after TP1 only if `be_after_tp1` is set) and costs are charged: a taker fee on every fill and an
optional slippage on the entry and on market-style exits (stops and reversals). A trade is closed in thirds at
TP1 / TP2 / TP3 by default (`--split`), the remainder at the stop. An opposite signal closes the open trade at
that candle's close, then opens the new one.

Results are only as good as the history and the cost assumptions; a small number of trades means a wide margin
of error, so the report says when there are fewer than 30.
"""
from __future__ import annotations

import argparse
import logging
import sys
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import rules, trades
from .config import BotConfig, ConfigError, load_config
from .exchanges import TIMEFRAME_MS, Candle, ExchangeError, make_client
from .indicators import Analysis, analyse

log = logging.getLogger("signal_bot")

WARMUP_BARS = 300  # indicators need time to settle; trades that start inside it are not counted


@dataclass
class TradeResult:
    direction: int
    entry_ts: int
    exit_ts: int
    net_pct: float   # % of the position, after fees and slippage
    gross_pct: float
    hits: Tuple[bool, bool, bool]
    reason: str      # "stop", "tp3" or "reversal"


@dataclass
class RunInfo:
    raw_signals: int = 0
    skipped: int = 0   # ignored by the repeat, cooldown, fee or liquidation rules
    open_at_end: bool = False


def run_backtest(candles: Sequence[Candle], analysis: Analysis, cfg: BotConfig, tf_ms: int,
                 split: Sequence[float] = (1 / 3, 1 / 3, 1 / 3), fee_side_pct: Optional[float] = None,
                 slip_side_pct: float = 0.0, count_from_ts: int = 0) -> Tuple[List[TradeResult], RunInfo]:
    fee = cfg.round_trip_fee_pct / 2 if fee_side_pct is None else fee_side_pct
    slip = slip_side_pct / 100
    results: List[TradeResult] = []
    info = RunInfo()
    trade = None
    state: Dict = {}
    last_sig = None

    def close_trade(exit_ts: int, reason: str) -> None:
        nonlocal trade
        if trade["entry_ts"] >= count_from_ts:
            fees = fee * (1 + 1)  # entry on the whole position, exits on the whole position
            results.append(TradeResult(trade["dir"], trade["entry_ts"], exit_ts, state["gross"] - fees, state["gross"],
                                       tuple(trade["hit"]), reason))
        trade = None

    def realise(weight: float, price: float, market: bool) -> None:
        d, entry = trade["dir"], state["entry_eff"]
        exit_price = price * (1 - d * slip) if market else price
        state["gross"] += weight * d * (exit_price - entry) / entry * 100
        state["left"] -= weight

    for i, c in enumerate(candles):
        if trade:
            events = trades.advance(trade, c, cfg.strategy)
            for ev in events:
                if ev == "sl":
                    stop = trade["entry"] if (cfg.strategy.be_after_tp1 and trade["hit"][0]) else trade["sl"]
                    realise(state["left"], stop, market=True)
                    close_trade(c.ts, "stop")
                    break
                k = int(ev[2]) - 1
                realise(state["left"] if k == 2 else split[k], trade["tps"][k], market=False)
                if k == 2:
                    close_trade(c.ts, "tp3")
        if analysis.buy[i] or analysis.sell[i]:
            info.raw_signals += 1
            d = 1 if analysis.buy[i] else -1
            lv = rules.new_levels(trade["dir"] if trade else None, last_sig, c.ts, c.close, d, analysis.atr[i], cfg, tf_ms)
            if lv is None:
                info.skipped += 1
                continue
            if trade:  # opposite signal: leave the old trade at this candle's close
                realise(state["left"], c.close, market=True)
                close_trade(c.ts, "reversal")
            trade = trades.open_trade(lv, c.ts)
            last_sig = c.ts
            state = {"gross": 0.0, "left": 1.0, "entry_eff": lv.entry * (1 + d * slip)}
    info.open_at_end = trade is not None
    return results, info


def summarize(results: Sequence[TradeResult], leverage: float = 1.0) -> Dict:
    n = len(results)
    if n == 0:
        return {"n": 0}
    ordered = sorted(results, key=lambda r: r.exit_ts)
    nets = [r.net_pct for r in ordered]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    equity = peak = max_dd = 0.0
    for x in nets:
        equity += x
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)
    return {
        "n": n,
        "win_rate": 100 * len(wins) / n,
        "avg_net": sum(nets) / n,
        "avg_win": sum(wins) / len(wins) if wins else 0.0,
        "avg_loss": sum(losses) / len(losses) if losses else 0.0,
        "profit_factor": (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else float("inf"),
        "total_net": sum(nets),
        "max_dd": max_dd,
        "tp1": 100 * sum(1 for r in results if r.hits[0]) / n,
        "tp2": 100 * sum(1 for r in results if r.hits[1]) / n,
        "tp3": 100 * sum(1 for r in results if r.hits[2]) / n,
        "avg_roe": sum(nets) / n * leverage,
    }


def fetch_history(client, symbol: str, timeframe: str, bars: int, pause: float = 0.25,
                  sleep: Callable[[float], None] = time.sleep) -> List[Candle]:
    """The most recent `bars` closed candles, fetched page by page backwards in time."""
    out: Dict[int, Candle] = {}
    end_ms: Optional[int] = None
    while len(out) < bars:
        batch = client.candles(symbol, timeframe, min(1000, bars - len(out) + 1), end_ms=end_ms)
        if not batch:
            break
        before = len(out)
        for c in batch:
            out[c.ts] = c
        new_end = batch[0].ts - 1
        if len(out) == before or (end_ms is not None and new_end >= end_ms):
            break  # no progress: the exchange has nothing older
        end_ms = new_end
        sleep(pause)
    return [out[t] for t in sorted(out)][-bars:]


def _fmt_pf(x: float) -> str:
    return "inf" if x == float("inf") else f"{x:.2f}"


def format_report(rows: List[Tuple[str, Dict, RunInfo]], leverage: float) -> str:
    head = f"{'':<10}{'trades':>7}{'win%':>7}{'avg net%':>10}{'PF':>7}{'total%':>9}{'maxDD%':>8}{'TP1%':>6}{'TP2%':>6}{'TP3%':>6}{'avg ROE%':>10}{'skipped':>9}"
    lines = [head, "-" * len(head)]
    for name, s, info in rows:
        if s["n"] == 0:
            lines.append(f"{name:<10}{0:>7}   no finished trades ({info.skipped} signals skipped by the rules)")
            continue
        warn = "  <- under 30 trades: very uncertain" if s["n"] < 30 else ""
        lines.append(f"{name:<10}{s['n']:>7}{s['win_rate']:>7.0f}{s['avg_net']:>10.3f}{_fmt_pf(s['profit_factor']):>7}"
                     f"{s['total_net']:>9.1f}{s['max_dd']:>8.1f}{s['tp1']:>6.0f}{s['tp2']:>6.0f}{s['tp3']:>6.0f}"
                     f"{s['avg_roe']:>10.2f}{info.skipped:>9}{warn}")
    return "\n".join(lines)


def format_margin(rows: List[Tuple[str, Dict, RunInfo]], margin: float, leverage: float) -> str:
    """What the totals mean in money for a margin per trade: position = margin x leverage."""
    position = margin * leverage
    lines = [f"With {margin:g} USDT margin per trade at {leverage:g}x (position {position:g} USDT; one trade at a time per coin):"]
    for name, s, _ in rows:
        if s["n"] == 0:
            lines.append(f"  {name:<6} no finished trades")
            continue
        total, dd, avg = position * s["total_net"] / 100, position * s["max_dd"] / 100, position * s["avg_net"] / 100
        pct = 100 * total / margin / s["n"]
        lines.append(f"  {name:<6} total {total:+.2f} USDT over {s['n']} trades (avg {avg:+.2f} per trade, {pct:+.1f}% of margin per trade), "
                     f"worst drawdown -{dd:.2f} USDT")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None, out: Callable[[str], None] = print) -> int:
    ap = argparse.ArgumentParser(prog="signal_bot.backtest", description="Backtest the bot's signals on real history, with fees")
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--days", type=int, default=60, help="how many days of history to test (default 60)")
    ap.add_argument("--timeframes", default=None, help="comma list to compare, e.g. 15m,1h,4h (default: the config's)")
    ap.add_argument("--symbols", default=None, help="comma list to test instead of every pair in the config")
    ap.add_argument("--fee", type=float, default=None, help="taker fee per side in %% (default: half of round_trip_fee_pct)")
    ap.add_argument("--slippage", type=float, default=0.02, help="slippage per side in %% on the entry and on stops (default 0.02)")
    ap.add_argument("--split", default="33.3,33.3,33.4", help="%% of the position closed at TP1,TP2,TP3 (default thirds)")
    ap.add_argument("--margin", type=float, default=0.0, help="margin per trade in USDT; adds the results in money (position = margin x leverage)")
    ap.add_argument("--per-symbol", action="store_true", help="also print every symbol, not just the totals per timeframe")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        cfg = load_config(args.config)
        split = [float(x) / 100 for x in args.split.split(",")]
        if len(split) != 3 or abs(sum(split) - 1) > 0.01 or min(split) < 0:
            raise ConfigError("--split needs three non-negative percentages that add up to 100")
        timeframes = [t.strip().lower() for t in args.timeframes.split(",")] if args.timeframes else list(cfg.timeframes)
        for t in timeframes:
            if t not in TIMEFRAME_MS:
                raise ConfigError(f"unsupported timeframe {t!r}")
    except (ConfigError, ValueError) as e:
        log.error("%s", e)
        return 2

    wanted = {x.strip().upper() for x in args.symbols.split(",")} if args.symbols else None
    pairs = [p for p in cfg.pairs if not wanted or p.symbol.upper().replace("-", "") in {w.replace("-", "") for w in wanted}]
    if not pairs:
        log.error("no pair matches --symbols")
        return 2
    fee_side = cfg.round_trip_fee_pct / 2 if args.fee is None else args.fee
    lev = cfg.leverage.x if cfg.leverage else 1.0
    clients: Dict = {}
    summary_rows: List[Tuple[str, Dict, RunInfo]] = []
    detail: Dict[str, List[Tuple[str, Dict, RunInfo]]] = {}
    failures = 0

    for tf in timeframes:
        tf_ms = TIMEFRAME_MS[tf]
        bars = min(int(args.days * 86_400_000 // tf_ms), 50_000)
        all_results: List[TradeResult] = []
        total_info = RunInfo()
        for pair in pairs:
            ckey = (pair.exchange, pair.market)
            clients.setdefault(ckey, make_client(pair.exchange, pair.market))
            try:
                candles = fetch_history(clients[ckey], pair.symbol, tf, bars + WARMUP_BARS)
                if len(candles) < WARMUP_BARS + 50:
                    raise ExchangeError(f"only {len(candles)} candles available")
                analysis = analyse(candles, cfg.strategy)
                results, info = run_backtest(candles, analysis, cfg, tf_ms, split, fee_side, args.slippage,
                                             count_from_ts=candles[WARMUP_BARS].ts)
            except ExchangeError as e:
                failures += 1
                log.error("%s %s: %s", pair.symbol, tf, e)
                continue
            all_results += results
            total_info.raw_signals += info.raw_signals
            total_info.skipped += info.skipped
            detail.setdefault(tf, []).append((pair.symbol, summarize(results, lev), info))
        summary_rows.append((tf, summarize(all_results, lev), total_info))

    out(f"\nBacktest of {len(pairs)} pair(s), {args.days} days per timeframe (+{WARMUP_BARS} warm-up bars), "
        f"fee {fee_side:g}%/side, slippage {args.slippage:g}%/side, TP split {'/'.join(f'{x * 100:.0f}' for x in split)}, "
        f"{'leverage ' + cfg.leverage.display if cfg.leverage else 'no leverage'}")
    out("Rules as configured: repeat protection, cooldown, fee floor and liquidation skip. Per-trade figures are in % of the position;")
    out("'total%' and 'maxDD%' add up the trades in time order (each trade = 1 unit of position), not a compounded account.\n")
    out(format_report(summary_rows, lev))
    if args.margin > 0:
        out("\n" + format_margin(summary_rows, args.margin, lev))
    if args.per_symbol:
        for tf, rows in detail.items():
            out(f"\n{tf} by symbol")
            out(format_report(rows, lev))
    enough = [(s["avg_net"], tf) for tf, s, _ in summary_rows if s["n"] >= 30]
    if not enough:
        out("\nNo timeframe has 30 finished trades yet; use more days or more symbols before drawing conclusions.")
    elif max(enough)[0] <= 0:
        out("\nNo timeframe made money on average after fees and slippage in this period. That is the honest result; "
            "do not trade this setup on these settings.")
    else:
        out(f"\nHighest average net % per trade (30+ trades): {max(enough)[1]}. This is the past on one slice of data, "
            "not a promise; check the other columns and try another period before trusting it.")
    return 1 if failures and not any(s["n"] for _, s, _ in summary_rows) else 0


if __name__ == "__main__":
    sys.exit(main())
