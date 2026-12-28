"""Live forex bot for predicted-forex-week-01 (stdlib only).

Strategy, tuned for MPPM(gamma=10) where variance is penalised hard
and one liquidation scores the floor:

- Universe: liquid major pairs on predicted.gg (asset_class "fx"),
  long or short, never both in one pair. The bot reads
  GET /v1/instruments?asset_class=fx each tick and trades only pairs
  the venue currently lists (MASSIVE_FX preferred, KRAKEN fallback).
- Signal per pair from Kraken public hourly OHLC (no key): 24h, 72h
  and 120h log momentum plus a 12h/48h EMA trend, each normalised by
  the pair's own 72h realised volatility, minus a small mean-reversion
  term on the last 6h move so the bot does not chase a spike.
- Target weights are signal-proportional (tanh), per-pair capped at
  35% of equity, gross capped at 160% of equity, and the net US-dollar
  leg capped at 90% so one dollar move cannot dominate a daily split.
  Weak signals deploy proportionally less; a minimum book across the
  strongest pairs keeps the >=10 fill gate comfortably met.
- Rebalance only when a position drifts more than 4% of equity from
  target (min order $400), which keeps fills meaningful (target
  roughly 50-80 over the week) without churn. One order opens or adds
  at most 24% of equity (venue cap is 25%); a pure reduction may close
  the whole position in one order.
- Drawdown guard: targets halve at -1.5% from peak equity and drop to
  a quarter at -3% until equity recovers.
- Calendar guard: gross is cut to 40% into the New Year / weekend
  close (from 2026-12-31 20:00 UTC) and restored when the market
  reopens (2027-01-03 22:00 UTC), so a weekend gap cannot dominate
  the final split. Gross is also trimmed in the last two hours.
- Every race order is tagged mf1.<commit8>.<n> with a persisted
  counter. Transport is curl (urllib drops through some proxies);
  config, including the Authorization header, goes over stdin, never
  argv. HTTP 429 ends the tick with no retry.

Runs one tick with ONCE=1 (cron watchdog) or loops every
POLL_INTERVAL_SEC. State (peak equity, order counter) persists in
STATE_PATH. Keys come from the environment only and are never
committed.
"""

from __future__ import annotations

import io
import json
import math
import os
import subprocess
import sys
import time
import urllib.error
from datetime import datetime, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
KRAKEN = "https://api.kraken.com/0/public"
USER_AGENT = "predicted-forex-week-01-bot"
# Preferred pairs in order; venue suffix resolved live per tick.
PAIRS = ["EUR-USD", "GBP-USD", "AUD-USD", "USD-CAD",
         "USD-CHF", "USD-JPY", "EUR-GBP", "EUR-JPY"]
GROSS_CAP = 1.60
USD_CAP = 0.90
PAIR_CAP = 0.35
ORDER_CAP = 0.24
DRIFT = 0.04
MIN_ORDER = 400.0
WEEKEND_CUT = datetime(2026, 12, 31, 20, 0, tzinfo=timezone.utc)
WEEKEND_END = datetime(2027, 1, 3, 22, 0, tzinfo=timezone.utc)
FINAL_TRIM = datetime(2027, 1, 4, 20, 0, tzinfo=timezone.utc)


def http_json(url, payload=None, key="", method=None):
    """JSON over curl; config (incl. auth header) via stdin, never argv."""
    def esc(s):
        return s.replace("\\", "\\\\").replace('"', '\\"')

    lines = [f'url = "{esc(url)}"', "silent", "show-error",
             "max-time = 30",
             'header = "Accept: application/json"',
             f'header = "User-Agent: {USER_AGENT}"',
             'write-out = "\\n%{http_code}"']
    if method:
        lines.append(f'request = "{method}"')
    if payload is not None:
        lines.append('header = "Content-Type: application/json"')
        lines.append(f'data = "{esc(json.dumps(payload))}"')
    if key:
        lines.append(f'header = "Authorization: Bearer {esc(key)}"')
    config = "\n".join(lines) + "\n"

    last_err = None
    for attempt in range(3):
        if attempt:
            time.sleep(2 * attempt)
        try:
            proc = subprocess.run(["curl", "-K", "-"], input=config,
                                  capture_output=True, text=True,
                                  timeout=40)
        except Exception as exc:  # curl spawn/timeout: retry
            last_err = exc
            continue
        body, _, code_s = proc.stdout.rpartition("\n")
        try:
            code = int(code_s.strip())
        except ValueError:
            code = 0
        if proc.returncode != 0 or code == 0:
            last_err = RuntimeError(
                f"curl exit {proc.returncode}: {proc.stderr.strip()[:200]}")
            continue
        if code == 429:  # rate limited: hard stop, no retry this tick
            raise urllib.error.HTTPError(
                url, code, "rate limited", None,
                io.BytesIO(body.encode()))
        if code >= 500:
            last_err = urllib.error.HTTPError(
                url, code, "server error", None,
                io.BytesIO(body.encode()))
            continue
        if code >= 400:
            raise urllib.error.HTTPError(
                url, code, "http error", None,
                io.BytesIO(body.encode()))
        return json.loads(body) if body.strip() else {}
    raise last_err if last_err else RuntimeError("http_json failed")


