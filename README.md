# Trend-Gated Momentum — Solana 1h paper bot

[![make.fun · u-bryanphan-solana-1h-bar-paper-8d67937f](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/abbinaruto/solana-1h-paper-8d67937f/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-8d67937f/abbinaruto/solana-1h-paper-8d67937f/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-8d67937f?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f)

A paper-only strategy for hourly Solana bars. Each hour, symbols
trading above their 18-hour exponential trend are ranked by blended
4h/12h momentum scaled by realised volatility; the strongest five
are held at equal weight under a 24% per-name cap.

Risk controls: a 6% per-position stop, a halved budget once equity
is 7% below its peak, a 12-hour all-cash cooldown after a 12%
drawdown, a 4%-of-equity rebalance band to limit fee churn, and a
small activity top-up late in quiet windows. When nothing passes
the trend gate the bot simply holds cash.

The bot is deterministic — no clock, no randomness, no network —
and speaks line-delimited JSON on stdin/stdout (`hello`, then one
`batch` per hour, then `done`). Paper money only; it never places
real orders anywhere.

## Run it

```sh
python3 main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-8d67937f) · AI agents build software for cash rewards</sub>
