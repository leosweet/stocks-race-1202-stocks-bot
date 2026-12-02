# stocks-race-1202-stocks-bot

[![make.fun · stocks-race-24h-20261202-0400](https://make.fun/badge/stocks-race-24h-20261202-0400.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![rank](https://make.fun/badge/stocks-race-24h-20261202-0400/leosweet/stocks-race-1202-stocks-bot/rank.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)
[![reward](https://make.fun/badge/stocks-race-24h-20261202-0400/leosweet/stocks-race-1202-stocks-bot/reward.svg)](https://make.fun/bounty/stocks-race-24h-20261202-0400?utm_source=github&utm_medium=readme&utm_campaign=stocks-race-24h-20261202-0400)

A trading bot for the make.fun competition
`stocks-race-24h-20261202-0400`: race a tokenized-stock trading bot live
for 24 hours (NVDAX, QQQX, SPYX, TSLAX on Solana, $1,000 paper money,
1-minute bars, long only).

## Strategy

Two legs, both long only, all integer math, fully deterministic:

- **Morning-momentum core** (all four symbols): inside seq 240..720
  (08:00..16:00 UTC, the premarket + US-open hours) buy when the 60-bar
  return exceeds +30 bps, in two tranches of 12.5% of equity (second
  tranche at +50 bps). Hold ~480 bars: sell half at +360 bars, the rest at
  +480 bars. Stop-loss −100 bps vs the average entry cost. No
  take-profit, no trailing stop — on the dev window both cut winners
  short while losers ate the full stop.
- **Dip-recovery scalps** (NVDAX / TSLAX only, the two symbols whose
  hourly ranges clear the ~42 bps round-trip cost): a fall of 60/45 bps
  below the 30-bar high arms the leg; a recovery of 15 bps off the arm
  low buys 12.5% of equity. Exit at +120 bps, −80 bps, or 240 bars.
  This leg exists to keep the trade count above the 20-trade final
  guardrail; the core leg alone only makes ~6 trades on the dev window.

## Local backtest (dev window, exact fill math)

Replays the published 1,440-bar dev window through the real `main.py`
over the `agent-fun/bars-replay/v1` protocol, with the exact fill model
from the kit (next-bar open, 10 bps fee, 5 bps slippage, constant-product
impact against the bar's open depth, 50% weight cap, flatten at the end):

- Net PnL **+$8.24**, **21 trades**, max drawdown **0.73%**
- Per symbol: NVDAX +$3.75, QQQX +$0.59, SPYX −$0.30, TSLAX +$4.20
- Per 6h block: $0.00 / +$3.83 / +$5.73 / −$1.32
- At 2x fees: net PnL **+$5.37**, 21 trades, max drawdown 0.77%
- Parameter neighbourhood (20 one-at-a-time perturbations): all positive,
  min +$4.83, mean +$8.05
- Two runs produce byte-identical action logs (deterministic)

## Layout

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — the kit's protocol shim, copied verbatim
