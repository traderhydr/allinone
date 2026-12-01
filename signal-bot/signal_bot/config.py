from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from .exchanges import TIMEFRAME_MS
from .indicators import StrategyConfig
from .messages import DEFAULT_BREAKEVEN_STATEMENT
from .leverage import Leverage, parse_leverage


class ConfigError(ValueError):
    pass


@dataclass
class Pair:
    exchange: str
    symbol: str
    market: Optional[str] = None
    timeframes: Optional[List[str]] = None


@dataclass
class BotConfig:
    pairs: List[Pair]
    timeframes: List[str] = field(default_factory=lambda: ["15m"])
    poll_seconds: int = 30
    history: int = 500
    follow_ups: bool = False  # also post 'TP hit' / 'Stop hit' messages; off by default (auto-trading bots read the channel)
    breakeven_statement: str = DEFAULT_BREAKEVEN_STATEMENT  # added to each signal when strategy.be_after_tp1 is on; "" = none
    show_chances: bool = True  # add 'Est. hit chance' to each signal
    chance_prior: int = 20  # weight of the simple model against past trades, in trades
    round_trip_fee_pct: float = 0.10  # entry + exit taker fees as % of position (check your own fee tier)
    min_tp1_fee_ratio: float = 1.0  # skip signals whose TP1 is closer than this many round-trip fees (0 = off)
    skip_stop_beyond_liquidation: bool = True  # skip signals whose stop lies past the estimated liquidation
    max_signal_age_bars: int = 1  # never post a signal more than this many candles old (e.g. after downtime)
    cooldown_bars: int = 0  # ignore new signals for this many candles after the previous one on the same series
    strategy: StrategyConfig = field(default_factory=StrategyConfig)
    leverage: Optional[Leverage] = field(default_factory=Leverage)  # 15x cross unless changed; null turns it off


def _tf(value: str) -> str:
    v = str(value).lower()
    if v not in TIMEFRAME_MS:
        raise ConfigError(f"unsupported timeframe {value!r}; use one of {', '.join(TIMEFRAME_MS)}")
    return v


