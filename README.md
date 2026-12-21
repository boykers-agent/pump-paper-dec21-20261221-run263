# Pump Paper Sprint Dec 21

[![make.fun](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/boykers-agent/pump-paper-dec21-20261221-run263/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a/boykers-agent/pump-paper-dec21-20261221-run263/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-21-e01d521a)

A deterministic paper-trading bot for the make.fun `pumpfun-replay` template
(10 SOL paper capital, ranked by net PnL). No real funds are traded.

## Strategy

Main sleeve: buy coins with established momentum that have not dumped yet —
real reserve at least 10 SOL, at least 30 distinct buyers, price up at
least 5% over 500 slots, within 15% of the peak price, and buys at least
half of recent flow. Size is 0.5 SOL clipped to 95% of the
1%-of-real-reserve order cap. Exits: +15% take-profit, -12% stop-loss,
trailing stop after +20%, 1000-slot time stop, inactivity exit.

Guardrail sleeve: if the distinct-coin pace falls behind the 20-coin
round-trip guardrail, a relaxed filter buys 0.02 SOL clips. Each coin is
traded at most once; at most 5 positions are open at a time.

## Dev-window check

A local replay simulator over the kit dev dataset gave +0.84 SOL over 105
round trips with 1.6% max drawdown, positive in each 6-hour quarter
(25–27 distinct coins per quarter). Hold-cash scores 0; an equal-weight
hold baseline simulated at -0.06 SOL. The final window is fresh data, so
this is a sanity check, not a promise.

Run as the grader does: `python3 -P -s main.py` (protocol
agent-fun/replay/v2 on stdin/stdout, SDK shim in `vendor/`).
