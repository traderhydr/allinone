# Signal bot

Pulls candles from **Binance** (spot or USD-M futures) and **BloFin** (perpetual swaps), runs the same signal engine as `algo-signals.pine`, and posts to your **Telegram channel**:

- a signal message in this layout when a new signal appears:

  ```
  #ARB/USDT
  SHORT
  Entry Targets:
  1) 0.16189
  Take-Profit Targets:
  1) 0.16069
  2) 0.15949
  3) 0.15829
  Stop Targets:
  1) 0.16369
  Leverage: Cross (15x)
  Est. hit chance: 62% / 44% / 33%
  ```
- optionally (`"follow_ups": true`), a follow-up when a target or the stop is hit

Pine Script cannot call exchanges or Telegram, so this runs as a small separate program (Python 3.9+, standard library only, nothing to install).

It uses public market data only. **It needs no exchange API keys, and it places no orders.**

## What it covers

Ported from the Infinity Algo range supertrend, the McGinley Braid filter, and the UT Bot-style ATR trade levels with TP/stop tracking. The structure, volume profile, divergence, QQE, Vix Fix, VWAP CCI, CPR and matrix parts stay in TradingView.

Signals are computed only on **closed** candles, so a message never appears and then disappears.

## Leverage (15x cross by default)

The signal message ends with a `Leverage: Cross (15x)` line, and the target / stop follow-up messages show the **return on margin** (ROE) at that price. The bot also estimates the liquidation price and, by default, **skips a signal whose stop lies beyond it** (the position would be liquidated before the stop could act); see "Skip rules" below. Set the leverage in `config.json`:

```json
"leverage": {"x": 15, "mode": "cross", "maintenance_pct": 0.5}
```

Use `"leverage": null` to turn it off.

This is **display only**. The bot never sets leverage or margin mode on the exchange and places no orders, so set 15x cross on Binance / BloFin yourself. The liquidation figure is an isolated-equivalent estimate: with cross margin the real price depends on your whole account balance and other open positions, and each symbol has its own maximum leverage and maintenance rate. ROE ignores fees and funding.

## Set up

1. **Create the bot.** In Telegram, message `@BotFather`, send `/newbot`, and copy the token.
2. **Add it to your channel** as an administrator with permission to post messages.
3. **Find the chat id.** For a public channel it is `@yourchannelname`. For a private channel it is a number starting `-100`: post something in the channel, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` and read `chat.id`.
4. **Set the credentials** as environment variables (never put them in a file you commit):

   ```bash
   export TELEGRAM_BOT_TOKEN="123456:ABC..."
   export TELEGRAM_CHAT_ID="@yourchannelname"
   ```

5. **Configure the pairs:**

   ```bash
   cd signal-bot
   cp config.example.json config.json
   ```

   `config.top20.example.json` is a ready-made list of 20 liquid Binance USDT-futures symbols (BTC, ETH, BNB, XRP, DOGE, ADA, TRX, DOT, LTC, BCH, NEAR, ARB, FIL, INJ, APT, 1000SHIB, LDO, ENA, RUNE, CRV), and `config.futures.example.json` has 43. Copy one of them instead. Edit `config.json`: pairs, timeframes and strategy settings. Symbols are written `BTC-USDT` for both exchanges. For Binance set `"market": "futures"` or `"spot"`.

## Try it, then run it

```bash
python3 -m signal_bot --check
```

is a read-only health check: it validates the config, fetches every symbol (reporting the ones the exchange rejects), compares this machine's clock with the exchange, estimates the signals per day and the TP1 distance for each coin, and verifies the Telegram token and that the bot can see the channel. Nothing is posted. Fix whatever it reports before going further.

```bash
python3 -m signal_bot --test-telegram
```

sends one test message to your channel.

```bash
python3 -m signal_bot --dry-run --replay 200 --once
```

fetches live candles and prints the messages the last 200 candles would have produced, without sending anything. Use this to confirm the exchange connection works.

```bash
python3 -m signal_bot
```

runs for real. On first start it records the latest candle and sends nothing, so old signals are never replayed. State is kept in `state.json`, so a restart does not repeat messages.

To keep it running, use a systemd service. Put the credentials in a private file (`chmod 600 .env`, lines `TELEGRAM_BOT_TOKEN=...` and `TELEGRAM_CHAT_ID=...`) rather than in the unit:

```ini
[Unit]
Description=Algo signal bot
After=network-online.target
Wants=network-online.target

