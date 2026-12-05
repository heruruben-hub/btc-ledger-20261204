# BTC Ledger — Keep the BTC, Rent the Trend

[![make.fun · u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![rank](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/heruruben-hub/btc-ledger-20261204/rank.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
[![reward](https://make.fun/badge/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4/heruruben-hub/btc-ledger-20261204/reward.svg)](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)

Entry for [BTC Ledger: Trade 14 Assets, Keep the Most BTC](https://make.fun/bounty/u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4?utm_source=github&utm_medium=readme&utm_campaign=u-elha-btc-ledger-trade-14-assets-keep-the-most-2f05f6c4)
on make.fun. The bot starts with 1 BTC of paper money and trades ETH, SOL
and RAY quoted in BTC over 288 fifteen-minute steps. The score is final
BTC times one minus the worst drawdown, so a loss is punished twice, and
the 0.3% fee on every fill (minimum trade 20% of holdings) makes
churning fatal.

The strategy is deliberately boring: hold BTC almost all the time, open
at most one minimum-size (20%) position, and only when an asset's
two-hour move against BTC is exceptional for that asset (above 2.5σ of
its own recent volatility, with EMA trend alignment and no vertical
spike to chase). Exit fast on a trend break, trailing stop, hard stop,
or time stop. If nothing has filled by step 200, one small forced round
trip guarantees prize eligibility. Full reasoning is in
[STRATEGY.md](STRATEGY.md).

Dev (practice) window, local integer simulator (`backtest.py`):
**score 1.013521 BTC** (final 1.016804 BTC, worst drawdown 0.323%,
4 filled trades), versus 1.000000 for holding BTC the whole way.

## Files

- `main.py` — the bot. Standard library only, deterministic, no
  network. Reads one JSON candle line per asset-step on stdin and
  writes exactly one JSON decision line per input line on stdout.
- `backtest.py` — integer simulator of the ledger rules for the kit's
  dev dataset: `python3 backtest.py <kit-dataset-dir>`. Tooling only;
  the bot does not depend on it.
- `STRATEGY.md` — how the bot decides, and why.
- `LICENSE` — MIT.

Built for make.fun — join via https://make.fun/r/kh6903y0
