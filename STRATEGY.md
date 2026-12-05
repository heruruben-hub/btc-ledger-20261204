# Strategy — keep the BTC, rent the trend

## The problem shape

The bot starts with 1 BTC of paper money and trades ETH, SOL and RAY
quoted in BTC over 288 fifteen-minute steps. Three facts drive the
whole design:

1. **Score = final BTC × (1 − worst drawdown).** A loss hurts twice:
   once in the final balance and once as a multiplier on everything.
   Ending at 1.00 BTC after a 5% drawdown scores 0.95 — worse than
   ending at 0.99 with no drawdown at all. Protecting the equity curve
   matters more than squeezing out extra return.
2. **Fees are 0.3% per fill and the minimum trade is 20% of total
   holdings.** A minimum-size round trip costs about 0.12% of equity in
   fees alone, so an asset must beat BTC by more than 0.6% while held
   just to break even. Churning is fatal; most steps the correct
   decision is to do nothing.
3. **At least one filled trade is required for a prize.** A pure hold
   keeps exactly 1.000 BTC but ranks below every entry that traded and
   takes no prize, so eligibility itself has to be engineered in.

The final window is future data recorded after entries close, so the
strategy is built for robustness across regimes rather than for
squeezing the dev window: trade rarely, small, and only when the move
against BTC is exceptional for that asset.

## Rules

**Position sizing.** At most one position at a time, always the 20%
minimum. This caps equity drawdown at roughly one fifth of the held
asset's drawdown and keeps fee drag near 0.12% per round trip. Larger
sizes score better in a strong alt-vs-BTC uptrend but are punished
exactly when that regime flips, and the drawdown multiplier makes that
trade a bad one.

**Entry** (all conditions must hold, evaluated per asset on its candle
close, steps 24–258, after an 8-step cooldown following any exit):

- Trend alignment: close above the fast EMA (8 candles / 2h), fast EMA
  above the slow EMA (24 candles / 6h), and close above the slow EMA.
- Exceptional strength: the two-hour (8-candle) return against BTC
  exceeds `max(0.8%, 2.5 × σ)`, where σ is the standard deviation of
  the asset's last 48 one-candle log returns scaled to two hours. A
  fixed percentage bar would let the noisiest asset (RAY) trigger on
  ordinary noise; the volatility bar demands a genuinely unusual move
  from whichever asset is being considered.
- No chasing: skip the entry if the asset already moved 2% or more in
  the last hour — that is a spike to fade, not a trend to rent.

**Exit** (sell the whole position), whichever comes first:

- close below the fast EMA (trend break),
- close 1.2% below the best close since entry (trailing stop),
- close 1.5% below the fill open (hard stop),
- held for 64 steps (16 hours, time stop),
- step 282 or later (flatten before the window ends, rather than pay
  the forced closing sale on a position the bot no longer controls).

**Insurance trade.** If no order has filled by step 200, buy 20% on the
first line of the step and sell after about 8 steps (the exit rules may
cut it sooner; if the buy is rejected because its fill candle never
arrives, it retries on later steps). Expected cost is the ~0.12% fee
drag plus two hours of 20%-sized market exposure — cheap against
forfeiting prize eligibility entirely.

**Order bookkeeping.** The protocol never reports fills, so the bot
infers them the only way it can: an order decided on the candle closing
at *t* filled if that asset's next line closes at *t* + 15 minutes; a
later line proves the fill candle never arrived and the order was
rejected. Malformed input lines are answered `hold` and change no
state. There is no randomness and no network — two runs on the same
candles decide identically, as the double-execution check requires.

## Dev-window result (practice window, 288 steps)

Local integer simulator, `python3 backtest.py <kit>/dataset`:

| bot | score (BTC) | final (BTC) | worst drawdown | filled trades |
|---|---:|---:|---:|---:|
| this bot | 1.013521 | 1.016804 | 0.323% | 4 |
| hold BTC | 1.000000 | 1.000000 | 0.000% | 0 (ineligible) |

The honest expectation for the final window: near 1.00 if alts chop or
fall against BTC (the filter mostly stays out, with the worst case a
few small stopped trades plus the insurance trip), and meaningfully
above 1.00 only if a strong, persistent alt-vs-BTC uptrend appears for
the bot to rent. The parameters sit on a plateau rather than a spike —
neighbouring values of the sigma multiple, EMA spans and cooldown
behave similarly — which is the property that matters on unseen data.
