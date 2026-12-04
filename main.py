# BTC Ledger bot: a conservative, drawdown-aware relative-strength trend follower.
#
# The market (agent-fun/btc-ledger/v1): the bot starts with 1 BTC of paper money and trades
# ETH, SOL and RAY quoted in BTC over 288 fifteen-minute steps. One JSON candle line arrives
# per asset per step (order ETH, SOL, RAY); exactly one JSON decision line goes back per line:
# {"action":"hold"} | {"action":"buy","pct":N} | {"action":"sell","pct":N}, N a whole number
# 20..100, percent of total holdings. Orders fill at the asset's next candle open with a 0.3%
# fee; an order whose asset has no candle at the next step (or decided on the last step) is
# rejected. The score is final BTC x (1 - worst drawdown), so drawdown is punished twice:
# once in the final balance and once as a multiplier. At least one filled trade is required
# to be prize-eligible.
#
# Strategy in one paragraph: hold BTC almost all the time. Open at most one position, sized
# at the 20% minimum, and only when an asset is in a strong, volatility-adjusted uptrend
# against BTC (2-hour return above max(0.8%, 2.5 sigma of its own recent 2-hour moves), fast
# EMA above slow EMA, close above both, no vertical spike in the last hour). Exit fast when
# the trend breaks (close below the fast EMA), on a 1.2% trailing stop from the best close
# since entry, a 1.5% hard stop, after 64 steps (16h), or near the end of the window. If no
# trade has filled by step 200, buy 20% anyway and sell 8 steps later: a forced round trip
# costs roughly 0.12% of equity in fees, cheap insurance against the zero-trade bar.
# See STRATEGY.md for the full reasoning and dev-window numbers.
#
# Deterministic, standard library only, no network, no randomness: two runs on the same
# candles give identical decisions. The grader runs `python3 -P -s main.py`.

import json
import math
import sys

STEP_MS = 15 * 60_000
HOLD = {"action": "hold"}

# --- parameters (chosen on the dev window for robustness, see STRATEGY.md) ---
BUY_PCT = 20            # minimum size: caps both drawdown and fee drag
EMA_FAST = 8            # 2h
EMA_SLOW = 24           # 6h
RET_WIN = 8             # entry return window: 2h
RET_MIN = 0.008         # entry return must exceed 0.8% ...
VOL_K = 2.5             # ... and 2.5 sigma of the asset's own recent 2h moves
VOL_WIN = 48            # log returns used for the volatility estimate (12h)
SPIKE_CAP = 0.02        # skip entries after a >2% move in the last hour (don't chase)
WARMUP_STEP = 24        # no entries before step 24 (EMAs/volatility need history)
LAST_ENTRY_STEP = 258   # no new trend entries after step 258
TRAIL_STOP = 0.012      # exit 1.2% below the best close since entry
HARD_STOP = 0.015       # exit 1.5% below the entry decision close
MAX_HOLD = 64           # exit after 64 steps (16h) whatever happens
FLATTEN_STEP = 282      # exit any position from step 282 (window is 288 steps)
COOLDOWN = 8            # steps to wait after an exit fill before entering again
FORCE_STEP = 200        # if nothing has filled by here, force one small round trip
FORCE_HOLD = 8          # sell the forced position after 8 steps
FORCE_LAST_STEP = 286   # last step a forced buy can still fill (at the final open)


