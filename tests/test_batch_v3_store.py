"""Real PostgreSQL protocol tests; never substitutes SQLite or a mock DB.

Set TEST_BATCH_V3_DSN to an isolated PostgreSQL database. These tests create
unique trial namespaces and preserve the audit rows; they never DROP a schema.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hashlib
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from batch_v3.store import IntentConflict, StaleLease, Store, TrialNotReady


DSN = os.environ.get("TEST_BATCH_V3_DSN")
SHA = hashlib.sha256(b"immutable verified source bytes").hexdigest()


@unittest.skipUnless(DSN, "real PostgreSQL integration requires TEST_BATCH_V3_DSN; not a passing runtime test")
class DurableStoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = Store(DSN)
        cls.store.migrate()

    def make_trial(self, *, count=1, paused_indices=(), start_delay=0.35, duration=3600):
        namespace = "trial-test-" + uuid.uuid4().hex
        start = self.store.db_now() + timedelta(seconds=start_delay)
        end = start + timedelta(seconds=duration)
        config = {"test": self.id(), "schedule": "fixed_expected_slots"}
        self.store.register_trial(namespace, start, end, config, "code-revision-1")
        jobs = []
        for i in range(count):
            jobs.append(self.store.enqueue(namespace, "capture", "chart-" + str(i), start, end,
                                           {"source": str(i)}, policy_paused=i in paused_indices))
        self.store.seal_plan(namespace, [j["job_id"] for j in jobs])
        return namespace, start, end, config, jobs

    def wait_start(self, start):
        deadline = time.monotonic() + 4
        while self.store.db_now() < start:
            if time.monotonic() > deadline:
                self.fail("test clock did not reach predeclared T0")
            time.sleep(0.015)

    def claim(self, namespace, start, owner="worker-a"):
        self.wait_start(start)
        lease = self.store.claim(namespace, owner, code_revision="code-revision-1")
        self.assertIsNotNone(lease)
        return lease

    def prepare_publication(self, lease):
        self.store.checkpoint(lease, "captured", {"sha256": SHA, "archive_key": "test/source"})
        self.store.checkpoint(lease, "validated", {"sha256": SHA, "verified": True})
        command = "publication-" + lease.job_id
        self.store.checkpoint(lease, "publishing", {"command_id": command, "sha256": SHA,
                                                    "source_at": lease.job["due_at"].isoformat()})
        return command

    def receipt(self, command):
        now = self.store.db_now().isoformat()
        return {"command_id": command, "sha256": SHA, "readback_sha256": SHA,
                "verified": True, "published_at": now, "readback_at": now}

    def test_lost_registration_and_enqueue_ack_keep_one_immutable_intent(self):
        namespace, start, end, config, jobs = self.make_trial()
        # Caller did not receive either acknowledgement and repeats both.
        self.store.register_trial(namespace, start, end, config, "code-revision-1")
        replay = self.store.enqueue(namespace, "capture", "chart-0", start, end, {"source": "0"})
        self.assertEqual(replay["job_id"], jobs[0]["job_id"])
        self.assertEqual(len(self.store.jobs(namespace)), 1)
        self.assertEqual(sum(e["kind"] == "requested" for e in self.store.events(namespace)), 1)
        with self.assertRaises(IntentConflict):
            self.store.enqueue(namespace, "capture", "chart-0", start, end, {"source": "changed"})
        with self.assertRaises(IntentConflict):
            self.store.register_trial(namespace, start, end + timedelta(hours=72), config, "code-revision-1")
        self.wait_start(start)
        self.store.register_trial(namespace, start, end, config, "code-revision-1")

    def test_unstarted_slots_and_policy_pause_are_in_fixed_denominator(self):
        namespace, start, end, _, jobs = self.make_trial(count=3, paused_indices=(2,), start_delay=0.5)
        summary = self.store.summary(namespace)
        self.assertEqual(summary["expected_count"], 3)
        self.assertEqual(summary["registered_count"], 3)
        self.assertEqual(summary["counts"], {"queued": 2, "paused_by_policy": 1})
        self.assertEqual(summary["verified_count"], 0)
        self.assertFalse(summary["evaluation_started"])
        self.assertEqual(summary["missing_expected_ids"], [])
        with self.assertRaises(IntentConflict):
            self.store.enqueue(namespace, "capture", "extra", start, end, {})
        with self.assertRaises(IntentConflict):
            self.store.seal_plan(namespace, [jobs[0]["job_id"]])

    def test_clock_cannot_start_at_first_success_or_after_activation(self):
        now = self.store.db_now()
        with self.assertRaises(TrialNotReady):
            self.store.register_trial("trial-test-" + uuid.uuid4().hex, now - timedelta(minutes=1),
                                      now + timedelta(hours=72), {}, "revision")

    def test_claim_requires_exact_plan_window_control_and_code(self):
        namespace, start, _, _, _ = self.make_trial(start_delay=0.5)
        self.assertIsNone(self.store.claim(namespace, "worker"))
        self.wait_start(start)
        with self.assertRaises(IntentConflict):
            self.store.claim(namespace, "worker", code_revision="different-code")
        self.store.set_control(namespace, paused=True, reason="operator pause")
        self.assertIsNone(self.store.claim(namespace, "worker"))
        self.store.set_control(namespace, paused=False, stop_requested=True, reason="stop is final")
        self.assertIsNone(self.store.claim(namespace, "worker"))
        with self.assertRaises(IntentConflict):
            self.store.set_control(namespace, paused=False, stop_requested=False)
        self.assertEqual(self.store.jobs(namespace)[0]["state"], "stopped")

    def test_concurrent_claims_produce_only_one_authoritative_owner(self):
        namespace, start, _, _, _ = self.make_trial()
        self.wait_start(start)
        with ThreadPoolExecutor(max_workers=2) as pool:
            leases = list(pool.map(lambda owner: Store(DSN).claim(namespace, owner), ["a", "b"]))
        self.assertEqual(sum(x is not None for x in leases), 1)
        self.assertEqual(len(self.store.attempts(namespace)), 1)

    def test_expired_owner_cannot_complete_or_publish_after_reclaim(self):
        namespace, start, _, _, _ = self.make_trial()
        old = self.claim(namespace, start)
        with self.store._tx() as conn:
            conn.execute("UPDATE batch_v3.jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE job_id=%s", (old.job_id,))
        self.assertEqual(self.store.reconcile(namespace)["retry_wait"], 1)
        with self.assertRaises(StaleLease):
            self.store.heartbeat(old)
        with self.store._tx() as conn:
            conn.execute("UPDATE batch_v3.jobs SET not_before=clock_timestamp()-interval '1 second' WHERE job_id=%s", (old.job_id,))
        new = self.store.claim(namespace, "worker-b")
        self.assertIsNotNone(new)
        self.assertGreater(new.generation, old.generation)
        self.assertGreater(new.fence_token, old.fence_token)
        with self.assertRaises(StaleLease):
            self.store.checkpoint(old, "captured", {"sha256": SHA})
        with self.assertRaises(StaleLease):
            with self.store.publication_guard(old):
                self.fail("stale owner entered activation boundary")
        attempts = self.store.attempts(namespace)
        self.assertEqual(attempts[0]["outcome"], "retry_wait")
        self.assertIsNotNone(attempts[0]["finished_at"])

    def test_different_jobs_receive_globally_increasing_publication_fences(self):
        namespace, start, _, _, _ = self.make_trial(count=2)
        first = self.claim(namespace, start)
        second = self.store.claim(namespace, "other-worker")
        self.assertIsNotNone(second)
        self.assertEqual(first.generation, second.generation)
        self.assertGreater(second.fence_token, first.fence_token)

    def test_job_and_event_are_rolled_back_together_on_event_store_failure(self):
        namespace = "trial-test-" + uuid.uuid4().hex
        start = self.store.db_now() + timedelta(seconds=30)
        end = start + timedelta(hours=1)
        self.store.register_trial(namespace, start, end, {}, "revision")
        with patch.object(self.store, "_event", side_effect=RuntimeError("injected journal write failure")):
            with self.assertRaises(RuntimeError):
                self.store.enqueue(namespace, "capture", "chart", start, end, {})
        self.assertEqual(self.store.jobs(namespace), [])
        self.assertEqual([x["kind"] for x in self.store.events(namespace)], ["trial_registered"])

    def test_checkpoint_replay_and_verified_completion_require_exact_bytes(self):
        namespace, start, _, _, _ = self.make_trial()
        lease = self.claim(namespace, start)
        evidence = {"sha256": SHA}
        self.store.checkpoint(lease, "captured", evidence)
        self.store.checkpoint(lease, "captured", evidence)
        with self.assertRaises(IntentConflict):
            self.store.checkpoint(lease, "captured", {"sha256": "f" * 64})
        with self.assertRaises(IntentConflict):
            self.store.complete(lease, "collected_verified", {"sha256": SHA, "verified": True})
        self.store.checkpoint(lease, "validated", {"sha256": SHA, "verified": True})
        done = self.store.complete(lease, "collected_verified", {"sha256": SHA, "verified": True})
        self.assertEqual(done["state"], "collected_verified")
        self.assertTrue(done["deadline_met"])
        self.store.complete(lease, "collected_verified", {"sha256": SHA, "verified": True})
        with self.assertRaises(IntentConflict):
            self.store.complete(lease, "collected_verified", {"sha256": "e" * 64, "verified": True})
        events = self.store.events(namespace)
        self.assertEqual(sum(e["kind"] == "captured" for e in events), 1)
        self.assertEqual(sum(e["kind"] == "collected_verified" for e in events), 1)
        self.assertEqual(self.store.summary(namespace)["on_time_verified_count"], 1)

    def test_publication_ack_loss_holds_and_reconciles_exact_command(self):
        namespace, start, _, _, _ = self.make_trial()
        lease = self.claim(namespace, start)
        command = self.prepare_publication(lease)
        with self.store.publication_guard(lease):
            pass  # Destination adapter's real atomic switch is tested separately.
        receipt = self.receipt(command)
        self.store.fail(lease, "publication_response_lost", retryable=True)
        self.assertEqual(self.store.jobs(namespace)[0]["state"], "publication_unknown")
        self.assertIsNone(self.store.claim(namespace, "retrying-worker"))
        with self.assertRaises(IntentConflict):
            self.store.resolve_publication_unknown(lease.job_id, "other-command", receipt)
        bad = dict(receipt, readback_sha256="a" * 64)
        with self.assertRaises(IntentConflict):
            self.store.resolve_publication_unknown(lease.job_id, command, bad)
        done = self.store.resolve_publication_unknown(lease.job_id, command, receipt)
        self.assertEqual(done["state"], "published_verified")
        self.store.resolve_publication_unknown(lease.job_id, command, receipt)
        self.assertEqual(self.store.attempts(namespace)[0]["outcome"], "publication_unknown")
        self.assertIn("publication_unknown", [e["kind"] for e in self.store.events(namespace)])
        self.assertIn("publication_reconciled", [e["kind"] for e in self.store.events(namespace)])

    def test_worker_loss_during_publish_never_returns_job_to_queue(self):
        namespace, start, _, _, _ = self.make_trial()
        lease = self.claim(namespace, start)
        self.prepare_publication(lease)
        with self.store._tx() as conn:
            conn.execute("UPDATE batch_v3.jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE job_id=%s", (lease.job_id,))
        self.assertEqual(self.store.reconcile(namespace)["publication_unknown"], 1)
        self.assertIsNone(self.store.claim(namespace, "worker-b"))
        self.assertEqual(self.store.jobs(namespace)[0]["state"], "publication_unknown")

    def test_pause_after_collection_blocks_final_publication_authority(self):
        namespace, start, _, _, _ = self.make_trial()
        lease = self.claim(namespace, start)
        self.prepare_publication(lease)
        self.store.set_control(namespace, paused=True, reason="pause arrived after collection")
        with self.assertRaises(TrialNotReady):
            with self.store.publication_guard(lease):
                self.fail("paused trial entered activation boundary")
        with self.assertRaises(TrialNotReady):
            self.store.heartbeat(lease)

    def test_never_started_expired_slot_remains_a_visible_miss(self):
        namespace, start, _, _, jobs = self.make_trial()
        self.wait_start(start)
        with self.store._tx() as conn:
            # Fault injection moves both slot timestamps into the past while
            # preserving the database constraint, without rewriting its event.
            conn.execute("""UPDATE batch_v3.jobs SET due_at=clock_timestamp()-interval '2 seconds',
                            deadline_at=clock_timestamp()-interval '1 second' WHERE job_id=%s""", (jobs[0]["job_id"],))
        self.assertEqual(self.store.reconcile(namespace)["deadline_missed"], 1)
        summary = self.store.summary(namespace)
        self.assertEqual(summary["expected_count"], 1)
        self.assertEqual(summary["counts"], {"deadline_missed": 1})
        self.assertEqual(summary["attempt_count"], 0)
        self.assertEqual(summary["verified_count"], 0)

    def test_retry_budget_has_cooldown_and_rolling_batch_limit(self):
        namespace, start, _, _, jobs = self.make_trial(count=3)
        self.wait_start(start)
        for _ in jobs:
            lease = self.store.claim(namespace, "first-worker")
            self.assertIsNotNone(lease)
            self.store.fail(lease, "source_timeout", retryable=True)
        self.assertIsNone(self.store.claim(namespace, "retry-worker"))
        # Make the per-job cooldown eligible; batch cooldown/rate enforcement
        # must still apply to independent jobs in this one workflow scope.
        with self.store._tx() as conn:
            conn.execute("UPDATE batch_v3.jobs SET not_before=clock_timestamp()-interval '1 second' WHERE namespace=%s", (namespace,))
        first_retry = self.store.claim(namespace, "retry-worker")
        self.assertIsNotNone(first_retry)
        self.assertIsNone(self.store.claim(namespace, "retry-worker-2"))
        with self.store._tx() as conn:
            conn.execute("UPDATE batch_v3.attempts SET started_at=clock_timestamp()-interval '16 minutes' WHERE attempt_id=%s", (first_retry.attempt_id,))
        second_retry = self.store.claim(namespace, "retry-worker-2")
        self.assertIsNotNone(second_retry)
        with self.store._tx() as conn:
            conn.execute("UPDATE batch_v3.attempts SET started_at=clock_timestamp()-interval '16 minutes' WHERE attempt_id=%s", (second_retry.attempt_id,))
        self.assertIsNone(self.store.claim(namespace, "retry-worker-3"))

    def test_audit_events_cannot_be_updated_or_deleted(self):
        namespace, _, _, _, _ = self.make_trial()
        with self.assertRaises(Exception):
            with self.store._tx() as conn:
                conn.execute("UPDATE batch_v3.events SET kind='fake_success' WHERE namespace=%s", (namespace,))
        with self.assertRaises(Exception):
            with self.store._tx() as conn:
                conn.execute("DELETE FROM batch_v3.events WHERE namespace=%s", (namespace,))
        self.assertIn("requested", [e["kind"] for e in self.store.events(namespace)])


if __name__ == "__main__":
    unittest.main()
