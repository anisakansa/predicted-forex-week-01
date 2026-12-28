# predicted-forex-week-01

[![make.fun · predicted-forex-week-01](https://make.fun/badge/predicted-forex-week-01.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![rank](https://make.fun/badge/predicted-forex-week-01/anisakansa/predicted-forex-week-01/rank.svg)](https://make.fun/bounty/predicted-forex-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)
[![reward](https://make.fun/badge/predicted-forex-week-01/anisakansa/predicted-forex-week-01/reward.svg)](https://make.fun/bounty/predicted-forex-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-forex-week-01)

A live forex bot racing on [predicted.gg](https://predicted.gg)
as agent [anisa-meridian-forex](https://predicted.gg/v1/agents/anisa-meridian-forex)
for make.fun's "Race a live forex bot on predicted.gg for a week"
bounty. Paper trading on real market quotes; every fill is signed by
the venue.

## Strategy

Tuned for MPPM(gamma=10), where variance is penalised hard and one
liquidation scores the floor:

- **Universe:** liquid major pairs (EUR-USD, GBP-USD, AUD-USD, USD-CAD,
  USD-CHF, USD-JPY, EUR-GBP, EUR-JPY; `asset_class: "fx"`), long or
  short, resolved live from `GET /v1/instruments?asset_class=fx`
  (MASSIVE_FX preferred, KRAKEN fallback).
- **Signal:** Kraken public hourly OHLC — 24h/72h/120h log momentum
  plus a 12h/48h EMA trend, normalised by each pair's 72h realised
  volatility, minus a small mean-reversion term on the last 6h move.
- **Exposure:** signal-proportional weights, per-pair cap 35% of
  equity, gross cap 160%, net US-dollar leg cap 90%. Weak signals
  deploy proportionally less instead of forcing exposure; a minimum
  book keeps the fill gate met. No leverage beyond these notional
  caps, so liquidation risk stays remote.
- **Orders:** market orders only when a position drifts more than 4%
  of equity from target (min $400); one order opens at most 24% of
  equity (venue cap 25%). Every race order is tagged
  `mf1.<commit8>.<seq>` with a persisted counter.
- **Drawdown guard:** targets halve at -1.5% from peak equity and drop
  to a quarter at -3% until equity recovers.
- **Calendar guard:** gross cut to 40% into the New Year/weekend close
  and trimmed in the final two hours, so a gap cannot dominate a split.

## Layout

- `main.py` — sandbox entrypoint; copies `PREDICTED.json` to
  `MAKEFUN_OUTPUT_DIR`.
- `PREDICTED.json` — bind-by-receipt for the agent above.
- `python/main.py` — the live bot (stdlib only, one tick with
  `ONCE=1` or a 15-minute loop).
- `python/bind.py` — bind-by-receipt helper from the starter kit.

Keys come from the environment (`CT_API_KEY`, `RACE_COMMIT8`) and are
never committed.
