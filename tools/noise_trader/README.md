# NOISE: noise-area day trader (QQQ + yearly basket)

TBN's only automated-order sleeve. It trades intraday with the "Beat the Market" rules
(Zarattini, Aziz & Barbon 2024). Approved by Paul on 2026-11-16 for QQQ: live, with hard caps and
flatten-and-stop on any error.

**From 2026-11-24 (Paul, 2026-11-23): the basket.** 50% QQQ + 10% in each of the year's five basket stocks
(`config.BASKET_PICKS`; 2026: ASML, MSTR, LRCX, AVGO, COIN, the top 5 of the original 40 stocks by the noise
rules' 3-year Sharpe, picked each January). Sized off the Schwab account's liquidation value each morning, each
symbol at most 1x its slice, daily loss limit 2% of the account. Evidence:
`drive/paul_experiments/noise_walkforward_20261118/`, `noise_basket_kelly_20261120/`, `noise_lookback_20261123/`.

- **January chore:** a new year's picks must be added to `config.BASKET_PICKS` and adopted. Until then the bot
  trades only its QQQ half and alerts every morning.

- **Evidence:** `drive/paul_experiments/spy_intraday_momentum_20261116/` (report:
  https://claude.ai/artifact/XU6JYXBoJXd9gwoFwYkUsn)
- **Extras:** `drive/paul_experiments/noise_area_extras_20261116/`

## What it does each trading day

| Time (ET) | Step |
|---|---|
| 09:15 | Task Scheduler starts `run_noise_trader.bat run`. |
| 09:20 | Checks: market open today (Schwab hours), Schwab login valid, exactly one linked account, governance lock clean, LIVE flag. If any check fails, the day runs paper-only and raises an alert. Reads the account value (sizing base) and sets each symbol's cap. Loads 14 days of minute history (Alpaca) for each symbol, for the noise band and the volatility target. |
| 10:00, 10:30 … 15:30 | For each symbol in turn: reads the last completed 1-minute bar from Schwab (price and session VWAP). Above the upper band: long. Below the lower band: short. Exits when price crosses back through max(band, VWAP) for longs, or min(band, VWAP) for shorts. A cross of the opposite band reverses the position. |
| 15:58 | Flattens (12:58 on NYSE half-days). |

- **Size:** per symbol, shares = slice × min(1, 2% ÷ its 14-day daily volatility), where slice = weight × account value (QQQ 50%, each stock 10%). The account value is capped at `SIZING_CEILING` ($100,000) so a bad balance read can't size up. When volatility is high, positions are smaller.
- **Paper log:** every run writes the paper book (fills at the decision price plus paper costs) next to the live book. The difference between the two is the real-world slippage.

## Safety

- **Order guards:** `broker.check_guards` runs before every order:
  - Today's symbols only (QQQ + the adopted picks for the year).
  - Each symbol's notional must be ≤ its cap for the day (weight × account value × 1).
  - The bot only closes shares it opened, so shares you hold yourself in any of these names are never touched (preflight and the morning log list them).
  - An opening order Schwab refuses outright (for example no shares to borrow for a short) is skipped with an alert; the rest of the basket keeps trading.
  - No new position if Schwab marks the account closing-only, or if intraday buying power is short.
- **Protective stop (from 2026-11-19):** right after every live entry fill, a real Schwab **STOP order** is placed 0.75 noise units (sigma at entry × fill price) against the position. It rests at Schwab, so it works even if the PC or the script is down.
  - Before any other exit (half-hour exit, reversal, the 15:58 flatten, the loss limit, the failsafe), the bot cancels the stop and confirms the cancel. If the stop filled first, it books that fill and sends nothing more, so a leftover stop can't open an unintended position.
  - The paper book applies the same stop the way the backtest does.
  - `HARD_STOP_UNITS` in `config.py` (0 = off).
  - Evidence: `drive/paul_experiments/noise_exits_20261119/`.
- **One copy only:** an OS file lock (`drive/noise_trader/trader.lock`) refuses a second `run` while one is active, with an alert. On 2026-11-19 a hand-started copy ran live next to the scheduled one. The scheduled `run` no longer stops at "press any key".
- **Loss limit:** if the whole basket's loss for the day (realized plus open, all symbols) reaches **2% of the account value**, the bot flattens everything and stops for the day.
- **Any error** (Schwab outage, rejected order, missing data, no fill within 45 s): flatten, stop, write `drive/noise_trader/ALERT.txt`, and pop a Windows message.
- **Kill switch:** create `drive/noise_trader/KILL`. At the next half-hour the bot flattens and stops. Delete the file to resume the next day.
- **Turn live trading off:** set `LIVE=0` in `secrets/noise_trader.env`. The paper log keeps running.
- **Governance:** `config.py`, `core.py`, `broker.py`, `trader.py` and `run_noise_trader.bat` are fingerprinted as system **NOISE** in `governance/production_lock.json`. Any edit drifts the lock, and the bot then runs paper-only until the change is adopted with `python tools/adopt.py --system NOISE ...`.
- **`tools/schwab_api.py` stays read-only.** Only `broker.py` places orders.

## Weekly chore: the Schwab login

Schwab's refresh token lasts 7 days. Run `run_schwab.bat login` at least weekly. Monday before the open is a good habit.

The bot alerts you when less than 24 hours remain. With less than 1 hour left it won't trade live.

## Commands

```bat
run_noise_trader.bat preflight   rem full check incl. Schwab previewOrder; sends NO order
run_noise_trader.bat status      rem last alert, daily P&L (paper and live), trades
run_noise_trader.bat run         rem the trading day (normally started by Task Scheduler)
python tools\test_noise_trader.py   rem 9 offline tests (parity with the backtest, guards, failsafe)
```

Schedule it, from an elevated Command Prompt:

```bat
schtasks /Create /TN "TBN Noise Trader" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 09:15 ^
  /TR "\"C:\Users\songg\code\TBN\run_noise_trader.bat\" run" /RL HIGHEST /F
```

The PC must be on and awake from 09:15 to 16:00 ET. Set Power Options so it doesn't sleep.

## Results page

https://pauljanderson.github.io/TBN_Report/noise.html shows what Schwab actually booked since 2026-11-19, fees included: cumulative and daily P&L, by symbol, every trade. The scheduled task **TBN NOISE Report** (weekdays 16:20 ET) runs `run_noise_report_pages.bat`. That reads every fill from the Schwab API (GET only), writes `docs/noise.html`, and commits and pushes only that file. The log is `logs/noise_report_pages.log`. It needs the weekly Schwab login. Without a valid login, the run fails and the page keeps its last copy. `run_noise_results.bat` still builds the same report from a manual Schwab CSV export. Test: `python tools/test_noise_results_api.py`.

## Files

- `drive/noise_trader/trades.csv`: every paper and live fill (live rows note the Schwab order id and the decision price).
- `drive/noise_trader/days.csv`: daily P&L for each book.
- `drive/noise_trader/log_YYYYMMDD.txt`: every decision with price, bands and VWAP.
- `drive/noise_trader/ALERT.txt`: the last alert.

## Known differences from the backtest

- **VWAP source:** the backtest's VWAP comes from Alpaca bar VWAPs; live uses typical price × volume from Schwab 1-minute bars. The difference is tiny.
- **Exit time:** the end-of-day exit is a market order at 15:58, where the backtest used the 15:59 bar close.
- **Fill price:** fills are the real Schwab prices, not the next minute's open.
- **Sizing:** live re-sizes to the account value each morning at 1x per slice (the backtests' "cap1x, resized daily" book). The paper's up-to-4× version isn't used.
- **Basket picks:** the 2026 picks were ranked on the published rules without the hard stop (walk-forward of 2026-11-18); the trader trades them with the hard stop.

## thinkorswim study

**Use the daily studies:** `run_noise_tos.bat` writes one study per symbol the trader trades (QQQ plus the year's basket picks, from `config.weights`): `drive\noise_trader\tos\<SYM>_NoiseLevels_STUDY.ts`, with that symbol's levels for the last 3 sessions. Put each study on its own symbol's chart. A symbol whose data fails is reported as `FAILED <SYM>` and the run exits 1; the other symbols are still written. `--symbols QQQ,ASML` limits the run. Today's levels are included when it's run after 09:31 ET. Rerun it later in the day to add the entries and exits made so far.

- **What it draws:** the noise area (shaded, in 5-minute steps), the half-hour decision lines, entry and exit bubbles at the fill price, and labels with today's open, prior close, what the rules say now, and every decision time's upper and lower band.
- **Import:** Studies → Edit Studies → Import. Replace yesterday's copy.
- **VWAP:** add thinkorswim's own VWAP study for the trailing stop.
- **Chart:** any 1–30 minute chart, with extended hours on or off.

The levels come from the trader's own code, so they're identical by construction. The study uses only simple thinkScript: fixed numbers keyed by date and time, the same kind as the Desiano zone studies that work on this thinkorswim. `tools/test_noise_tos.py` enforces that.

`tos/TBN_NoiseArea_QQQ_STUDY.ts` is an experiment and doesn't need daily regeneration. It computes the levels itself, and its math is proven equal to the trader's by `tos_check.py`. But it drew nothing on Paul's thinkorswim on 2026-11-17, and thinkorswim showed no error message. Don't rely on it.
