"""Offline, fixed-price fund stress simulation. All monetary inputs are dollars."""
import argparse
import json
import math
import random
import statistics
from dataclasses import dataclass, replace
from pathlib import Path

POLICIES = ("cash-first", "pro-rata", "cost-aware")
EPS = 0.00001


@dataclass(frozen=True)
class Asset:
    name: str
    holding: float
    spread_bps: float
    volume: float
    impact: float
    capacity: float
    lag: int

    def cost(self, amount):
        return amount * (self.spread_bps / 20000 + self.impact * amount / self.volume)

    def net(self, amount):
        return amount - self.cost(amount)

    def marginal_cost(self, amount):
        return self.spread_bps / 20000 + 2 * self.impact * amount / self.volume


@dataclass(frozen=True)
class Scenario:
    cash: float
    lot: float
    assets: tuple[Asset, ...]
    requests: tuple[float, ...]
    forecasts: tuple[float, ...]

    @property
    def initial_nav(self):
        return self.cash + sum(a.holding for a in self.assets)

    def validate(self):
        if not self.assets or not self.requests or len(self.forecasts) != len(self.requests):
            raise ValueError("need assets and one forecast per request day")
        if len({a.name for a in self.assets}) != len(self.assets):
            raise ValueError("asset names must be unique")
        values = [self.cash, self.lot, *self.requests, *self.forecasts]
        for a in self.assets:
            values.extend([a.holding, a.volume, a.impact, a.spread_bps, a.capacity])
        if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in values):
            raise ValueError("amounts and rates must be finite, nonnegative numbers")
        if self.lot <= 0 or self.initial_nav <= 0:
            raise ValueError("lot and initial NAV must be positive")
        for a in self.assets:
            if not isinstance(a.name, str) or not a.name or type(a.lag) is not int or a.lag < 1:
                raise ValueError("each asset needs a name and a positive integer lag")
            if a.volume <= 0 or a.marginal_cost(min(a.capacity, a.holding)) >= 1:
                raise ValueError("require positive volume and increasing net proceeds")
        if self.forecasts[-1] != 0:
            raise ValueError("last forecast must be zero at the end of the request window")


