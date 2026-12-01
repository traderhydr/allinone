# Algo toolkit

TradingView indicators (Pine Script; `pulse-signals.pine` is v6, the others are still v5) and a Telegram signal bot built from the strongest parts of a set of community scripts. Everything here is a compact rewrite, not a pasted copy.

**None of the Pine files has been compiled in TradingView, and the bot has not been run against the live exchanges or Telegram.** See [Known weaknesses](#known-weaknesses) before trusting any of it with money. Not financial advice.

## What is here

| File | What it is |
|---|---|
| `signal-bot/` | The Telegram bot: pulls candles from Binance / BloFin, runs the signal engine, posts to a channel in the Cornix layout. Includes `--check`, a dry run and a **backtester**. See `signal-bot/README.md`. |
| `pulse-signals.pine` | The bot's signal engine and rules as a TradingView indicator (Pine v6), for comparing the chart with the channel. Same alert text as the bot. |
| `algo-signals.pine` | The larger toolbox on the price chart: signals, levels, dashboard, divergence, QQE, Vix Fix, VWAP CCI, CPR. |
| `algo-structure.pine` | Market structure on the price chart: BOS / CHoCH, order blocks, fair value gaps (also on a higher timeframe), liquidity, supply / demand, volume profile, previous day / week / month levels. |
| `algo-matrix.pine` | A separate pane: the matrix candle oscillator, CCI support / resistance, overbought / oversold dots. |
| `ma-dead-zone.pine` | 4 WMAs and 4 EMAs (9, 20, 40, 200) and the red 11:40 to 13:50 New York shading. No signals, no alerts. |
| `merged-algo.pine` | An earlier, separate merged indicator (Diamond Algo / Binocular based). Not part of the rest. |

If you only want the channel pipeline: `signal-bot/` plus `pulse-signals.pine` to check it against the chart.

## Pulse Signals (the bot as an indicator)

`pulse-signals.pine` (Pine v6; it names no other script or product in its code or settings) follows the bot's rules: the same range supertrend and trend-expansion filter (shown as "Trend expansion filter" in the settings), the same ATR levels, the same repeat protection (a same-direction signal while a trade is open is ignored, an opposite one replaces it), optional cooldown, the same fee and liquidation skip rules, and the same defaults.

- Each message and each target label carries an estimated chance of reaching TP1 / TP2 / TP3 before the stop. The indicator uses only this chart's own finished trades; the bot pools all your coins, so the numbers differ.
- **Skip rules:** a signal whose TP1 is closer than the round-trip fee, or whose stop lies past the estimated liquidation at the chosen leverage, is not taken. Turn on **Mark ignored signals** to see them.
- **Confirmation** (off by default): only take signals that agree with the EMA trend, RSI, +DI/-DI and ADX, the same as the bot's `confirm` setting. Try it here first to see which signals would disappear.
- **Trade outcomes:** every finished trade is labelled where it ended (TP3, stop, or reversed by an opposite signal) with its result in % of the position. Results close the position in shares at TP1 / TP2 / TP3 (default thirds), leave the rest to the stop, and subtract the round-trip fee; they include no slippage (the backtester's default adds 0.02% per side), so real results will be a little worse. A test checks the same accounting against the backtester. Switch the labels off with *Label each trade's outcome on the chart*.
- **Long / Short switches:** *Take LONG signals* and *Take SHORT signals* in the Signals settings. A side that is off is not generated at all, so with SHORT off an open long is not closed by a short signal; it runs to its targets or its stop. The bot has the same switches (`long_signals` / `short_signals` under `strategy`).
- **Click or hover any trade:** every trade has a LONG / SHORT label at its entry. Hovering it (or tapping, on the mobile app) shows the signal as it was posted and, once the trade has ended, how it ended, the result (in % of the position and on the margin), the **peak profit**, and the money for the margin entered in the settings. The outcome label at the end of the trade shows the same tooltip. Pine Script cannot ask for typed input when you click, so the margin is a setting: change it and every trade's tooltip updates. An open trade's tooltip shows its progress so far.
- **Margin** (off until you enter one): type your margin per trade (in USDT or the pair's quote currency) and the signal panel adds what the latest trade would return for each way it can end (the stop, TP1 then the stop, TP2 then the stop, TP3) and what finished trades actually returned (the last one and the running total), in money and as a % of the margin. Position size is margin x the leverage setting; the round-trip fee is subtracted; there is no slippage or funding. The outcome labels on the chart also show the money. The projections are checked against the backtester for every way a trade can end.
- **Stop to entry after TP1** (on by default): once TP1 is reached the stop moves to the entry. The tracking, the outcome results, the hit chances and the alert message follow this switch, and the message gets an editable statement after the leverage line (`Trailing Configuration: / Stop: Breakeven - / Trigger: Target (1)`). The wording could not be checked against any reader's documentation, so adjust it to what your alert reader expects and test it on paper first.
- **Peak profit:** each trade gets a grey label at the best price it reached, and the panel shows the average peak over finished trades (a bar that hits the stop is not counted). Comparing it with the target distances shows whether TP2 / TP3 are realistic. Drawing only.
- Also draws the 8 moving averages and the dead zone from `ma-dead-zone.pine` (drawing only, no effect on signals).
- **Alerts** (two ways; use one per purpose or you are told twice, and set the frequency to *Once Per Bar Close*):
  1. Condition **Any alert() function call**: the full multi-line signal message (the Cornix-style layout), for LONG and SHORT together. Leave the message field alone.
  2. Conditions picked by name in the alert dialog: **LONG signal**, **SHORT signal**, **LONG or SHORT signal**, **TP1 reached**, **TP2 reached**, **TP3 reached (trade complete)**, **Stop hit** and **Reversed by an opposite signal**. This way LONG and SHORT can be separate alerts with their own notification or webhook. The signal alerts carry the plan (entry, stop, TP1-3) through hidden plots; the others are short notices. Every condition fires only on a closed bar.
  If the alert goes to a channel that an auto-trading bot reads, send only the signal alerts there, not the TP / stop notices.
- Differences from the bot: TradingView uses the full chart history while the bot uses the last `history` candles, so the supertrend can differ for a while; the bot only posts signals at most one candle old, which does not apply to a live chart; and the hit chance uses one chart instead of all coins.

## The toolbox: Algo Signals, Algo Structure, Algo Matrix

Split into three scripts to stay inside TradingView's drawing-object and compile-size limits. Add the first two to the price chart; `algo-matrix.pine` runs in its own pane.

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

Notes:

- Signal sensitivity follows Infinity Algo exactly: the supertrend band is `sensitivity x 2 x (high - low)`, so the default of 6 is very wide. Lower it for more signals.
- Trade levels default to ATR multiples (1 / 2 / 3, stop 1.5); switch **Level mode** to Percent for fixed percentages. When a bar touches both the stop and a target, the stop is counted first.
- Higher-timeframe gaps (default 4H) use only completed bars, so they do not repaint; a gap appears on the first chart bar after the higher-timeframe bar that completed it. Ignored if the setting is not above the chart timeframe.
- The volume profile covers the last N bars and is redrawn on the latest bar; its value area defaults to 70% (NOSTRADAMUS used 100%, which highlights every row).
- Divergence labels appear `Pivot lookback right` bars after the pivot (not repainted, just late).
- QQE, Vix Fix and VWAP CCI signals sit at the bottom / top edge of the pane so they do not collide with the BUY / SELL labels.
- Labels on the latest trade show return on margin at the **Leverage** input (default 15x), an estimated liquidation level and a `PAST LIQ` flag. Label-only.
- The dashboard's TP1 rate is trades that reached TP1 divided by closed trades: a chart-reading aid, not a backtest.

## MA Dead Zone

`ma-dead-zone.pine` draws the 8 averages and shades 11:40 to 13:50 New York time (the middle 130-minute block of the 9:30 to 16:00 session), Monday to Friday. It sends no signals or alerts; create alerts in TradingView on crosses between the averages (each line has its own title, e.g. "WMA 9"). Intraday charts only; on timeframes that do not line up with 11:40 / 13:50 the shading follows whole bars.

## Known weaknesses

An honest list, most important first:

1. **No evidence the signals make money.** Nothing has been tested on real market data. The bot ships a backtester (`python3 -m signal_bot.backtest`) that charges fees and slippage; on random data with no edge it correctly shows a small loss equal to the costs. Run it on your coins and timeframes before trading real money, and see whether the result survives costs.
2. **Fees are tight against the targets.** On liquid coins at 15m, TP1 can be closer than the round-trip fee (about 0.10% on Binance futures at the usual taker rates; check your tier). The bot now skips such signals by default, but that also means 15m on BTC, BNB and TRX may produce almost nothing worth trading.
3. **Not compiled in TradingView.** All five Pine files are syntax-checked only by eye and by a small script (balanced brackets, indentation). Expect to fix small compile errors on first paste, and send them back.
4. **The bot has never run against the live Binance, BloFin or Telegram APIs from where it was written.** Response formats come from their documentation. `python3 -m signal_bot --check` verifies the real connection in a few seconds. BloFin history paging (used only by the backtester) is the least certain part.
5. **Cornix behaviour is unverified.** I could not read its documentation. Extra lines after the leverage line (the hit chance), duplicate signals and opposite signals on an open pair are all things to test on a Cornix paper account first.
6. **TradingView and bot signals can differ.** TradingView uses the whole chart history, the bot the last `history` candles; the supertrend band depends on its start. Compare a few signals.
7. **The hit chance and liquidation figures are rough.** The hit chance blends a no-drift model with a small pooled sample. The liquidation price is an isolated-equivalent estimate; with cross margin the real one depends on your whole account.
8. **The drawing-heavy scripts are heavy.** `algo-structure.pine` draws many boxes and lines; on long histories TradingView may drop the oldest.
