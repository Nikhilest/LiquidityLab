# Fund Liquidity Stress-Testing Simulator

*Repository identifier: LiquidityLab · Version 1*

An AI-assisted V1 of an offline simulator for a fictional open-end fund. It models withdrawals, trading costs and dated settlements. All inputs are synthetic. Use it for experiments and interview demonstrations, with no live trading, investment advice or production risk estimates.

## Run locally

Run these commands from the repository root with Python 3.10 or later. V1 was tested with Python 3.14.2 and uses only the standard library.

```text
python -B liquiditylab.py
python -B liquiditylab.py --trace
python -B liquiditylab.py --runs 1000 --seed 29
python -B -m unittest -v
```

The default fixture is `stress.json`. To try another scenario, copy it to a new JSON file and pass `--fixture .\your-file.json`. With `--runs`, the generator replaces the fixture's requests and forecasts but keeps its fund settings. Use `--trace` on a single scenario to inspect every day.

## Model and accounting

Amounts are USD at constant mid prices. The opening fund holds $10M cash, $30M government bonds and $60M corporate bonds. The two securities settle in one and two business days respectively. Each day is one business day. The spreads, trading volumes, impact coefficients and capacities are invented.

1. Receive proceeds scheduled for today. Pay as much as possible of the outstanding obligations with settled cash.
2. Record any overdue balance. Book today's request as a liability due tomorrow. Reject requests above the remaining NAV before new trades.
3. Decide sales with today's state and the supplied forecast. Reduce holdings immediately and schedule net proceeds for settlement. A sale never directly increases cash.
4. Continue after the last request until the obligations and proceeds clear or no more progress is possible. Report any unpaid amount.

For a sale of gross value x, full spread s in basis points, volume V and impact coefficient k, the execution cost is `x * s / 20000 + k * x² / V`. Net proceeds equal gross value minus this cost. The impact is temporary and applied to aggregate sales of each security on each day. Maximum sales are bounded by holdings and daily capacity. An asset's marginal cost must stay below one dollar per dollar sold.

Each row reconciles `NAV = cash + holdings + pending proceeds - liabilities` with `initial NAV - booked requests - execution costs`. Paying a liability and settling a receivable are balance-sheet transfers. The engine uses floating point with a small reconciliation tolerance.

## Policies

- **Cash-first** uses cash and proceeds due tomorrow, then sells T+1 assets in ascending initial marginal cost. It sells slower assets for any residual liability after accounting for all pending proceeds.
- **Pro-rata** targets the fraction of each security equal to the new request divided by pre-request NAV, subject to caps. If this basket cannot fund the deadline, it switches to the cash-first rule. This deadline adjustment can change the allocation. Proportional sales may replenish cash even when existing cash covers the request.
- **Cost-aware** chooses the lowest incremental cost per net dollar for each trade increment. It also pre-sells T+1 assets to cover half the next forecast's residual after spare cash and already scheduled proceeds. This is a greedy heuristic. The forecast is an explicit input, and the policy only reads the current day's value.

Cash-first and cost-aware round sales up in increments of `lot`, allowing smaller fills at the capacity or inventory boundary. Pro-rata baskets can be fractional. The benchmark uses a $100,000 increment. Smaller increments improve granularity and increase runtime.

## Reading the output

- Peak overdue is the maximum unpaid balance after the day's payment. Missed days count days with a positive overdue balance. The Python summary also returns dollar-days, the sum of daily overdue balances.
- Cost includes spread and temporary impact, expressed in dollars and basis points of opening NAV.
- Final drift is half the sum of absolute differences between ending and initial securities weights. Cash and receivables are excluded. Drift is undefined if the securities portfolio is empty at either endpoint.
- In the trace, `due` includes overdue balances plus today's request. `next-day` is gross payment capacity by tomorrow, including settled cash, scheduled receipts and net proceeds from any remaining same-day T+1 capacity. It accounts for the extra impact of those hypothetical sales.

## Observed results

The fixed fixture books $10M, $25M and $8M on days 0–2. The cost-aware policy is given an accurate $25M forecast on day 0 and a zero forecast on day 1. This deliberately severe example tests an unexpected third withdrawal.

| Policy | Peak overdue | Missed day | Total cost | Final drift |
|---|---:|---|---:|---:|
| Cash-first | $5,040,000 | D2 | $79,505.00 | 29.82% |
| Pro-rata | $0 | None | $79,710.50 | 28.24% |
| Cost-aware | $3,046,951 | D3 | $61,056.00 | 33.33% |

On D1, cash-first sells its full $20M of daily government capacity. Only $19.96M arrives for the $25M payment on D2. Cost-aware avoids that shortfall by selling $12.6M on D0 and $12.5M on D1. By D2 it has only $4.9M in government bonds left, plus $59,149.50 in cash. Its next-day payment capacity is $4,953,049 against an $8M request. All policies clear their liabilities by D4.

### Seeded benchmark

The generator starts each seven-request path in a calm state. Each day, stress starts with probability 0.20 or persists with probability 0.65 if already stressed. Requests are uniform draws of 0–2.5% of initial NAV in calm conditions and 7–12% in stress. The cost-aware forecast repeats today's request for tomorrow, with zero on the final day. Each policy receives the same realized path.

Observed with Python 3.14.2, seed 29, 1,000 paths. Means include all paths, including those with zero shortfall.

| Policy | Paths with missed deadlines | Mean peak overdue | Mean cost (bp) | Mean final drift |
|---|---:|---:|---:|---:|
| Cash-first | 216 | $1,326,439.54 | 3.594 | 15.64% |
| Pro-rata | 31 | $146,667.06 | 8.530 | 2.94% |
| Cost-aware | 216 | $1,326,713.80 | 3.750 | 16.34% |

No obligations remained unpaid at the end of these runs. Against cash-first, cost-aware lowered peak overdue on 94 paths, raised it on 121 and tied on 785. It reduced cost while increasing peak overdue on two paths. The persistence forecast offered no aggregate improvement here. These frequencies describe this generator only.

## Limitations and next experiment

V1 assumes static prices, fixed capacities and lags, no subscriptions or financing, and aggregate dollar liabilities. It omits investor units, price feedback, holidays, counterparty failures and real calibration. Fees can exhaust remaining equity under extreme requests. The simulator exposes unresolved liabilities and rejects later requests above available NAV. The benchmark stops on an invalid path. Use small, finite scenarios and sensible trade increments.

For the next experiment, vary the T+1 capacity and cash buffer while holding opening NAV fixed. Compare the same seeded requests under zero, persistence and noisy forecasts. Measure paired shortfalls and costs before deciding whether to add a liquidity reserve penalty or a rolling-horizon optimizer.
