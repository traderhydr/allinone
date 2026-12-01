# Merged Algo

A single TradingView indicator (Pine Script v5) combining:

- **Signals and risk levels**: supertrend + SMA13 Buy/Sell, "Smart" tag (EMA200 trend and ADX not sideways), ATR stop with 1:1, 2:1 and 3:1 targets
- **Daily levels**: settlement and ±0.5 / 0.7 / 1.0 SD bands from daily historical volatility, daily VWAP, EMA 200
- **Dashboard**: multi-timeframe EMA200 trend and RSI table, plus position, market state, volatility, session and momentum
- **Optional modules (off by default)**: CPR, MACD/RSI reversal signals and zones, pivot support/resistance, supply/demand zones, UT Bot trailing stop
- **Alerts**: buy, sell, stop hit, strong reversal buy/sell

## Use

1. Open the Pine Editor in TradingView.
2. Paste the contents of `merged-algo.pine`.
3. Click **Add to chart**.

## Status

Not yet compiled or backtested in TradingView. It is a chart-reading aid, not a tested strategy, and not financial advice.

## Algo Signals, Algo Structure and Algo Matrix

Three companion indicators (Pine v5) that combine the strongest part of eight community scripts. They are compact rewrites, not pasted copies, and are split up to stay inside TradingView's drawing-object and compile-size limits. Add the first two to the price chart; `algo-matrix.pine` runs in its own pane below it.

| File | Part | Taken from |
|---|---|---|
| `algo-signals.pine` | Buy / sell signals (range supertrend + McGinley Braid filter) | Infinity Algo |
| | TP1-3 / stop levels, hit tracking, stop-to-entry option | 2 UT Bot Strategy |
| | Entry / SL / TP lines and labels, dashboard, alerts | ELITE TP |
| | HILO moving-average channel, bar colours | Price Action Explorer |
| | Regular / hidden divergence on RSI or WaveTrend | Neural Network |
| | QQE long / short signals, Vix Fix bottoms, VWAP CCI signals | Advanced Matrix |
| | Today's, tomorrow's and weekly CPR, R1-R3 / S1-S3 | Brahmastra |
| `algo-structure.pine` | Swing and internal BOS / CHoCH, order blocks, equal highs / lows, sweeps, premium / discount | Price Action Concepts |
| | Fair value gaps (chart and higher timeframe), previous day / week / month high and low | Mayfair |
| | Supply / demand zones, key swing levels | Neural Network |
| | Volume profile with POC and value area (up / down split) | NOSTRADAMUS |
| `algo-matrix.pine` | Matrix candle oscillator, CCI support / resistance lines, overbought / oversold dots, optional Vix Fix columns | Advanced Matrix |

Not carried over: harmonic / zigzag tools, and the per-asset presets and webhook JSON from GG-SHOT.

### Notes

- Signal sensitivity follows Infinity Algo exactly: the supertrend band is `sensitivity x 2 x (high - low)`, so the default of 6 is very wide. Lower it for more signals.
- Trade levels default to ATR multiples (1 / 2 / 3, stop 1.5). Switch **Level mode** to Percent to use fixed percentages instead.
- When a bar touches both the stop and a target, the stop is counted first.
- Higher-timeframe gaps (default 4H) use only completed bars, so they do not repaint; a gap shows up on the first chart bar after the higher-timeframe bar that completed it. The setting is ignored if it is not above the chart timeframe.
- The volume profile covers the last N bars and is redrawn on the latest bar. Its value area defaults to 70% (NOSTRADAMUS used 100%, which highlights every row).
- Divergence compares price pivots with oscillator pivots, so a label appears `Pivot lookback right` bars after the pivot (it is not repainted, just late).
- QQE, Vix Fix and VWAP CCI signals sit at the bottom / top edge of the chart pane so they do not collide with the BUY / SELL labels. Vix Fix marks capitulation lows (long only), as in the original. VWAP CCI fires long when it crosses back above -200 and short when it crosses below +200. All three are on by default and can be switched off.
- Labels on the latest trade show return on margin at the **Leverage** input (default 15x), plus an estimated liquidation level and a `PAST LIQ` flag when the stop is beyond it. This is label-only; it does not change any order or setting on an exchange.
- The dashboard's TP1 rate is trades that reached TP1 divided by closed trades. It is a chart-reading aid, not a backtest.

### Status

Not compiled or run in TradingView, and not backtested. Expect to fix small compile errors on first paste. Not financial advice.

## Pulse Signals (the bot as a TradingView indicator)

`pulse-signals.pine` is the signal engine and rules of `signal-bot/` as a compact indicator: the same Infinity supertrend and Braid filter, the same ATR levels, the same repeat protection (a same-direction signal while a trade is open is ignored, an opposite one replaces it) and optional cooldown, with the same defaults. Use it to compare the chart with what the bot posts to the channel.

- Each message, and each target label, carries an estimated chance of reaching TP1 / TP2 / TP3 before the stop. The indicator uses only this chart's own finished trades (the bot pools all your coins), so the numbers differ from the bot's.
- **Confirmation** (off by default): tick *Require trend and momentum confirmation* to take only signals that agree with the EMA trend, RSI, +DI/-DI and ADX, the same as the bot's `confirm` setting. Use it to see which signals would disappear before changing the bot.
- It also draws the 4 WMAs and 4 EMAs (9, 20, 40, 200) and the red 11:40 to 13:50 New York dead zone from `ma-dead-zone.pine`. This is drawing only: it does not filter signals, and it adds no alerts. Each line has a title ("WMA 9", "EMA 200"...) so you can create alerts on crosses between them in TradingView.
- **Peak profit**: each trade gets a grey label at the best price it reached (percent, plus return on margin when the leverage line is on), and the panel shows the average peak over finished trades. A bar that hits the stop is not counted (the stop is assumed to be hit first). It is drawing only; the bot does not post it. Comparing the average peak with the target distances shows whether TP2 and TP3 are realistic.
- It draws only the signals the bot would post (`LONG` / `SHORT`), the entry, stop and targets, and a panel with the last signal exactly as it would appear in Telegram. Turn on **Mark signals the bot would ignore** to see the suppressed ones.
- `alert()` sends the same message in the Cornix layout. Create one alert on the indicator with the condition **Any alert() function call**; leave the alert message as it is.
- It is separate from `algo-signals.pine`, which is the larger toolbox (dashboard, divergence, QQE and so on) and does not apply the bot's repeat rules.
- Differences from the bot: TradingView uses the full chart history while the bot uses the last 500 candles, so the supertrend can differ for a while; and the bot only posts signals that are at most one candle old, which does not apply to a live chart. Not compiled or backtested in TradingView.

## MA Dead Zone

`ma-dead-zone.pine` draws 4 WMAs and 4 EMAs (periods 9, 20, 40, 200) and shades 11:40 to 13:50 New York time, Monday to Friday, red. It sends no signals or alerts; create alerts in TradingView on the crosses between the averages (each line has its own title, e.g. "WMA 9", "EMA 200"). Intraday charts only. Not compiled in TradingView.

## Telegram signal bot

`signal-bot/` is a small Python program that fetches candles from Binance and BloFin, runs the Algo Signals engine and posts signals, targets and stops to a Telegram channel. See `signal-bot/README.md`.