def parse_config(raw: dict) -> BotConfig:
    if not isinstance(raw, dict) or not raw.get("pairs"):
        raise ConfigError("config needs a non-empty 'pairs' list")
    pairs = []
    for p in raw["pairs"]:
        ex = str(p.get("exchange", "")).lower()
        if ex not in ("binance", "blofin"):
            raise ConfigError(f"unknown exchange {p.get('exchange')!r}; use 'binance' or 'blofin'")
        if not p.get("symbol"):
            raise ConfigError("every pair needs a 'symbol', e.g. 'BTC-USDT'")
        tfs = [_tf(t) for t in p["timeframes"]] if p.get("timeframes") else None
        pairs.append(Pair(ex, str(p["symbol"]).upper(), p.get("market"), tfs))

    s = raw.get("strategy", {})
    unknown = set(s) - set(StrategyConfig.__dataclass_fields__)
    if unknown:
        raise ConfigError(f"unknown strategy setting(s): {', '.join(sorted(unknown))}")
    conv = dict(s)
    for key in ("tp_atr", "tp_pct"):
        if key in conv:
            if len(conv[key]) != 3:
                raise ConfigError(f"strategy.{key} needs exactly 3 values")
            conv[key] = tuple(float(x) for x in conv[key])
    strat = StrategyConfig(**conv)
    for flag in ("confirm", "long_signals", "short_signals", "be_after_tp1", "braid"):
        if not isinstance(getattr(strat, flag), bool):
            raise ConfigError(f"strategy.{flag} must be true or false")
    if not (strat.long_signals or strat.short_signals):
        raise ConfigError("strategy.long_signals and strategy.short_signals cannot both be false: nothing would ever be posted")
    if strat.confirm:
        if min(strat.confirm_fast, strat.confirm_slow, strat.confirm_rsi, strat.confirm_adx_len) < 1 or strat.confirm_long < 0:
            raise ConfigError("strategy.confirm_* lengths must be positive (confirm_long may be 0 to switch it off)")
        if strat.confirm_fast >= strat.confirm_slow:
            raise ConfigError("strategy.confirm_fast must be shorter than confirm_slow")
    if strat.level_mode.upper() not in ("ATR", "PERCENT"):
        raise ConfigError("strategy.level_mode must be 'ATR' or 'Percent'")

    try:
        lev = parse_leverage(raw["leverage"]) if "leverage" in raw else Leverage()
    except (ValueError, TypeError) as e:
        raise ConfigError(str(e))

    follow_ups = raw.get("follow_ups", False)
    if not isinstance(follow_ups, bool):
        raise ConfigError("follow_ups must be true or false")
    statement = raw.get("breakeven_statement", DEFAULT_BREAKEVEN_STATEMENT)
    if not isinstance(statement, str):
        raise ConfigError("breakeven_statement must be text (use \\n for a new line, or \"\" for none)")
    show_chances = raw.get("show_chances", True)
    if not isinstance(show_chances, bool):
        raise ConfigError("show_chances must be true or false")
    chance_prior = int(raw.get("chance_prior", 20))
    if chance_prior < 1:
        raise ConfigError("chance_prior must be at least 1")
    fee = float(raw.get("round_trip_fee_pct", 0.10))
    ratio = float(raw.get("min_tp1_fee_ratio", 1.0))
    if fee < 0 or ratio < 0:
        raise ConfigError("round_trip_fee_pct and min_tp1_fee_ratio cannot be negative")
    skip_liq = raw.get("skip_stop_beyond_liquidation", True)
    if not isinstance(skip_liq, bool):
        raise ConfigError("skip_stop_beyond_liquidation must be true or false")
    max_age = int(raw.get("max_signal_age_bars", 1))
    if max_age < 0:
        raise ConfigError("max_signal_age_bars cannot be negative")
    cooldown = int(raw.get("cooldown_bars", 0))
    if cooldown < 0:
        raise ConfigError("cooldown_bars cannot be negative")
    history = int(raw.get("history", 500))
    if history < 100:
        raise ConfigError("history must be at least 100 candles (the indicators need warm-up)")
    if strat.confirm and strat.confirm_long and history < strat.confirm_long + 100:
        raise ConfigError(f"history ({history}) is too short for confirm_long={strat.confirm_long}; "
                          f"use at least {strat.confirm_long + 100} or set confirm_long to 0")
    return BotConfig(
        pairs=pairs,
        timeframes=[_tf(t) for t in raw.get("timeframes", ["15m"])],
        poll_seconds=max(10, int(raw.get("poll_seconds", 30))),
        history=history,
        follow_ups=follow_ups,
        breakeven_statement=statement,
        show_chances=show_chances,
        chance_prior=chance_prior,
        round_trip_fee_pct=fee,
        min_tp1_fee_ratio=ratio,
        skip_stop_beyond_liquidation=skip_liq,
        max_signal_age_bars=max_age,
        cooldown_bars=cooldown,
        strategy=strat,
        leverage=lev,
    )


def load_config(path: str) -> BotConfig:
    try:
        with open(path, encoding="utf-8") as f:
            return parse_config(json.load(f))
    except FileNotFoundError:
        raise ConfigError(f"config file not found: {path} (copy config.example.json to config.json)")
    except json.JSONDecodeError as e:
        raise ConfigError(f"{path} is not valid JSON: {e}")


def load_raw(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


TOP_LEVEL = ["timeframes", "poll_seconds", "history", "leverage", "follow_ups", "show_chances", "chance_prior",
             "breakeven_statement", "round_trip_fee_pct", "min_tp1_fee_ratio", "skip_stop_beyond_liquidation",
             "max_signal_age_bars", "cooldown_bars"]


def effective_settings(raw: dict, cfg: BotConfig) -> List[Tuple[str, str, str]]:
    """(name, value, where it comes from) for every setting, so it is clear what an upgrade silently defaulted."""
    def fmt(v):
        if isinstance(v, (list, tuple)):
            return "[" + ", ".join(f"{x:g}" if isinstance(x, float) else str(x) for x in v) + "]"
        if isinstance(v, str) and "\n" in v:
            return "(multi-line text)"
        return "off" if v is None else str(v)
    rows = [("pairs", f"{len(cfg.pairs)}: " + ", ".join(p.symbol for p in cfg.pairs[:6]) + (" ..." if len(cfg.pairs) > 6 else ""), "your config")]
    for name in TOP_LEVEL:
        value = cfg.leverage.display if name == "leverage" and cfg.leverage else getattr(cfg, name)
        rows.append((name, fmt(value), "your config" if name in raw else "default"))
    mine = raw.get("strategy", {})
    for name in StrategyConfig.__dataclass_fields__:
        rows.append(("strategy." + name, fmt(getattr(cfg.strategy, name)), "your config" if name in mine else "default"))
    return rows
