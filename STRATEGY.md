# Strategy — keep the BTC, rent the trend

## The problem shape

The bot starts with 1 BTC and trades ETH, SOL and RAY quoted in BTC over 288
fifteen-minute steps. Three facts drive everything:

1. **Score = final BTC × (1 − worst drawdown).** A loss hurts twice: once in the
   final balance, once as a multiplier. A bot that ends at 1.00 BTC after a 5%
   drawdown scores 0.95 — worse than a bot that ends at 0.99 with no drawdown.
2. **Fees are 0.3% per trade and minimum size is 20% of holdings.** A round trip
   at minimum size costs about 0.12% of equity in fees alone, so an asset must
   beat BTC by more than 0.6% while held just to break even. Churning is fatal:
   the kit's candle-momentum baseline makes 440 trades on the dev window, pays
   0.232 BTC in fees, and scores 0.621.
3. **At least one filled trade is required for a prize.** A pure hold keeps
   exactly 1.000 BTC and ranks below every bot that traded.

The final window is future data, so the strategy is built for robustness, not
for squeezing the dev window: trade rarely, small, and only when the move
against BTC is exceptional for that asset.

## Rules

**Position sizing.** At most one position at a time, always the 20% minimum.
This caps equity drawdown at roughly one fifth of the asset's drawdown and
keeps fee drag near 0.12% per round trip.

**Entry** (all must hold, evaluated per asset on its candle close, steps
24–258, after an 8-step cooldown following any exit):

- Trend alignment: close above the fast EMA (8 candles / 2h), fast EMA above
  the slow EMA (24 candles / 6h), close above the slow EMA.
- Exceptional strength: the 2-hour (8-candle) return against BTC exceeds
  `max(0.8%, 2.5 × σ)`, where σ is the standard deviation of the asset's last
  48 one-candle log returns scaled to 2 hours. A fixed percentage bar would
  let the noisiest asset (RAY) trigger on ordinary noise; the volatility bar
  means roughly a 2.1% two-hour move for ETH, 2.5% for SOL, 3.2% for RAY at
  dev-window volatilities.
- No chasing: skip the entry if the asset already moved ≥2% in the last hour.

**Exit** (sell 100%, which closes the whole position), whichever comes first:

- close below the fast EMA (trend break),
- close 1.2% below the best close since entry (trailing stop),
- close 1.5% below the entry decision close (hard stop),
- held for 64 steps (16h),
- step 282 or later (flatten before the window ends).

**Insurance trade.** If no trade has filled by step 200, buy 20% on the first
line of the step and sell after 8 steps (the exit rules may cut it sooner; if
the buy is rejected for a missing candle it retries on later steps). Expected
cost is the ~0.12% fee drag plus 2 hours of 20%-sized market exposure — cheap
against forfeiting prize eligibility entirely.

**Order bookkeeping.** The bot infers fills the only way the protocol allows:
an order decided at time *t* filled if the asset's next line closes at
*t* + 15min; a later line (or a later step proving the fill candle never
arrived) means it was rejected. Malformed lines are answered `hold` and change
no state. No randomness, no network, standard library only — two runs on the
same candles decide identically.

## Why these parameters

Parameters were tuned on the dev (practice) window with an exact integer
simulator (`backtest.py`), but selected by robustness rather than best dev
score: each half of the dev window was scored separately, and candidates were
also run on synthetic windows (downtrend, uptrend, chop, flat, and
regime-switching random walks at dev-like volatilities). A plain fixed-bar
trend filter (2h return > 0.8%) scored 1.008 on dev but averaged ~0.976 on
synthetic windows — it trades noise. Raising the bar to the volatility-adjusted
2.5σ kept the dev score, cut trades from 12 to 4, and raised the synthetic
average to ~0.995 with a much better worst case. Neighbouring values
(2.25σ–2.5σ, EMA 8/16–8/32, cooldown 8–16) score within noise of each other,
so the chosen point sits on a plateau, not a spike. Size stayed at the 20%
minimum even though larger sizes scored higher on dev: dev was a strong
alt-vs-BTC uptrend, and the drawdown multiplier punishes size exactly when
that regime flips.

## Dev-window results (practice window, 288 steps)

Exact simulator, `python3 backtest.py <kit>/dataset`:

| bot | window | score (BTC) | final (BTC) | worst drawdown | trades |
|---|---|---:|---:|---:|---:|
| this bot | full | 1.013521 | 1.016804 | 0.323% | 4 |
| this bot | half 1 | 0.997023 | 0.999862 | 0.284% | 2 |
| this bot | half 2 | 1.013661 | 1.016945 | 0.323% | 2 |
| hold | full | 1.000000 | 1.000000 | 0.000% | 0 |
| momentum baseline | full | 0.620892 | 0.787967 | 21.203% | 440 |

On dev the bot made two round trips, both in RAY (steps 120–131 and 229–252).
Half 1 was roughly flat (−0.3% score, mostly drawdown marking); half 2
captured the strong alt-vs-BTC trend. The honest expectation for the final
window: near 1.00 if alts chop or fall against BTC (the filter mostly stays
out, worst case a few small stopped trades plus the insurance trip), and
meaningfully above 1.00 only if a strong, persistent alt-vs-BTC uptrend
appears for it to rent.
