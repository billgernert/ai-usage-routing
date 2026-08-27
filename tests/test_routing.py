import threading
import unittest
from datetime import datetime, timedelta, timezone

from ai_usage_routing.routing import (
    AdmissionError, Policy, ReservationLedger, Usage, choose_provider, metrics, route_and_dispatch,
)


NOW = datetime(2026, 8, 27, 12, tzinfo=timezone.utc)


def policy(limit=2):
    return Policy({"a": 20, "b": 20}, timedelta(hours=2), ("a", "b"),
                  {"a": "b", "b": "a"}, {"a": limit, "b": limit})


def usage(provider, percent=10, age=timedelta(0), available=True):
    return Usage(provider, NOW - age, percent, available, NOW + timedelta(days=1))


class Dispatcher:
    def __init__(self, fails=False):
        self.fails = fails
        self.calls = []

    def dispatch(self, provider, task_id):
        self.calls.append((provider, task_id))
        if self.fails:
            raise RuntimeError("provider unavailable")


class RoutingTests(unittest.TestCase):
    def test_fresh_author_and_reviewer_capacity_is_reserved(self):
        ledger = ReservationLedger()
        self.assertEqual(choose_provider("task-one", {"a": usage("a"), "b": usage("b")},
                                         policy(), ledger, NOW), ("a", "b"))
        self.assertEqual(ledger.accounting(), {"a": 1, "b": 1})

    def test_missing_reviewer_observation_fails_closed(self):
        with self.assertRaises(AdmissionError):
            choose_provider("task-one", {"a": usage("a")}, policy(), ReservationLedger(), NOW)

    def test_stale_unavailable_and_reserve_observations_are_refused(self):
        cases = [usage("a", age=timedelta(hours=3)), usage("a", available=False), usage("a", percent=80)]
        for value in cases:
            with self.assertRaises(AdmissionError):
                choose_provider("task-one", {"a": value, "b": usage("b")},
                                policy(), ReservationLedger(), NOW)

    def test_missing_or_expired_reset_is_refused(self):
        for reset in (None, NOW - timedelta(minutes=1)):
            value = usage("a")
            value = Usage(value.provider, value.captured_at, value.percent_used, value.available, reset)
            with self.assertRaises(AdmissionError):
                choose_provider(
                    "task-one", {"a": value, "b": usage("b")},
                    policy(), ReservationLedger(), NOW,
                )

    def test_duplicate_task_cannot_spend_capacity_twice(self):
        ledger = ReservationLedger()
        observations = {"a": usage("a"), "b": usage("b")}
        choose_provider("task-one", observations, policy(), ledger, NOW)
        with self.assertRaises(AdmissionError):
            choose_provider("task-one", observations, policy(), ledger, NOW)

    def test_concurrent_reservations_are_atomic(self):
        ledger = ReservationLedger()
        accepted = []
        barrier = threading.Barrier(3)

        def reserve(name):
            barrier.wait()
            try:
                choose_provider(name, {"a": usage("a"), "b": usage("b")}, policy(1), ledger, NOW)
                accepted.append(name)
            except AdmissionError:
                pass

        threads = [threading.Thread(target=reserve, args=(name,)) for name in ("one", "two")]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join()
        self.assertEqual(len(accepted), 1)

    def test_release_updates_accounting_and_metrics(self):
        ledger = ReservationLedger()
        choose_provider("task-one", {"a": usage("a"), "b": usage("b")}, policy(), ledger, NOW)
        self.assertIn('provider="a"', metrics(ledger))
        ledger.release("task-one")
        self.assertEqual(ledger.accounting(), {"a": 0, "b": 0})

    def test_dispatch_failure_has_no_fallback_and_releases_reservation(self):
        ledger = ReservationLedger()
        dispatcher = Dispatcher(fails=True)
        with self.assertRaises(AdmissionError):
            route_and_dispatch(
                "task-one", {"a": usage("a"), "b": usage("b")},
                policy(), ledger, dispatcher, NOW,
            )
        self.assertEqual(dispatcher.calls, [("a", "task-one")])
        self.assertEqual(ledger.accounting(), {"a": 0, "b": 0})


if __name__ == "__main__":
    unittest.main()
