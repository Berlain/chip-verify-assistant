"""M4 concurrency tokens: KV-weighted admission, priority, leases.

Scripted, zero model cost: proves admission/queue/lease discipline
only, not dual-card wall-clock degradation (site measurement).
"""
import unittest

from gen.concurrency import (CAPACITY_PRESETS, ConcurrencyError,
                             TokenScheduler, capacity_errors,
                             task_weight)
from gen.envelope import BUDGET_TIERS

DEBUG = BUDGET_TIERS["debug"]      # 128K
LOCATE = BUDGET_TIERS["locate"]    # 64K


def enforce(capacity, **kw):
    return TokenScheduler(capacity, mode="enforce", **kw)


class CapacityTest(unittest.TestCase):
    def test_reserves_subtracted(self):
        s = TokenScheduler(512 * 1024, reserves={
            "main_session": 32 * 1024, "gate": 64 * 1024,
            "external_team": 128 * 1024})
        self.assertEqual(s.effective_capacity(), 288 * 1024)

    def test_capacity_validation(self):
        self.assertTrue(capacity_errors(0, {}))
        self.assertTrue(capacity_errors(100, {"bogus": 1}))
        self.assertTrue(capacity_errors(100, {"gate": 100}))
        self.assertEqual(capacity_errors(100, {"gate": 40}), [])

    def test_presets_are_debug_units(self):
        self.assertEqual(CAPACITY_PRESETS, {1: DEBUG, 2: 2 * DEBUG,
                                            3: 3 * DEBUG})

    def test_weight_defaults_to_tier_cap(self):
        self.assertEqual(task_weight("debug"), DEBUG)
        self.assertEqual(task_weight("locate"), LOCATE)
        self.assertEqual(task_weight("debug", 90_000), 90_000)
        with self.assertRaises(ConcurrencyError):
            task_weight("debug", 512 * 1024 + 1)


class AdmissionTest(unittest.TestCase):
    def test_kv_weighted_not_agent_count(self):
        # Capacity for exactly 2 debug tasks: a third queues even
        # though it is "only" one more agent; a locate task then
        # still cannot fit (no headroom), proving weight accounting.
        s = enforce(2 * DEBUG)
        self.assertEqual(s.enqueue("a", "generate", 0)["status"],
                         "running")
        self.assertEqual(s.enqueue("b", "repair", 0)["status"],
                         "running")
        self.assertEqual(s.enqueue("c", "repair", 0)["status"],
                         "queued")
        self.assertEqual(s.enqueue("d", "review", 0,
                                   tier="locate")["status"], "queued")
        self.assertEqual(s.admitted_weight(), 2 * DEBUG)

    def test_priority_repair_generate_debug_review(self):
        s = enforce(DEBUG)
        s.enqueue("run", "generate", 0)
        for task, role in [("rev", "review"), ("dbg", "debug"),
                           ("gen", "generate"), ("rep", "repair")]:
            tier = "locate" if role == "review" else "debug"
            s.enqueue(task, role, 1, tier=tier)
        self.assertEqual(s.metrics()["queued_task_ids"],
                         ["rep", "gen", "dbg", "rev"])
        lease = s.metrics()  # release the runner, repair goes first
        s.release("lease-1", 10)
        self.assertEqual(s.metrics()["queued_task_ids"],
                         ["gen", "dbg", "rev"])

    def test_queue_wait_metered(self):
        s = enforce(DEBUG)
        s.enqueue("a", "generate", 0)
        s.enqueue("b", "repair", 5)
        s.release("lease-1", 65)
        m = s.metrics()
        self.assertEqual(m["by_role"]["repair"]["p95_queue_wait_s"], 60)

    def test_same_case_serial_other_case_not_blocked(self):
        s = enforce(3 * DEBUG)
        s.enqueue("a", "repair", 0, case_id="case-1")
        blocked = s.enqueue("b", "repair", 0, case_id="case-1")
        other = s.enqueue("c", "generate", 0, case_id="case-2")
        self.assertEqual(blocked["status"], "queued")
        self.assertEqual(other["status"], "running")
        s.release("lease-1", 10)
        self.assertEqual(s.metrics()["queued"], 0)

    def test_oversize_weight_rejected_not_deadlocked(self):
        s = enforce(DEBUG)
        with self.assertRaises(ConcurrencyError):
            s.enqueue("big", "generate", 0,
                      est_peak_context=DEBUG + LOCATE)

    def test_duplicate_task_attempt_rejected(self):
        s = enforce(2 * DEBUG)
        s.enqueue("a", "repair", 0)
        with self.assertRaises(ConcurrencyError):
            s.enqueue("a", "repair", 1)
        # A new attempt after release is fine (retry口径).
        s.release("lease-1", 2)
        self.assertEqual(
            s.enqueue("a", "repair", 3, attempt=2)["status"],
            "running")