class Bot:
    """Stateful decision maker: feed it one candle line, get one decision dict."""

    def __init__(self):
        self.step = -1            # index of the current 15-minute step (distinct t seen)
        self.last_t = None
        self.closes = {}          # asset -> recent closes (float, BTC per unit)
        self.ema_fast = {}
        self.ema_slow = {}
        self.holding = None       # asset currently held (assumed filled), or None
        self.pending = None       # (asset, side, decision_t, decision_close) awaiting fill
        self.entry_step = 0
        self.entry_ref = 0.0      # close on the buy decision line
        self.peak = 0.0           # best close since entry
        self.cooldown_until = -1
        self.filled = 0           # assumed filled trades so far
        self.forced = False       # the current/next position is the insurance trade

    # -- order bookkeeping -------------------------------------------------
    def _resolve_pending(self, asset, t, close):
        """An order decided at t0 filled at the open of the asset's next candle, which is
        the line closing at t0 + 15min. If that line never came (no candle that step) the
        order was rejected. Resolution happens on the asset's next line, or by timeout
        once any later step's line proves the fill candle never arrived."""
        pend = self.pending
        if pend is None:
            return
        p_asset, side, p_t, p_close = pend
        if asset == p_asset:
            if t == p_t + STEP_MS:
                self.filled += 1
                if side == "buy":
                    self.holding = asset
                    self.entry_step = self.step
                    self.entry_ref = p_close
                    self.peak = close
                else:
                    self.holding = None
                    self.cooldown_until = self.step + COOLDOWN
            self.pending = None
        elif t > p_t + STEP_MS:
            # The fill step has passed without a line for that asset: rejected.
            self.pending = None

    # -- main decision ------------------------------------------------------
    def decide(self, asset, t, close):
        if t != self.last_t:
            self.step += 1
            self.last_t = t
        step = self.step

        hist = self.closes.setdefault(asset, [])
        hist.append(close)
        if len(hist) > VOL_WIN + RET_WIN + 2:
            del hist[: len(hist) - (VOL_WIN + RET_WIN + 2)]
        a_fast = 2.0 / (EMA_FAST + 1)
        a_slow = 2.0 / (EMA_SLOW + 1)
        self.ema_fast[asset] = close if asset not in self.ema_fast else \
            self.ema_fast[asset] + a_fast * (close - self.ema_fast[asset])
        self.ema_slow[asset] = close if asset not in self.ema_slow else \
            self.ema_slow[asset] + a_slow * (close - self.ema_slow[asset])

        self._resolve_pending(asset, t, close)

        # Holding this asset: only look for an exit.
        if self.holding == asset:
            if close > self.peak:
                self.peak = close
            held = step - self.entry_step
            exit_now = (
                close < self.ema_fast[asset]                       # trend break
                or close < self.peak * (1.0 - TRAIL_STOP)          # trailing stop
                or close < self.entry_ref * (1.0 - HARD_STOP)      # hard stop
                or held >= MAX_HOLD                                # stale position
                or step >= FLATTEN_STEP                            # end of window
                or (self.forced and held >= FORCE_HOLD)            # insurance trip done
            )
            if exit_now and self.pending is None:
                self.pending = (asset, "sell", t, close)
                return {"action": "sell", "pct": 100}
            return HOLD

        # One position at a time, and never stack orders.
        if self.holding is not None or self.pending is not None:
            return HOLD

        # Insurance: at least one filled trade is required for a prize. If the trend
        # filter never fired, buy the minimum size on the first line of the step and
        # sell it FORCE_HOLD steps later (exit rules above may cut it sooner).
        if self.filled == 0 and FORCE_STEP <= step <= FORCE_LAST_STEP:
            self.forced = True
            self.pending = (asset, "buy", t, close)
            return {"action": "buy", "pct": BUY_PCT}

        # Trend entry.
        if step < WARMUP_STEP or step > LAST_ENTRY_STEP or step < self.cooldown_until:
            return HOLD
        if len(hist) <= RET_WIN:
            return HOLD
        ema_f = self.ema_fast[asset]
        ema_s = self.ema_slow[asset]
        if not (ema_f > ema_s and close > ema_f and close > ema_s):
            return HOLD
        ret = hist[-1] / hist[-1 - RET_WIN] - 1.0
        if ret <= RET_MIN:
            return HOLD
        # Volatility-adjusted bar: the 2h move must be exceptional for this asset,
        # not just noise. sigma from the last VOL_WIN one-candle log returns.
        rets = [math.log(hist[i] / hist[i - 1]) for i in range(max(1, len(hist) - VOL_WIN), len(hist))]
        if len(rets) > 8:
            mean = sum(rets) / len(rets)
            var = sum((r - mean) ** 2 for r in rets) / len(rets)
            thresh = max(RET_MIN, VOL_K * math.sqrt(var) * math.sqrt(RET_WIN))
            if ret <= thresh:
                return HOLD
        # Don't chase a vertical last hour.
        if len(hist) >= 5 and hist[-1] / hist[-5] - 1.0 >= SPIKE_CAP:
            return HOLD
        self.pending = (asset, "buy", t, close)
        return {"action": "buy", "pct": BUY_PCT}

    def decide_line(self, line):
        """One input line -> one decision. Anything unreadable is a hold, so the bot
        stays in lockstep whatever arrives."""
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t, close = c.get("asset"), c.get("t"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(close) > 20:  # a U64 has at most 20 digits
            return HOLD
        price = int(close)
        if price <= 0:
            return HOLD
        return self.decide(asset, t, price / 1e12)


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide_line(line), separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