[Service]
User=youruser
WorkingDirectory=/path/to/allinone/signal-bot
EnvironmentFile=/path/to/allinone/signal-bot/.env
ExecStart=/usr/bin/python3 -m signal_bot --config config.json
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

`systemctl stop` (SIGTERM) and Ctrl+C finish the message being sent and exit cleanly.

## Stop to entry after TP1

With `"be_after_tp1": true` under `strategy` (on in the example configs), the trade tracking moves the stop to the entry price once TP1 is reached, and the signal message says so with a short statement after the leverage line, before the hit-chance line:

```
Leverage: Cross (15x)
Trailing Configuration:
Stop: Breakeven -
Trigger: Target (1)
Est. hit chance: 60% / 30% / 20%
```

The statement is the `breakeven_statement` setting (use `\n` for a line break, `""` for none) and is only sent while `be_after_tp1` is on, so the message and the tracking always agree. **I could not check that wording against the documentation of any program that reads the channel; it follows a trailing-stop format such as the one some signal bots accept. Change it to whatever your reader expects, and test one signal on a paper account.**

Everything else follows the same switch: the repeat protection, the hit-chance statistics, the backtester and `--check`. The hit chance changes a lot: with the stop at entry after TP1, TP2 and TP3 need price to survive the pullback, so the model drops from 60% / 43% / 33% to 60% / 30% / 20% for the default levels (checked against a simulation: 62% / 31% / 21% observed). Fewer trades reach the later targets, but the ones that fail after TP1 end flat instead of at the full stop.

Your running `config.json` keeps its own value (the old examples had `false`); set `"be_after_tp1": true` there, add `breakeven_statement` if you want different wording, and restart.

## Skip rules: fees and liquidation

Two checks decide whether a signal is worth posting. Both are on by default, apply the same way in the live bot, the hit-chance statistics and the backtester, and log the reason (`journalctl -u signal-bot | grep skipping`):

- **Fee floor:** skip a signal whose TP1 is closer to the entry than `min_tp1_fee_ratio` x `round_trip_fee_pct` (defaults 1.0 x 0.10%): a target that cannot even pay the fees is a loss waiting to happen. Set `round_trip_fee_pct` to your real taker fees for entry plus exit; set the ratio to 0 to turn the check off, or to 2-3 to demand more room.
- **Liquidation:** skip a signal whose stop lies beyond the estimated liquidation price at your leverage (`skip_stop_beyond_liquidation`, default true). Posting it to an auto-trader would mean the stop never gets a chance.

```json
"round_trip_fee_pct": 0.10, "min_tp1_fee_ratio": 1.0, "skip_stop_beyond_liquidation": true
```

`--check` shows each coin's typical TP1 distance and flags the ones below the fee floor.

## Backtesting

```bash
python3 -m signal_bot.backtest --config config.json --days 60 --timeframes 15m,1h,4h
```

downloads real history (page by page, so it works for months), runs the **same rules as the live bot** over it and reports, per timeframe: trades, win rate, average net % per trade after fees and slippage, profit factor, total, max drawdown, how often TP1 / TP2 / TP3 were reached, and how many signals the rules skipped. Add `--per-symbol` to see each coin, `--symbols BTCUSDT,ETHUSDT` to test fewer, `--fee 0.05` (per side, %) and `--slippage 0.02` to match your costs, and `--split 50,30,20` for how the position is closed at TP1 / TP2 / TP3 (default thirds).

Add `--margin 100` to see the totals in money for that margin per trade (position = margin x leverage): total, average per trade, and the worst drawdown in USDT.

How to read it: ignore a timeframe with fewer than about 30 trades; if no timeframe makes money after costs the report says so; and remember it is one slice of the past. The stop is checked before the targets when a candle touches both (pessimistic), targets fill at their price, stops and reversals pay slippage, and an opposite signal closes the old trade at that candle's close. Run it on the server, where Binance is reachable.