class ReviewPreemptionTest(unittest.TestCase):
    def test_review_preempted_by_repair(self):
        s = enforce(2 * DEBUG)
        s.enqueue("gen", "generate", 0)                    # 128K
        rev = s.enqueue("rev", "review", 0, tier="locate")  # 64K
        self.assertEqual(rev["status"], "running")
        rep = s.enqueue("rep", "repair", 5)               # needs 128K
        self.assertEqual(rep["status"], "running")
        m = s.metrics()
        self.assertEqual(m["queued_task_ids"], ["rev"])
        self.assertEqual(m["preemptions"], 1)

    def test_no_partial_preemption(self):
        # Repair cannot fit even revoking the review: review keeps
        # running, repair queues (no pointless preemption).
        s = enforce(DEBUG + LOCATE)
        s.enqueue("gen", "generate", 0)
        s.enqueue("rev", "review", 0, tier="locate")
        big = s.enqueue("rep", "repair", 5,
                        est_peak_context=DEBUG + LOCATE)
        self.assertEqual(big["status"], "queued")
        self.assertEqual(s.metrics()["preemptions"], 0)


class LeaseTest(unittest.TestCase):
    def test_expire_reclaims_and_admits(self):
        s = enforce(DEBUG, lease_ttl_s=100)
        s.enqueue("a", "generate", 0)
        s.enqueue("b", "repair", 0)
        self.assertEqual(s.expire(50), [])
        expired = s.expire(101)
        self.assertEqual([r["task_id"] for r in expired], ["a"])
        self.assertEqual(s.metrics()["running"], 1)  # b admitted
        self.assertEqual(s.metrics()["expiries"], 1)

    def test_renew_extends(self):
        s = enforce(DEBUG, lease_ttl_s=100)
        s.enqueue("a", "generate", 0)
        s.renew("lease-1", 90)
        self.assertEqual(s.expire(150), [])
        self.assertEqual(len(s.expire(191)), 1)

    def test_release_unknown_lease_rejected(self):
        s = enforce(DEBUG)
        with self.assertRaises(ConcurrencyError):
            s.release("lease-99", 0)

    def test_weight_overrun_flagged(self):
        s = enforce(DEBUG)
        s.enqueue("a", "generate", 0, est_peak_context=90_000)
        done = s.release("lease-1", 10, actual_peak_context=150_000)
        self.assertTrue(done["weight_overrun"])
        self.assertEqual(s.metrics()["weight_overruns"], 1)


class ObserveOnlyTest(unittest.TestCase):
    def test_default_admits_all_and_records(self):
        s = TokenScheduler(DEBUG)  # observe_only default
        for i in range(4):
            rec = s.enqueue(f"t{i}", "generate", 0,
                            case_id="same-case")
            self.assertEqual(rec["status"], "running")
        m = s.metrics()
        self.assertEqual(m["mode"], "observe_only")
        self.assertGreater(m["would_have_queued"], 0)
        self.assertEqual(m["peak_admitted_weight"], 4 * DEBUG)


class RollbackTest(unittest.TestCase):
    def test_thresholds_and_no_fabricated_ratio(self):
        s = enforce(DEBUG, thresholds={"p95_queue_wait_s": 30})
        s.enqueue("a", "generate", 0)
        s.enqueue("b", "repair", 0)
        s.release("lease-1", 100, wall_clock_s=200)
        s.release("lease-2", 200, wall_clock_s=200)
        plain = s.rollback_assessment()
        self.assertTrue(plain["rollback_recommended"])
        self.assertIn("p95_queue_wait_s", plain["breaches"])
        self.assertIsNone(plain["wall_clock_degradation_ratio"])
        with_base = s.rollback_assessment(baseline_wall_clock_s=100)
        self.assertEqual(with_base["wall_clock_degradation_ratio"], 2.0)
        self.assertIn("wall_clock_degradation_ratio",
                      with_base["breaches"])

    def test_kv_event_breach(self):
        s = enforce(DEBUG)
        self.assertFalse(s.rollback_assessment()
                         ["rollback_recommended"])
        s.record_event("oom", 0)
        self.assertIn("kv_events",
                      s.rollback_assessment()["breaches"])


class SnapshotTest(unittest.TestCase):
    def test_restore_requeues_in_flight(self):
        s = enforce(DEBUG)
        s.enqueue("a", "generate", 0)
        s.enqueue("b", "repair", 0)
        restored = TokenScheduler.restore(s.snapshot(), now=500)
        m = restored.metrics()
        # In-flight a requeued; priority admits repair b first.
        self.assertEqual(m["running"], 1)
        self.assertEqual(m["queued_task_ids"], ["a"])


if __name__ == "__main__":
    unittest.main()
