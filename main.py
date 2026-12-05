#!/usr/bin/env python3
"""BTC Ledger bot: keep the BTC, rent only exceptional alt strength.

Protocol (btc-ledger/v1): one JSON candle line per asset-step arrives on
stdin -- {"asset", "t", "open", "high", "low", "close", "volume"} with
prices as integer strings in pBTC per whole unit -- and exactly one JSON
decision line must be written back per input line:
{"action": "hold"}, {"action": "buy", "pct": N} or
{"action": "sell", "pct": N}, N a whole number from 20 to 100.

The score is final BTC times (1 - worst drawdown), every fill pays a
0.3% fee, and the minimum trade is 20% of total holdings.  So a loss is
punished twice and churn is fatal: this bot sits in BTC almost always,
opens at most one minimum-size position, and only when an asset's
two-hour move against BTC is exceptional for that asset's own recent
volatility, with trend alignment and no vertical spike to chase.
Exits are fast.  If nothing has filled by step 200, one small forced
round trip guarantees prize eligibility (at least one filled trade).

Standard library only, deterministic, no network, no randomness.
"""

import json
import math
import sys

ASSETS = ("ETH", "SOL", "RAY")
STEP_MS = 15 * 60 * 1000

SIZE_PCT = 20            # minimum size: caps equity drawdown and fee drag
FAST_EMA = 8             # 2 hours of 15-minute candles
SLOW_EMA = 24            # 6 hours
LOOKBACK_2H = 8
LOOKBACK_1H = 4
VOL_WINDOW = 48          # one-candle log returns used for sigma
SIGMA_MULT = 2.5         # 2h move must exceed 2.5 sigma (scaled to 2h)
MIN_MOVE_2H = 0.008      # ... and at least 0.8% in absolute terms
MAX_MOVE_1H = 0.02       # never chase a >=2% last hour
FIRST_ENTRY_STEP = 24    # need slow-EMA / volatility history first
LAST_ENTRY_STEP = 258    # leave room to exit before the window ends
COOLDOWN_STEPS = 8       # quiet period after any exit fills
TRAIL_STOP = 0.012       # sell 1.2% below the best close since entry
HARD_STOP = 0.015        # sell 1.5% below the fill open
TIME_STOP = 64           # sell after holding 16 hours
FLATTEN_STEP = 282       # sell anything still held near the end
INSURANCE_STEP = 200     # forced eligibility trade if nothing filled yet
INSURANCE_HOLD = 8       # ... held for about two hours


class AssetState:
    """Per-asset candle history and indicators, updated line by line."""

    def __init__(self):
        self.closes = []
        self.ema_fast = None
        self.ema_slow = None
        self.last_t = None

    def update(self, t, close):
        self.closes.append(close)
        if len(self.closes) > 96:
            self.closes.pop(0)
        for attr, span in (("ema_fast", FAST_EMA), ("ema_slow", SLOW_EMA)):
            prev = getattr(self, attr)
            alpha = 2.0 / (span + 1)
            setattr(self, attr, close if prev is None
                    else prev + alpha * (close - prev))
        self.last_t = t

    def ret(self, bars):
        """Close-to-close return over the last `bars` candles, or None."""
        if len(self.closes) <= bars:
            return None
        return self.closes[-1] / self.closes[-1 - bars] - 1.0

    def sigma_2h(self):
        """Std-dev of recent 1-candle log returns, scaled to 2 hours."""
        closes = self.closes[-(VOL_WINDOW + 1):]
        if len(closes) < 17:
            return None
        rets = [math.log(b / a) for a, b in zip(closes, closes[1:])]
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return math.sqrt(var) * math.sqrt(LOOKBACK_2H)

    def entry_signal(self):
        close = self.closes[-1]
        if self.ema_fast is None or self.ema_slow is None:
            return False
        if not (close > self.ema_fast > self.ema_slow
                and close > self.ema_slow):
            return False
        move_2h = self.ret(LOOKBACK_2H)
        move_1h = self.ret(LOOKBACK_1H)
        sigma = self.sigma_2h()
        if move_2h is None or move_1h is None or sigma is None:
            return False
        if move_1h >= MAX_MOVE_1H:
            return False
        return move_2h > max(MIN_MOVE_2H, SIGMA_MULT * sigma)


