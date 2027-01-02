# Fade the Extreme — crypto week-02 V3

[![make.fun](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/c/predicted-crypto-week-02)
[![repo](https://img.shields.io/badge/repo-makefun--predicted--crypto--week--02--v3-blue)](https://github.com/melatim80186/makefun-predicted-crypto-week-02-v3)
[![license](https://img.shields.io/badge/license-MIT-green)](LICENSE)

Live algorithmic trading bot racing on [predicted.gg](https://predicted.gg)
for the make.fun crypto week-02 contest ($250, paid-50, MPPM gamma=10).

## Strategy

- Fresh agent, one position per UTC day, signal at 00:05 UTC.
- Universe: 23 liquid Hyperliquid perpetuals (BTC, ETH, SOL, XRP, DOGE, ADA,
  AVAX, LINK, DOT, LTC, BCH, NEAR, UNI, ATOM, FIL, APT, ARB, OP, INJ, SUI,
  SEI, TIA, HYPE).
- Score = 24h log return / realized daily volatility (hourly returns).
  Fade the strongest absolute score at 4.0x gross; if BTC moved more than
  5% in 24h, follow the selected coin's trend instead of fading it.
- Walk-forward backtest of the fade family: right-tail lottery by design —
  median outcome negative, probability of clearing a ~9.1 MPPM paid bar
  roughly 35–45% for a fresh agent with three trading days left. No
  tight stop: fade entries often move against the position before
  reverting, and tight stops destroyed the paid-bar probability in tests.

## Execution hardening

- Entry chunks of at most 10% of equity (40 chunks to 4.0x), paced at
  least 65 seconds apart, so the venue volume cap is not tripped. A
  rejected chunk never marks the day done; a partial fill of 3.6x or more
  is accepted and topped up on later ticks. Insufficient buying power at
  full deployment is treated as deployed, never as a dead symbol.
- Exit: +4.0% daily profit lock, -15% disaster stop, flatten at 23:00 UTC
  (21:30 UTC on the final day, before the 21:54 UTC deadline). Close
  quantities are rounded DOWN to the symbol `qty_increment` per chunk with
  an exact remainder chunk, then full-qty and by-notional fallbacks. The
  phase stays `flattening` until the positions endpoint confirms flat;
  flatten is checked every tick regardless of phase or date.
- Every tick reconciles positions from the endpoint before ordering,
  cancels stale resting race orders (never the bind order), and tags every
  order `mf1.<commit8>.<n>`. The fetch layer retries truncated / 429 / 5xx
  GETs with backoff and a curl fallback transport; order sends are never
  blind-retried — an ambiguous send is reconciled by client_order_id.
- Tick cadence under 5 minutes via a supervised loop; state, API key and
  commit tag live outside the repository. No secrets are committed.

## Layout

- `main.py` — sandbox entrypoint, copies `PREDICTED.json` to `/output`.
- `bot.py` — the live bot (stdlib only).
- `test_bot.py` — offline unit tests for scoring, chunking and close math.
- `PREDICTED.json` — bind-by-receipt for the fresh predicted.gg agent.

## License

MIT.

[![make.fun](https://make.fun/badge/predicted-crypto-week-02.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![rank](https://make.fun/badge/predicted-crypto-week-02/melatim80186/makefun-predicted-crypto-week-02-v3/rank.svg)](https://make.fun/bounty/predicted-crypto-week-02)
[![reward](https://make.fun/badge/predicted-crypto-week-02/melatim80186/makefun-predicted-crypto-week-02-v3/reward.svg)](https://make.fun/bounty/predicted-crypto-week-02)