def load(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return Scenario(data["cash"], data["lot"], tuple(Asset(**a) for a in data["assets"]),
                    tuple(data["requests"]), tuple(data["forecasts"]))


def plan(scenario, policy, holdings, cash, pending, day, due, request, forecast, nav):
    """Use current obligations and dated proceeds, never future realized requests."""
    assets = scenario.assets
    limits = [min(a.capacity, h) for a, h in zip(assets, holdings)]
    sales = [0.0] * len(assets)
    available = cash + pending.get(day + 1, 0)
    gap = max(0, due - available)

    if policy == "pro-rata" and request and nav > 0:
        fraction = request / nav
        basket = [min(limit, h * fraction) for limit, h in zip(limits, holdings)]
        timely = sum(a.net(x) for a, x in zip(assets, basket) if a.lag == 1)
        if timely + EPS >= gap:
            return basket
        # A proportional basket misses the deadline. Reallocate to timely assets.
    if policy == "cost-aware":
        # Spread the forecast residual over today and tomorrow. Only pre-sell T+1.
        spare = max(0, available - due)
        gap += max(0, forecast - spare - pending.get(day + 2, 0)) / 2

    def raise_cash(target, eligible):
        while target > EPS:
            options = []
            for i in eligible:
                remaining = limits[i] - sales[i]
                if remaining <= EPS:
                    continue
                a = assets[i]
                step = min(scenario.lot, remaining)
                extra = a.net(sales[i] + step) - a.net(sales[i])
                if policy == "cost-aware":
                    rank = step / extra
                else:
                    rank = (a.lag, a.marginal_cost(0))
                options.append((rank, i, step, extra))
            if not options:
                break
            _, i, step, extra = min(options)
            sales[i] += step
            target -= extra

    raise_cash(gap, [i for i, a in enumerate(assets) if a.lag == 1])
    # Slow proceeds cannot cure a missed deadline. Only sell for an actual liability.
    eventual = cash + sum(pending.values()) + sum(a.net(x) for a, x in zip(assets, sales))
    raise_cash(due - eventual, [i for i, a in enumerate(assets) if a.lag > 1])
    return sales


def simulate(scenario, policy):
    scenario.validate()
    if policy not in POLICIES:
        raise ValueError("unknown policy")
    assets = scenario.assets
    holdings = [a.holding for a in assets]
    initial_securities = sum(holdings)
    cash = scenario.cash
    pending = {}
    due = overdue = total_cost = booked = 0.0
    rows = []
    # Continue recovery after the last request until paid or no further progress is possible.
    day = 0
    while True:
        settled = pending.pop(day, 0.0)
        cash += settled
        payment = min(cash, due)
        cash -= payment
        overdue = due - payment
        if overdue < EPS:
            overdue = 0.0
        nav = cash + sum(holdings) + sum(pending.values()) - overdue
        request = forecast = 0.0
        sales = [0.0] * len(assets)
        if day < len(scenario.requests):
            request = scenario.requests[day]
            forecast = scenario.forecasts[day]
            if request > nav + EPS:
                raise ValueError(f"day {day}: request exceeds remaining NAV for {policy}")
        if request or overdue or forecast:
            sales = plan(scenario, policy, holdings, cash, pending, day,
                         overdue + request, request, forecast, nav)
        due = overdue + request
        booked += request
        cost = 0.0
        for i, (a, amount) in enumerate(zip(assets, sales)):
            if not 0 <= amount <= min(a.capacity, holdings[i]):
                raise ArithmeticError("invalid sale")
            holdings[i] -= amount
            if amount:
                date = day + a.lag
                pending[date] = pending.get(date, 0.0) + a.net(amount)
                cost += a.cost(amount)
        total_cost += cost
        nav = cash + sum(holdings) + sum(pending.values()) - due
        if not math.isclose(nav, scenario.initial_nav - booked - total_cost,
                            rel_tol=1e-12, abs_tol=0.0001):
            raise ArithmeticError(f"NAV reconciliation failed on day {day}")
        securities = sum(holdings)
        drift = None
        if securities > EPS and initial_securities > EPS:
            drift = sum(abs(h / securities - a.holding / initial_securities)
                        for h, a in zip(holdings, assets)) / 2
        # Additional same-day sales share the existing trade's impact and capacity.
        next_day = cash + pending.get(day + 1, 0) + sum(
            a.net(x + min(h, a.capacity - x)) - a.net(x)
            for a, h, x in zip(assets, holdings, sales) if a.lag == 1)
        rows.append(dict(day=day, settled=settled, paid=payment, overdue=overdue,
                         request=request, forecast=forecast, sales=tuple(sales), cost=cost,
                         cash=cash, pending=sum(pending.values()), due=due, nav=nav,
                         holdings=tuple(holdings), drift=drift, next_day=next_day))
        if day >= len(scenario.requests) and not pending:
            break
        day += 1
    return rows


def summarize(rows, initial_nav):
    peak = max(r["overdue"] for r in rows)
    cost = sum(r["cost"] for r in rows)
    return dict(peak=peak, missed_days=sum(r["overdue"] > EPS for r in rows),
                dollar_days=sum(r["overdue"] for r in rows), cost=cost,
                bps=10000 * cost / initial_nav, drift=rows[-1]["drift"],
                unpaid=rows[-1]["overdue"])


def generate(base, seed, runs):
    """Paired synthetic paths with persistent stress and a simple persistence forecast."""
    rng = random.Random(seed)
    for _ in range(runs):
        stressed = False
        requests = []
        for _ in range(7):
            stressed = rng.random() < (0.65 if stressed else 0.2)
            fraction = rng.uniform(0.07, 0.12) if stressed else rng.uniform(0, 0.025)
            requests.append(round(base.initial_nav * fraction, 2))
        forecasts = requests[:-1] + [0]
        yield replace(base, requests=tuple(requests), forecasts=tuple(forecasts))


def benchmark(base, seed, runs):
    results = {p: [] for p in POLICIES}
    for scenario in generate(base, seed, runs):
        for p in POLICIES:
            results[p].append(summarize(simulate(scenario, p), scenario.initial_nav))
    print(f"Paired synthetic paths: {runs} | seed: {seed} | 7 request days")
    print("policy          missed     mean peak $    mean cost bp   mean drift %   unresolved")
    for p, samples in results.items():
        missed = sum(s["missed_days"] > 0 for s in samples)
        unresolved = sum(s["unpaid"] > EPS for s in samples)
        drift = [s["drift"] for s in samples if s["drift"] is not None]
        drift_text = f"{statistics.mean(drift)*100:.2f}" if drift else "n/a"
        peak = statistics.mean(s["peak"] for s in samples)
        bps = statistics.mean(s["bps"] for s in samples)
        print(f"{p:14} {missed:5}/{runs:<5} {peak:14,.2f} {bps:14.3f} {drift_text:>14} {unresolved:12}")
    baseline = results["cash-first"]
    print("Vs cash-first    lower peak    higher peak    cheaper but higher peak")
    for p in ("pro-rata", "cost-aware"):
        pairs = list(zip(results[p], baseline))
        lower = sum(s["peak"] < b["peak"] - EPS for s, b in pairs)
        higher = sum(s["peak"] > b["peak"] + EPS for s, b in pairs)
        reversal = sum(s["cost"] < b["cost"] - EPS and s["peak"] > b["peak"] + EPS
                       for s, b in pairs)
        print(f"{p:14} {lower:12} {higher:14} {reversal:26}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=Path(__file__).with_name("stress.json"))
    parser.add_argument("--trace", action="store_true", help="show daily accounting and sales")
    parser.add_argument("--runs", type=int, help="compare policies on this many synthetic paths")
    parser.add_argument("--seed", type=int, default=29)
    args = parser.parse_args()
    try:
        scenario = load(args.fixture)
        scenario.validate()
        if args.runs is not None:
            if args.runs <= 0 or args.trace:
                parser.error("--runs must be positive and cannot be combined with --trace")
            benchmark(scenario, args.seed, args.runs)
            return
        for policy in POLICIES:
            rows = simulate(scenario, policy)
            s = summarize(rows, scenario.initial_nav)
            drift = "n/a" if s["drift"] is None else f"{100*s['drift']:.2f}%"
            print(f"{policy} | peak overdue ${s['peak']:,.2f} | missed days {s['missed_days']} "
                  f"| cost ${s['cost']:,.2f} ({s['bps']:.3f} bp) | final drift {drift} "
                  f"| unpaid ${s['unpaid']:,.2f}")
            if args.trace:
                for r in rows:
                    trades = ", ".join(f"{a.name}={x:,.2f}" for a, x in zip(scenario.assets, r["sales"]))
                    print(f"  D{r['day']} request={r['request']:,.2f} settled={r['settled']:,.2f} "
                          f"paid={r['paid']:,.2f} overdue={r['overdue']:,.2f} sales=[{trades}] "
                          f"cost={r['cost']:,.2f} cash={r['cash']:,.2f} pending={r['pending']:,.2f} "
                          f"due={r['due']:,.2f} NAV={r['nav']:,.2f} next-day={r['next_day']:,.2f}")
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