class Bot:
    """One position at a time; fills are inferred from the next candle.

    An order decided on the candle closing at t fills at the open of
    that asset's next candle.  The protocol never reports fills, so the
    bot infers them: if the asset's next line closes at t + 15 minutes
    the order filled, otherwise (a later line, proving the fill candle
    never arrived) it was rejected.
    """

    def __init__(self):
        self.state = {a: AssetState() for a in ASSETS}
        self.step = -1            # index of the current 15-minute step
        self.current_t = None     # close time of the current step
        self.position = None      # asset held, or None when flat in BTC
        self.entry_price = None   # fill open of the held position
        self.best_close = None    # best close since entry (trailing stop)
        self.entry_step = None
        self.insurance = False    # held position is the eligibility trade
        self.pending = None       # (kind, asset, decision_t, insurance)
        self.cooldown_until = -1
        self.traded = False       # at least one order has filled

    def _resolve_pending(self, asset, t, open_price):
        """Settle a pending order when its asset's next line arrives."""
        if self.pending is None:
            return
        kind, p_asset, decision_t, insurance = self.pending
        if asset != p_asset:
            return
        self.pending = None
        if t != decision_t + STEP_MS:
            return  # fill candle missing: the order was rejected
        self.traded = True
        if kind == "buy":
            self.position = asset
            self.entry_price = open_price
            self.best_close = None
            self.entry_step = self.step
            self.insurance = insurance
        else:
            self.position = None
            self.entry_price = None
            self.best_close = None
            self.entry_step = None
            self.insurance = False
            self.cooldown_until = self.step + COOLDOWN_STEPS

    def _exit_due(self, asset, close):
        if self.best_close is None or close > self.best_close:
            self.best_close = close
        held = self.step - self.entry_step
        if self.step >= FLATTEN_STEP:
            return True
        if self.insurance and held >= INSURANCE_HOLD:
            return True
        if held >= TIME_STOP:
            return True
        if close <= self.best_close * (1.0 - TRAIL_STOP):
            return True
        if close <= self.entry_price * (1.0 - HARD_STOP):
            return True
        ema_fast = self.state[asset].ema_fast
        return ema_fast is not None and close < ema_fast

    def decide(self, asset, t, open_price, close):
        if t != self.current_t:
            self.current_t = t
            self.step += 1
        self._resolve_pending(asset, t, open_price)
        self.state[asset].update(t, close)

        if self.pending is not None:
            return {"action": "hold"}

        if self.position is not None:
            if asset == self.position and self._exit_due(asset, close):
                # pct is of total holdings; asking 100 sells the whole
                # (roughly 20%-sized) position, which the rules allow.
                self.pending = ("sell", asset, t, False)
                return {"action": "sell", "pct": 100}
            return {"action": "hold"}

        # Flat in BTC: the insurance trade comes before any signal, so
        # eligibility never depends on the market cooperating.
        if not self.traded and self.step >= INSURANCE_STEP:
            self.pending = ("buy", asset, t, True)
            return {"action": "buy", "pct": SIZE_PCT}

        if (FIRST_ENTRY_STEP <= self.step <= LAST_ENTRY_STEP
                and self.step > self.cooldown_until
                and self.state[asset].entry_signal()):
            self.pending = ("buy", asset, t, False)
            return {"action": "buy", "pct": SIZE_PCT}

        return {"action": "hold"}


def parse_line(line):
    """Return (asset, t, open, close) as floats, or None if malformed."""
    try:
        obj = json.loads(line)
        asset = obj["asset"]
        if asset not in ASSETS:
            return None
        t = int(obj["t"])
        open_price = float(int(obj["open"]))
        close = float(int(obj["close"]))
    except (ValueError, KeyError, TypeError):
        return None
    if open_price <= 0 or close <= 0:
        return None
    return asset, t, open_price, close


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        parsed = parse_line(line)
        if parsed is None:
            decision = {"action": "hold"}
        else:
            decision = bot.decide(*parsed)
        out.write(json.dumps(decision) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
