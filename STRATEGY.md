# Strategy

## What the replay rewards

The bot starts with 1.0 BTC of paper money and sees 288 steps of 15-minute candles for ETH, SOL
and RAY, each quoted in BTC. A decision is made on a candle's close and fills at the next
candle's open of that asset, with a 0.3% fee on every fill. At the end every position is sold at
the latest close, again with the fee. The score is the final BTC multiplied by one minus the
worst peak-to-trough drawdown of the equity curve, so the score punishes a deep dip exactly as
much as it rewards a high finish: keeping the BTC is half the game.

Two consequences drive the design:

- **Churn is a tax.** A round trip costs 0.6% of the position in fees before any price move, and
  a position shaken out by noise pays it again to re-enter. The kit's momentum baseline trades
  440 times on the practice window and hands 0.23 BTC to fees. This bot trades single digits of
  times on the same window and pays about 0.008 BTC.
- **Cash is a position.** Sitting in BTC has a drawdown of exactly zero. Exposure is only worth
  taking when a trend is established enough to pay for its fees and its dip risk.

## The rules the bot follows

For each asset independently, over its closes:

- **Averages.** A fast exponential moving average (12 candles) and a slow one (96 candles, a
  full day). The first entry is only allowed after the slow average has a full window of candles
  behind it, while it is still converging it says nothing reliable.
- **Buy.** When flat, buy 33% of total holdings (`pct` 33) once three things agree: the close is
  above the slow average (by a 0.1% margin), the fast average is above the slow one, and the slow
  average itself is higher than 24 candles ago. The slope condition is the one that keeps the bot
  out of falling markets: bear-market rallies lift the close over the average long before they
  lift the average itself, and those are the entries that bleed. Three assets at 33% each can put
  the bot near fully invested when all three trend together, and leave it in cash when none do.
- **Sell.** A position is sold in full (`pct` 100) when the close falls 0.8% under the slow
  average. The exit band sits far below the entry line on purpose: inside a healthy trend the
  price wobbles around the average, and only a real break of the trend should end the position.
- **Hold.** Everything else is a hold. Most lines are holds; the bot answers one decision per
  candle and the great majority are `{"action":"hold"}`.
- **Brake.** The bot mirrors its own ledger (balance, quantities, pending orders, all in the
  replay's integer arithmetic) and watches its equity: a drawdown of 5% or more from the peak
  sells everything and blocks new buys for 16 steps. On the practice window the brake never
  fires; it exists for the window nobody has seen.

No orders are placed on the last step (they could never fill) and no fresh buys in the final
steps, where a position would pay two fees for a few candles of exposure.

## Why it should travel to the final window

The parameters were tuned on the kit's practice window, then chosen from a plateau, not a peak:
slow averages of 96–160 candles and exit bands of 0.4–0.8% all land within a point of each
other, which is what a robust setting looks like. The finalists were also graded on probes the
tuning never targeted — the window's two halves separately, and a synthetic falling market made
by reversing the practice closes — and the slope condition was kept at the strength where the
falling-market probe stops bleeding (about 0.98 kept, against 0.94 without it) while the rising
window still scores about 1.016. A strategy that only wins the window it was tuned on is a
memorised answer; this one is a rule about trends, fees and drawdowns, and those three facts are
the same in any window.

## Practice-window result

Graded locally with the kit (`grade-local`, process driver) on the frozen practice window:

- score 1,015,623,038,700 pBTC (final 1.0356 BTC × (1 − 1.93% worst drawdown))
- 6 filled trades, 0 rejected decisions, 0.008 BTC of fees
- the hold baseline scores exactly 1.0 but makes no trade and is not prize-eligible; the
  momentum baseline scores 0.6209