## Long and short on/off

`"long_signals"` and `"short_signals"` under `strategy` (both true by default) switch a side off, e.g. `"short_signals": false` to post only longs. A side that is off is not generated at all, so an open long is not closed by a short signal; it runs to its targets or its stop. Both off is rejected. The hit-chance statistics and the backtester follow the same switches. Pulse Signals has the same two options.

## Optional trend and momentum confirmation

Off by default. With `"confirm": true` under `strategy`, a signal is only posted when the trend and momentum agree with it. A LONG needs the fast EMA (21) above the slow EMA (55), price above the long EMA (200), RSI above 50, +DI above -DI, and ADX at or above 16; a SHORT needs the mirror image. It only ever removes signals, never adds any, and it applies before the repeat protection and the hit-chance statistics, so those follow the filtered signals.

```json
"strategy": { "confirm": true, "confirm_fast": 21, "confirm_slow": 55, "confirm_long": 200,
              "confirm_rsi": 14, "confirm_adx_len": 14, "confirm_adx_min": 16 }
```

`confirm_long: 0` switches the long-EMA check off. The idea comes from the Trend / momentum checks of the open-source Trade Compass Pro [Leo] indicator (MPL 2.0, by Leo-Anderson); this is an independent implementation of standard EMA, RSI and DMI maths, no code copied. That indicator's pullback entry and its BOS markers are not included: the pullback trigger is a different entry method, and BOS markers are already in `algo-structure.pine`.

It filters out counter-trend signals, so expect fewer of them; whether that improves results is not something I have tested. Switch it on in the Pulse Signals indicator first, look at which signals disappear on your coins, and only then turn it on in `config.json`.

## Estimated hit chance

Each signal ends with `Est. hit chance: 62% / 44% / 33%`: the estimated chance that TP1, TP2 and TP3 are each reached **before the stop**. It blends two things:

- a simple model: with no drift, the chance of reaching a target at distance T before a stop at distance S is S / (S + T). With the default levels (stop 1.5 ATR, targets 1 / 2 / 3 ATR) that is 60% / 43% / 33%;
- how this engine's own finished trades went (stopped, or TP3 reached), counted across **all the coins in your config**, using the candles the bot already downloads.

`estimate = (trades that reached the target + weight x model) / (finished trades + weight)`, with `weight` = `chance_prior` (default 20). With no history it is the model; as finished trades accumulate it follows them. Only trades that were already finished when the signal appeared are used. A bigger `history` (1000 is in the example configs) gives it more trades to learn from. The log shows how many each estimate used: `journalctl -u signal-bot | grep "hit chance"`.

Limits: it is a short, noisy sample pooled over different coins and market conditions, long and short are not separated, and a trade that is still open is not counted. Treat it as a rough guide, not a probability you can rely on. `"show_chances": false` removes the line.

The line is the last line of the message, after the Cornix block, and avoids the words TP, target, entry and stop. I could not confirm how Cornix reads extra text after the leverage line, so check one signal on a paper account before relying on it.

## Using it with Cornix

The signal layout is the one Cornix reads. Cornix works out long or short from the prices, so the `LONG` / `SHORT` line is for people; the entry, take-profit and stop prices are always on the correct side for the direction.

- **Follow-up messages are off by default** (`"follow_ups": false`). Cornix watches the channel and acts on what it reads. An extra "TP1 hit" post is not a signal, but I could not confirm how Cornix treats it, and a misread could place a real order. Cornix manages its own take-profits and stops from the signal. The bot still tracks every trade internally, so repeat protection works the same either way. Set `"follow_ups": true` only if you want the updates for human readers and have checked how Cornix handles them.
- **Test with paper trading first.** Run it on a Cornix demo / paper account for a few days before connecting a real exchange account.
- **Check Cornix's settings** for duplicate signals and for an opposite signal on a pair that already has an open trade. The bot suppresses a same-direction repeat while its own simulated trade is open, but it does not know what Cornix actually has open.
- **Check the symbols and leverage.** Make sure Cornix supports each pair on your exchange (the `1000...` names in particular) and that the exchange allows the leverage in the message for that symbol.
- **The prices are the closed-candle price at signal time.** By the time Cornix places the order, the market may have moved; Cornix's entry settings decide what happens then.