def log(msg):
    print(f"[{datetime.now(timezone.utc).isoformat()}] {msg}", flush=True)


def kraken_closes(pair):
    """Hourly closes for e.g. EUR-USD from Kraken public OHLC."""
    doc = http_json(f"{KRAKEN}/OHLC?pair={pair.replace('-', '')}"
                    "&interval=60")
    if doc.get("error"):
        raise RuntimeError(f"Kraken {pair}: {doc['error']}")
    series = next(v for k, v in doc["result"].items() if k != "last")
    return [float(c[4]) for c in series if float(c[4]) > 0]


def ema(vals, span):
    k = 2.0 / (span + 1)
    out = vals[0]
    for v in vals[1:]:
        out = v * k + out * (1 - k)
    return out


def signal(pair):
    """Vol-normalised trend score in roughly [-1, 1] plus last price."""
    closes = kraken_closes(pair)
    if len(closes) < 130:
        return 0.0, closes[-1] if closes else 0.0
    now = closes[-1]
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(len(closes) - 72, len(closes))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / max(1, len(rets) - 1)
    daily_vol = max(0.0015, math.sqrt(var) * math.sqrt(24))
    mom24 = math.log(now / closes[-25])
    mom72 = math.log(now / closes[-73])
    mom120 = math.log(now / closes[-121])
    trend = math.log(ema(closes, 12) / ema(closes, 48))
    spike6 = math.log(now / closes[-7])
    z = (0.9 * mom24 + 0.7 * mom72 + 0.5 * mom120 + 1.4 * trend) \
        / daily_vol - 0.35 * spike6 / daily_vol
    return math.tanh(z), now


def usd_leg(pair, weight):
    """Signed US-dollar exposure of a pair weight (approx)."""
    base, _, quote = pair.partition("-")
    if quote == "USD":
        return -weight  # long EUR-USD is short dollars
    if base == "USD":
        return weight
    return 0.0  # crosses: no direct dollar leg


def targets(signals, scale):
    """Signal-proportional weights under gross/USD/pair caps."""
    w = {}
    for pair, s in signals.items():
        if abs(s) < 0.06:
            s = 0.0
        w[pair] = s
    gross = sum(abs(v) for v in w.values())
    if gross <= 0:
        # No signal anywhere: minimum diversified book on the first
        # pairs so the fill gate is met while staying near-flat.
        return {p: (0.10 if i < 4 else 0.0)
                for i, p in enumerate(signals)}
    # Weak signals deploy proportionally less than the gross cap.
    deploy = GROSS_CAP * scale * min(1.0, gross / 2.2)
    deploy = max(deploy, 0.55 * scale)  # minimum book for the fill gate
    w = {p: v / gross * deploy for p, v in w.items()}
    for p in w:
        w[p] = max(-PAIR_CAP, min(PAIR_CAP, w[p]))
    # Trim the dollar leg: scale down pairs adding to the imbalance.
    net_usd = sum(usd_leg(p, v) for p, v in w.items())
    if abs(net_usd) > USD_CAP:
        excess = abs(net_usd) - USD_CAP
        contrib = {p: abs(usd_leg(p, v)) for p, v in w.items()
                   if usd_leg(p, v) * net_usd > 0}
        total = sum(contrib.values())
        if total > 0:
            for p, c in contrib.items():
                w[p] -= math.copysign(min(abs(w[p]), excess * c / total),
                                      w[p])
    return w


