# Exact local simulator for the BTC Ledger rules, used to tune main.py on the dev window.
#
# Usage: python3 backtest.py <kit-dataset-dir>
#   e.g. python3 backtest.py ../btc-ledger-kit/u-elha-...-kit/dataset
#
# It rebuilds the BTC-quoted ratio candles from the kit's USD candles exactly as the
# harness does (open = floor(asset_usd_open * 1e12 / btc_usd_open), close likewise, high/low
# widened), then replays decisions through an integer ledger that mirrors the rules:
# fills at the next step's open, 0.3% fee per trade, minimum sizing handled by the bot,
# final liquidation at the latest close minus fee, equity curve with worst drawdown, and
# score = final BTC x (1 - worst drawdown). It reports this bot, a hold bot (exactly
# 1 BTC, 0 trades -- the simulator sanity check) and the kit's momentum baseline logic,
# on the full dev window and on each half separately.
#
# This file is tooling only; the bot (main.py) does not depend on it.

import gzip
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from main import Bot  # noqa: E402

ASSETS = ["ETH", "SOL", "RAY"]
STEP_MS = 900_000
START = 10**12  # 1 BTC in pBTC


def load_usd(dataset_dir, symbol):
    rows = []
    with gzip.open(os.path.join(dataset_dir, "candles", symbol + ".ndjson.gz"), "rt") as f:
        for line in f:
            d = json.loads(line)
            rows.append({"t": d["t"], "o": int(d["o"]), "h": int(d["h"]),
                         "l": int(d["l"]), "c": int(d["c"])})
    return rows


def ratio_candles(dataset_dir):
    btc = {r["t"]: r for r in load_usd(dataset_dir, "BTC")}
    out = {}
    for sym in ASSETS:
        rows = []
        for a in load_usd(dataset_dir, sym):
            b = btc.get(a["t"])
            if b is None:
                continue
            o = a["o"] * 10**12 // b["o"]
            c = a["c"] * 10**12 // b["c"]
            rows.append({
                "asset": sym, "t": a["t"], "open": o, "close": c,
                "high": max(o, c, a["h"] * 10**12 // b["l"]),
                "low": min(o, c, a["l"] * 10**12 // b["h"]),
            })
        out[sym] = rows
    return out


def simulate(ratio, decide_factory, lo=0, hi=None):
    """decide_factory() -> fn(asset, candle) -> (action, pct). Exact integer ledger."""
    ts = sorted({r["t"] for s in ASSETS for r in ratio[s]})
    ts = ts[lo:hi]
    by = {s: {r["t"]: r for r in ratio[s]} for s in ASSETS}
    steps = [(t, {s: by[s][t] for s in ASSETS if t in by[s]}) for t in ts]
    decide = decide_factory()
    bal = START
    pos = {s: 0 for s in ASSETS}
    latest = {}
    pending = []
    equity = [bal]
    trades = 0
    fees = 0
    for i, (t, candles) in enumerate(steps):
        for asset, side, amt in pending:  # fills at this step's opens, decision order
            if asset not in candles:
                continue  # rejected: no candle at the fill step
            o = candles[asset]["open"]
            if side == "buy":
                qty = (amt * 9970 // 10000) * 10**12 // o
                if qty == 0:
                    continue
                bal -= amt
                pos[asset] += qty
                trades += 1
                fees += amt - amt * 9970 // 10000
            else:
                qty = min(amt, pos[asset])
                if qty == 0:
                    continue
                gross = qty * o // 10**12
                proceeds = gross * 9970 // 10000
                bal += proceeds
                pos[asset] -= qty
                trades += 1
                fees += gross - proceeds
        pending = []
        orders = []
        for s in ASSETS:
            if s not in candles:
                continue
            c = candles[s]
            latest[s] = c["close"]
            action, pct = decide(s, c)
            if action == "hold":
                continue
            total = bal + sum(pos[a] * latest[a] // 10**12 for a in ASSETS if a in latest)
            if action == "buy":
                spend = total * pct // 100
                reserved = sum(amt for _, sd, amt in orders if sd == "buy")
                if spend > bal - reserved:
                    continue
                orders.append((s, "buy", spend))
            else:
                want = total * pct // 100
                qty = want * 10**12 // latest[s]
                if qty >= pos[s]:
                    qty = pos[s]
                reserved = sum(amt for a, sd, amt in orders if sd == "sell" and a == s)
                qty = min(qty, pos[s] - reserved)
                if qty <= 0:
                    continue
                orders.append((s, "sell", qty))
        if i < len(steps) - 1:
            pending = orders
        equity.append(bal + sum(pos[a] * latest[a] // 10**12 for a in ASSETS if a in latest))
    final = bal
    for s in ASSETS:  # closing sale at latest close, same fee, not a trade
        if pos[s] > 0:
            gross = pos[s] * latest[s] // 10**12
            proceeds = gross * 9970 // 10000
            final += proceeds
            fees += gross - proceeds
    equity.append(final)
    peak = equity[0]
    keep_num, keep_den = equity[0], equity[0]
    for e in equity:
        peak = max(peak, e)
        if e * keep_den < keep_num * peak:  # e/peak is the smallest so far
            keep_num, keep_den = e, peak
    score = final * keep_num // keep_den
    return {
        "score": score / 1e12,
        "final": final / 1e12,
        "dd_pct": (1 - keep_num / keep_den) * 100,
        "trades": trades,
        "fees": fees / 1e12,
    }


def bot_factory():
    bot = Bot()

    def decide(asset, candle):
        line = json.dumps({
            "asset": asset, "t": candle["t"], "open": str(candle["open"]),
            "high": str(candle["high"]), "low": str(candle["low"]),
            "close": str(candle["close"]), "volume": "0",
        }, separators=(",", ":"))
        d = bot.decide_line(line)
        return d["action"], d.get("pct", 0)

    return decide


def hold_factory():
    return lambda asset, candle: ("hold", 0)


def momentum_factory():
    """The kit baseline: buy 20% on an up candle when flat, sell 100% on a down candle."""
    held = {s: False for s in ASSETS}
    pend = {}

    def decide(asset, candle):
        if asset in pend and candle["t"] == pend[asset][1] + STEP_MS:
            held[asset] = pend[asset][0] == "buy"
        pend.pop(asset, None)
        if candle["close"] > candle["open"] and not held[asset]:
            pend[asset] = ("buy", candle["t"])
            return ("buy", 20)
        if candle["close"] < candle["open"] and held[asset]:
            pend[asset] = ("sell", candle["t"])
            return ("sell", 100)
        return ("hold", 0)

    return decide


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    ratio = ratio_candles(sys.argv[1])
    n = len({r["t"] for s in ASSETS for r in ratio[s]})
    print(f"dev window: {n} steps")
    for label, factory in [("this bot", bot_factory), ("hold", hold_factory),
                           ("momentum baseline", momentum_factory)]:
        for window, lo, hi in [("full", 0, n), ("half 1", 0, n // 2), ("half 2", n // 2, n)]:
            r = simulate(ratio, factory, lo, hi)
            print(f"{label:18s} {window:6s} score={r['score']:.6f} BTC  final={r['final']:.6f}  "
                  f"worst DD={r['dd_pct']:.3f}%  trades={r['trades']}  fees={r['fees']:.6f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