## No repeated messages or trades

- **Same direction twice:** a BUY while a long trade is already open on that symbol and timeframe (or a SELL while a short is open) is ignored. Once the trade has hit its stop or TP3, a new signal in the same direction is allowed. An opposite signal replaces the open trade.
- **Cooldown:** set `"cooldown_bars": 4` in `config.json` to also ignore any signal on a series for that many candles after the previous one. The default is 0 (off).
- **Each message is sent once.** Messages are written to `state.json` first and removed only after Telegram accepted them. If Telegram is down, they stay queued and go out in order on the next pass, so nothing is lost and nothing is resent. A restart or crash resumes from the queue.
- **One copy only.** A second live copy using the same `state.json` would post everything twice, so the bot refuses to start (exit code 3) while another is running. `--dry-run`, `--replay` and `--test-telegram` don't take the lock and are safe next to the service.

**Stale signals.** A signal is only posted while it is at most `max_signal_age_bars` candles old (default 1, so the newest closed candle and the one before). After downtime, after a long Telegram outage, or when a coin you removed is added back, older signals are dropped and written to the log instead.

Two limits: if the process dies in the instant after Telegram delivered a message but before the file was updated, that single message can be sent again after the restart. And a second copy running from a different folder (its own `state.json`) is not detected.

## Differences from TradingView

- TradingView computes from the chart's full history; the bot uses the last `history` candles (default 500). The supertrend band ratchets from its starting point, so the two can disagree for a while after a fresh start, and entries may differ slightly. Compare a few signals against the chart before relying on it.
- Binance may refuse some regions (HTTP 451). If so, run the bot from another location or use BloFin.
- A symbol the exchange does not list (delisted, or named differently on BloFin) is logged and retried after 1, 2, 4 ... minutes up to once an hour, so one bad symbol never blocks the rest. Check the log after the first run and remove any that keep failing.
- If the bot is offline, it catches up on the missed candles when it restarts to keep its trade tracking right, but it does **not** post old signals: anything more than `max_signal_age_bars` candles old (default 1) is skipped and logged. Otherwise an auto-trading bot reading the channel would enter at a price from hours ago.
- An opposite signal replaces the open trade without a message for the old one.

## Updating a running bot

```bash
cd ~/allinone && git pull
cd signal-bot
python3 -m signal_bot --config config.json --show-config
python3 -m signal_bot --check
sudo systemctl restart signal-bot
```

`--show-config` prints every setting in effect and marks the ones your `config.json` does not mention (they run on the code's defaults). That is the part that changes quietly when you update: new settings arrive with defaults, and a few of them change what gets posted, notably the **fee floor** and the **liquidation skip** (both on), `show_chances` (on), `max_signal_age_bars` (1). Settings you wrote down yourself never change. Copy anything you want from `config.top20.example.json`, which lists every setting. Then `--check` verifies the connection, and the restart applies it; saved state carries over, so nothing is replayed.

## Reliability

- One series failing (a delisted symbol, an exchange error, a malformed candle, any unexpected exception) is logged, retried after 1, 2, 4 ... minutes up to an hour, and never stops the others or the loop.
- A rate-limit answer (HTTP 429 / 418) is not retried; every series on that exchange pauses for the `Retry-After` time.
- On Binance the closed-candle test uses the exchange's clock (corrected hourly, with a warning if this machine's clock is off by more than 5 s), so a clock running ahead cannot turn a forming candle into a signal.
- Invalid candles (zero or non-finite prices, a high below the low, duplicate timestamps) are dropped before the indicators see them.
- Series removed from the config are forgotten at start-up, so adding one back later starts clean.

## Tests

```bash
cd signal-bot && python3 -m unittest discover -s tests -t .
```

The tests use fixtures for the exchange responses and a mocked Telegram. **The bot has not been run against the live Binance, BloFin or Telegram APIs from where it was written;** run `--check` first.

Not financial advice.