def calendar_scale(now):
    if WEEKEND_CUT <= now < WEEKEND_END:
        return 0.40
    if now >= FINAL_TRIM:
        return 0.35
    return 1.0


def resolve_symbols(key):
    """Map each preferred pair to the venue symbol listed right now."""
    doc = http_json(API + "/v1/instruments?asset_class=fx&limit=200",
                    key=key)
    listed = {}
    for item in doc.get("items", []):
        sym = str(item.get("symbol", ""))
        pair = sym.split(".")[0]
        if item.get("close_only"):
            continue
        # Prefer MASSIVE_FX (broader list), keep KRAKEN as fallback.
        if pair not in listed or sym.endswith(".MASSIVE_FX"):
            listed[pair] = sym
    return {p: listed[p] for p in PAIRS if p in listed}


def tick(key, commit8, state):
    account = http_json(API + "/v1/account", key=key)
    equity = float(account["equity"])
    state["peak"] = max(state.get("peak", 0.0), equity)
    dd = 1.0 - equity / state["peak"] if state["peak"] else 0.0
    scale = 1.0 if dd < 0.015 else (0.5 if dd < 0.03 else 0.25)
    scale *= calendar_scale(datetime.now(timezone.utc))

    symbols = resolve_symbols(key)
    if not symbols:
        raise RuntimeError("no fx instruments listed")

    positions = {}
    for item in http_json(API + "/v1/positions", key=key).get("items", []):
        if item.get("asset_class") == "fx":
            positions[item["symbol"]] = float(
                item.get("market_value") or 0.0)

    signals = {}
    for pair in symbols:
        try:
            signals[pair], _price = signal(pair)
        except Exception as exc:
            log(f"{pair} signal failed, holding: {exc}")
            signals[pair] = 0.0
    tgt = targets(signals, scale)
    log(f"equity {equity:.2f} dd {dd:.4f} scale {scale:.2f} "
        f"signals { {p: round(s, 3) for p, s in signals.items()} } "
        f"targets { {p: round(t, 3) for p, t in tgt.items()} }")

    for pair, symbol in symbols.items():
        current = positions.get(symbol, 0.0)
        # Also count a same-pair position on the other venue suffix.
        for sym, val in positions.items():
            if sym != symbol and sym.split(".")[0] == pair:
                current += val
        delta = tgt[pair] * equity - current
        if abs(delta) < max(MIN_ORDER, DRIFT * equity):
            continue
        opening = (delta > 0) == (tgt[pair] > 0) and \
            abs(tgt[pair] * equity) > abs(current)
        if opening:
            delta = math.copysign(min(abs(delta), ORDER_CAP * equity),
                                  delta)
        state["seq"] += 1
        body = {
            "client_order_id": f"mf1.{commit8}.{state['seq']}",
            "symbol": symbol,
            "asset_class": "fx",
            "side": "buy" if delta > 0 else "sell",
            "type": "market",
            "notional": f"{abs(delta):.2f}",
            "time_in_force": "gtc",
        }
        try:
            resp = http_json(API + "/v1/orders", body, key=key)
            order = resp.get("order", {})
            log(f"{body['side']} ${body['notional']} {symbol} "
                f"id={body['client_order_id']} "
                f"status={order.get('status')} "
                f"filled={order.get('filled_qty')}")
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                raise
            log(f"{symbol} refused HTTP {exc.code}: "
                f"{exc.read().decode(errors='replace')[:300]}")


def main():
    key = os.environ["CT_API_KEY"].strip()
    commit8 = os.environ["RACE_COMMIT8"].strip().lower()
    state_path = os.environ.get("STATE_PATH", "/tmp/forex-week-state.json")
    state = {"seq": int(time.time()), "peak": 0.0}
    if os.path.exists(state_path):
        try:
            state.update(json.load(open(state_path)))
        except Exception:
            pass

    while True:
        try:
            tick(key, commit8, state)
        except Exception as exc:  # keep the loop alive, log and retry
            log(f"tick error: {exc}")
        with open(state_path, "w") as fh:
            json.dump(state, fh)
        if os.environ.get("ONCE") == "1":
            break
        time.sleep(int(os.environ.get("POLL_INTERVAL_SEC", "900")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
