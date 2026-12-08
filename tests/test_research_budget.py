import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from pmaf.research_budget import ResearchBudget, budget_lock
from pmaf.scheduler import RunnerLock


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.budget = ResearchBudget(self.root, 100)

    def test_unknown_call_survives_restart_and_blocks_overspend(self):
        self.budget.reserve('a', 70, 'a'*64)
        reopened = ResearchBudget(self.root, 100)
        self.assertEqual(reopened.committed(), 70)
        with self.assertRaises(ValueError):
            reopened.reserve('b', 31, 'b'*64)
        with self.assertRaises(ValueError):
            reopened.reserve('a', 70, 'a'*64)

    def test_actual_cost_releases_only_unused_reservation(self):
        self.budget.reserve('a', 70, 'a'*64)
        self.budget.settle('a', 20, {'tokens':10})
        self.budget.reserve('b', 80, 'b'*64)
        self.assertEqual(self.budget.committed(), 100)
        with self.assertRaises(ValueError):
            self.budget.settle('a', 0, {})

    def test_missing_cost_retains_bound(self):
        self.budget.reserve('a', 70, 'a'*64)
        self.budget.settle('a', None, {})
        self.assertEqual(self.budget.committed(), 70)

    def test_overrun_records_cost_and_prevents_further_dispatch(self):
        self.budget.reserve('a', 10, 'a'*64)
        with self.assertRaises(ValueError):
            self.budget.settle('a', 20, {})
        self.assertEqual(self.budget.committed(), 20)
        with self.assertRaises(ValueError):
            self.budget.reserve('b', 1, 'b'*64)

    def test_policy_and_invalid_values_rejected(self):
        with self.assertRaises(ValueError):
            ResearchBudget(self.root, 101)
        for value in (-1, 0.1, True):
            with self.assertRaises(ValueError):
                self.budget.reserve('a', value, 'a'*64)

    def test_concurrent_reservations_obey_shared_limit(self):
        def reserve(index):
            try:
                self.budget.reserve(str(index),20,'a'*64)
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            accepted=list(pool.map(reserve,range(12)))
        self.assertEqual(sum(accepted),5)
        self.assertEqual(self.budget.committed(),100)

    def test_budget_lock_waits_for_transaction_longer_than_fifteen_seconds(self):
        acquired = threading.Event()

        def hold_transaction():
            with RunnerLock(self.root):
                acquired.set()
                time.sleep(16)

        holder = threading.Thread(target=hold_transaction)
        holder.start()
        self.addCleanup(holder.join)
        self.assertTrue(acquired.wait(5))
        started = time.monotonic()
        with budget_lock(self.root):
            self.assertGreaterEqual(time.monotonic() - started, 15)


if __name__ == '__main__':
    unittest.main()
