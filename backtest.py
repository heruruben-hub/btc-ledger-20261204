#!/usr/bin/env python3
"""Local simulator for the btc-ledger/v1 ledger rules.

Usage: python3 backtest.py <kit-dataset-dir> [bot.py]

Reads the kit's dev dataset (USD candles for BTC/ETH/SOL/RAY, scaled by
10^12), converts each asset candle to pBTC per whole unit by dividing
by the BTC candle of the same step, feeds the bot one line at a time in
ETH, SOL, RAY order, and settles orders exactly as the rules describe:
20-100% of total holdings, fills at the next candle's open, 0.3% fee,
integer pBTC amounts throughout.  Prints final BTC, worst drawdown,
score = final * (1 - worst drawdown), and the filled-trade count.
Tooling only; the bot itself does not depend on this file.
"""

import gzip
import json
import os
import subprocess
import sys

ASSETS = ("ETH", "SOL", "RAY")
START = 1_000_000_000_000          # 1 BTC in pBTC
FEE_NUM, FEE_DEN = 9970, 10000     # keep 99.7% after the 0.3% fee
UNIT = 10 ** 12                    # quantity scale: 10^-12 units


def load_series(path):
    rows = {}
    with gzip.open(path, "rt") as fh:
        for line in fh:
            row = json.loads(line)
            rows[row["t"]] = row
    return rows


def to_pbtc(asset_row, btc_row):
    """Asset candle quoted in BTC: USD price over BTC USD price."""
    out = {"t": asset_row["t"]}
    for key, btc_key in (("open", "o"), ("close", "c")):
        out[key] = int(asset_row[key[0]]) * UNIT // int(btc_row[btc_key])
    # High/low are information only in the real feed; widen them the
    # same way the rules describe, from the opposite BTC extreme.
    out["high"] = int(asset_row["h"]) * UNIT // int(btc_row["l"])
    out["low"] = int(asset_row["l"]) * UNIT // int(btc_row["h"])
    out["high"] = max(out["high"], out["open"], out["close"])
    out["low"] = min(out["low"], out["open"], out["close"])
    return out


def value(qty, price):
    return qty * price // UNIT


class Ledger:
    def __init__(self):
        self.btc = START
        self.qty = {a: 0 for a in ASSETS}
        self.latest_close = {}
        self.pending = []          # orders decided this step, fill next
        self.trades = 0

    def equity(self):
        total = self.btc
        for asset in ASSETS:
            if self.qty[asset] and asset in self.latest_close:
                total += value(self.qty[asset], self.latest_close[asset])
        return total

    def decide(self, asset, decision):
        if not isinstance(decision, dict):
            return
        action = decision.get("action")
        pct = decision.get("pct")
        if action not in ("buy", "sell") or set(decision) != {"action", "pct"}:
            return
        if not isinstance(pct, (int, float)) or pct != int(pct):
            return
        pct = int(pct)
        if not 20 <= pct <= 100:
            return
        equity = self.equity()
        if action == "buy":
            spend = equity * pct // 100
            reserved = sum(o[2] for o in self.pending if o[0] == "buy")
            if spend > self.btc - reserved:
                return
            self.pending.append(("buy", asset, spend))
        else:
            if self.qty[asset] == 0 or asset not in self.latest_close:
                return
            amount = (equity * pct // 100) * UNIT // self.latest_close[asset]
            amount = min(amount, self.qty[asset])
            if amount == 0:
                return
            self.pending.append(("sell", asset, amount))

    def fill_pending(self, candles):
        """Fill last step's orders at this step's opens, in order."""
        orders, self.pending = self.pending, []
        for kind, asset, amount in orders:
            candle = candles.get(asset)
            if candle is None:
                continue           # no candle next step: rejected
            if kind == "buy":
                qty = (amount * FEE_NUM // FEE_DEN) * UNIT // candle["open"]
                if qty == 0:
                    continue
                self.btc -= amount
                self.qty[asset] += qty
            else:
                qty = min(amount, self.qty[asset])
                if qty == 0:
                    continue
                proceeds = value(qty, candle["open"]) * FEE_NUM // FEE_DEN
                self.qty[asset] -= qty
                self.btc += proceeds
            self.trades += 1

    def close_out(self):
        final = self.btc
        for asset in ASSETS:
            if self.qty[asset]:
                gross = value(self.qty[asset], self.latest_close[asset])
                final += gross * FEE_NUM // FEE_DEN
        return final


def run(dataset_dir, bot_path):
    candles_dir = os.path.join(dataset_dir, "candles")
    btc = load_series(os.path.join(candles_dir, "BTC.ndjson.gz"))
    series = {a: load_series(os.path.join(candles_dir, a + ".ndjson.gz"))
              for a in ASSETS}
    steps = sorted(btc)
    ledger = Ledger()
    curve = [START]
    proc = subprocess.Popen(
        [sys.executable, bot_path],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        for t in steps:
            candles = {}
            for asset in ASSETS:
                if t in series[asset]:
                    candles[asset] = to_pbtc(series[asset][t], btc[t])
            ledger.fill_pending(candles)
            for asset in ASSETS:
                candle = candles.get(asset)
                if candle is None:
                    continue
                ledger.latest_close[asset] = candle["close"]
                line = {"asset": asset, "t": t,
                        "open": str(candle["open"]),
                        "high": str(candle["high"]),
                        "low": str(candle["low"]),
                        "close": str(candle["close"]),
                        "volume": "0"}
                proc.stdin.write(json.dumps(line) + "\n")
                proc.stdin.flush()
                answer = proc.stdout.readline()
                if not answer:
                    raise RuntimeError("bot exited before the last line")
                try:
                    decision = json.loads(answer)
                except ValueError:
                    decision = None
                ledger.decide(asset, decision)
            curve.append(ledger.equity())
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)
    ledger.pending = []            # orders on the last step never fill
    final = ledger.close_out()
    curve.append(final)
    peak = curve[0]
    worst_ratio_num, worst_ratio_den = 1, 1
    for equity in curve:
        peak = max(peak, equity)
        if equity * worst_ratio_den < worst_ratio_num * peak:
            worst_ratio_num, worst_ratio_den = equity, peak
    score = final * worst_ratio_num // worst_ratio_den
    drawdown_ppm = (worst_ratio_den - worst_ratio_num) * 10 ** 6 \
        // worst_ratio_den
    print("steps=%d trades=%d final_btc=%.6f drawdown=%.4f%% "
          "score_btc=%.6f" % (len(steps), ledger.trades, final / UNIT,
                              drawdown_ppm / 10000, score / UNIT))
    return score


if __name__ == "__main__":
    dataset = sys.argv[1] if len(sys.argv) > 1 else "dataset"
    bot = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "main.py")
    run(dataset, bot)
