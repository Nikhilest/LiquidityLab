import unittest
from dataclasses import replace
from pathlib import Path

from liquiditylab import POLICIES, Asset, Scenario, generate, load, simulate, summarize


BASE = load(Path(__file__).with_name("stress.json"))


class FundTests(unittest.TestCase):
    def test_worked_example(self):
        expected = {
            "cash-first": (5_040_000, 0, 79_505, 2_000_000),
            "pro-rata": (0, 0, 79_710.50, 2_900_000),
            "cost-aware": (0, 3_046_951, 61_056, 0),
        }
        for policy, (day2, day3, cost, remaining) in expected.items():
            with self.subTest(policy=policy):
                rows = simulate(BASE, policy)
                self.assertAlmostEqual(rows[2]["overdue"], day2, places=2)
                self.assertAlmostEqual(rows[3]["overdue"], day3, places=2)
                self.assertAlmostEqual(sum(r["cost"] for r in rows), cost, places=2)
                self.assertEqual(rows[-1]["holdings"][0], remaining)
                self.assertEqual(rows[-1]["due"], 0)
                self.assertEqual(rows[-1]["pending"], 0)

    def test_spread_and_impact(self):
        asset = BASE.assets[0]
        self.assertEqual(asset.cost(20_000_000), 40_000)
        self.assertEqual(asset.cost(10_000_000), 15_000)
        self.assertEqual(replace(asset, impact=0).cost(20_000_000), 20_000)

    def test_next_day_liquidity_respects_used_capacity(self):
        rows = simulate(BASE, "cash-first")
        self.assertEqual(rows[1]["next_day"], 19_960_000)
        self.assertEqual(rows[1]["due"] - rows[1]["next_day"], rows[2]["overdue"])

    def test_no_withdrawals(self):
        scenario = replace(BASE, requests=(0, 0), forecasts=(0, 0))
        for policy in POLICIES:
            for row in simulate(scenario, policy):
                self.assertEqual(row["nav"], BASE.initial_nav)
                self.assertEqual(row["cost"], 0)
                self.assertEqual(row["drift"], 0)

    def test_settlement_cannot_be_spent_early(self):
        asset = Asset("slow", 100, 0, 100, 0, 100, 3)
        scenario = Scenario(0, 1, (asset,), (40,), (0,))
        for policy in POLICIES:
            rows = simulate(scenario, policy)
            self.assertEqual([r["paid"] for r in rows], [0, 0, 0, 40])
            self.assertEqual([r["overdue"] for r in rows], [0, 40, 40, 0])
            self.assertEqual(summarize(rows, 100)["dollar_days"], 80)

    def test_recovery_after_request_window(self):
        asset = Asset("limited", 100, 0, 100, 0, 10, 1)
        scenario = Scenario(0, 1, (asset,), (35,), (0,))
        for policy in POLICIES:
            rows = simulate(scenario, policy)
            self.assertEqual([r["overdue"] for r in rows], [0, 25, 15, 5, 0])
            self.assertEqual(sum(r["paid"] for r in rows), 35)

    def test_frozen_assets_leave_unpaid_balance(self):
        scenario = replace(BASE, cash=0, assets=tuple(replace(a, capacity=0) for a in BASE.assets))
        for policy in POLICIES:
            rows = simulate(scenario, policy)
            self.assertEqual(rows[-1]["overdue"], 43_000_000)
            self.assertEqual(rows[-1]["nav"], 47_000_000)
            self.assertEqual(rows[-1]["pending"], 0)

    def test_cash_only_and_empty_securities_weights(self):
        scenario = Scenario(40, 1, (replace(BASE.assets[0], holding=0),), (20,), (0,))
        for policy in POLICIES:
            rows = simulate(scenario, policy)
            self.assertEqual(rows[-1]["cash"], 20)
            self.assertIsNone(rows[-1]["drift"])

    def test_reject_invalid_inputs(self):
        bad = [replace(BASE, lot=0), replace(BASE, cash=-1), replace(BASE, requests=(1,)),
               replace(BASE, forecasts=(0, 0, 1)), replace(BASE, requests=(1, -1, 0)),
               replace(BASE, assets=(replace(BASE.assets[0], lag=0),)),
               replace(BASE, assets=(replace(BASE.assets[0], volume=0),)),
               replace(BASE, assets=(replace(BASE.assets[0], impact=10),)),
               replace(BASE, requests=(101_000_000, 0, 0))]
        for scenario in bad:
            with self.assertRaises(ValueError):
                simulate(scenario, "cash-first")

    def test_no_future_request_leakage(self):
        changed = replace(BASE, requests=(10_000_000, 1_000_000, 0))
        for policy in POLICIES:
            self.assertEqual(simulate(BASE, policy)[0], simulate(changed, policy)[0])
        no_forecast = replace(BASE, forecasts=(0, 0, 0))
        self.assertEqual(simulate(no_forecast, "cost-aware")[2]["overdue"], 5_040_000)

    def test_seeded_paths_and_daily_reconciliation(self):
        paths = list(generate(BASE, 29, 30))
        self.assertEqual(paths, list(generate(BASE, 29, 30)))
        self.assertNotEqual(paths, list(generate(BASE, 30, 30)))
        for scenario in paths:
            for policy in POLICIES:
                rows = simulate(scenario, policy)
                cash, pending, due = scenario.cash, 0, 0
                holdings = [a.holding for a in scenario.assets]
                for row in rows:
                    self.assertGreaterEqual(row["cash"], 0)
                    self.assertAlmostEqual(row["cash"], cash + row["settled"] - row["paid"], places=5)
                    self.assertAlmostEqual(row["overdue"], due - row["paid"], places=5)
                    self.assertAlmostEqual(row["due"], row["overdue"] + row["request"], places=5)
                    net = 0
                    for i, (asset, sold) in enumerate(zip(scenario.assets, row["sales"])):
                        self.assertLessEqual(sold, min(holdings[i], asset.capacity))
                        self.assertGreaterEqual(sold, 0)
                        holdings[i] -= sold
                        net += asset.net(sold)
                    self.assertEqual(row["holdings"], tuple(holdings))
                    self.assertAlmostEqual(row["pending"], pending + net - row["settled"], places=5)
                    cash, pending, due = row["cash"], row["pending"], row["due"]
                self.assertEqual(pending, 0)
                self.assertAlmostEqual(sum(r["paid"] for r in rows) + due, sum(scenario.requests), places=5)


if __name__ == "__main__":
    unittest.main()
