"""Exercise the real isolated filesystem boundary, including lost acknowledgements."""
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from batch_v3 import publisher as p
from batch_v3.store import Lease, StaleLease

UTC = timezone.utc
NS = "trial-v3-publisher-test"
TARGET = "melon--melon_top100"


class PublisherTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "publisher"
        self.publisher = p.FsPublisher(self.root)
        self.when = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
        self.lease = self.lease_for(self.when, token=1)
        self.payload = b'{"source":"observed","rows":[1,2]}'
        self.command = self.command_for(self.lease, self.payload)

    def lease_for(self, when, token):
        job_id = hashlib.sha256((NS + when.isoformat()).encode()).hexdigest()
        return Lease(job_id, "attempt-" + str(token), "worker_1", token, token,
                     {"namespace": NS, "batch": "melon", "scope": "melon_top100", "job_id": job_id,
                      "due_at": when, "deadline_at": datetime.now(UTC) + timedelta(minutes=10)})

    def command_for(self, lease, payload, expected=None):
        checksum = hashlib.sha256(payload).hexdigest()
        return {"namespace": NS, "target": TARGET, "sha256": checksum,
                "command_id": hashlib.sha256((NS + "|" + lease.job_id + "|" + checksum).encode()).hexdigest(),
                "source_at": lease.job["due_at"].isoformat(), "expected_current_sha256": expected,
                "fence_token": lease.fence_token}

    @contextmanager
    def guard(self, lease=None, **changes):
        lease = lease or self.lease
        yield {**lease.job, "owner": lease.owner, "generation": lease.generation,
               "active_attempt_id": lease.attempt_id, "fence_token": lease.fence_token,
               "state": "running", "phase": "publishing", "db_now": datetime.now(UTC),
               "lease_until": datetime.now(UTC) + timedelta(minutes=2), **changes}

    def publish(self, lease=None, payload=None, command=None, guard=None):
        lease = lease or self.lease
        payload = self.payload if payload is None else payload
        command = self.command if command is None else command
        return self.publisher.publish(lease, command, payload, guard=guard or self.guard(lease))

    def test_publish_has_actual_byte_readback_and_explicit_trial_scope(self):
        receipt = self.publish()
        self.assertTrue(receipt["verified"])
        self.assertEqual(receipt["readback_sha256"], self.command["sha256"])
        self.assertLessEqual(p.stamp(receipt["published_at"]), p.stamp(receipt["readback_at"]))
        self.assertEqual(receipt["verification_scope"], "isolated_filesystem")
        self.assertFalse(receipt["production_qualified"])
        self.assertEqual(self.publisher.current(NS, TARGET)["command_id"], self.command["command_id"])
        self.assertEqual((self.root / NS / TARGET / "objects" / (receipt["sha256"] + ".bin")).read_bytes(), self.payload)

    def test_same_command_returns_exact_prior_receipt_without_a_new_activation(self):
        receipt = self.publish()
        @contextmanager
        def rejected():
            raise AssertionError("a replay must not request a new activation")
            yield
        with patch.object(p, "atomic_write", side_effect=AssertionError("duplicate activation")):
            self.assertEqual(self.publish(guard=rejected()), receipt)
        self.assertEqual(self.publisher.reconcile(NS, TARGET, self.command["command_id"], self.command["sha256"]), receipt)

    def test_same_command_cannot_change_payload_or_source_identity(self):
        before = self.publish()
        with self.assertRaises(p.PublishRejected):
            self.publish(payload=b"changed")
        changed = {**self.command, "source_at": (self.when - timedelta(hours=1)).isoformat()}
        with self.assertRaises(p.PublishRejected):
            self.publish(command=changed)
        self.assertEqual(self.publisher.current(NS, TARGET)["sha256"], before["sha256"])

    def test_older_fence_and_older_source_cannot_replace_a_newer_publication(self):
        self.publish()
        for when, token in ((self.when, 1), (self.when - timedelta(hours=1), 2)):
            lease = self.lease_for(when, token)
            payload = b"different"
            command = self.command_for(lease, payload, self.command["sha256"])
            with self.subTest(token=token), self.assertRaises(p.PublishRejected):
                self.publish(lease, payload, command)
        self.assertEqual(self.publisher.current(NS, TARGET)["sha256"], self.command["sha256"])

    def test_compare_and_swap_conflict_is_no_activation(self):
        self.publish()
        lease = self.lease_for(self.when + timedelta(seconds=1), 2)
        command = self.command_for(lease, b"new", "f" * 64)
        with self.assertRaisesRegex(p.PublishRejected, "compare_and_swap"):
            self.publish(lease, b"new", command)
        self.assertEqual(self.publisher.current(NS, TARGET)["sha256"], self.command["sha256"])

    def test_concurrent_candidates_have_one_destination_winner(self):
        self.publish()
        start = Barrier(2)
        def candidate(token):
            lease = self.lease_for(self.when + timedelta(seconds=token), token)
            payload = ("candidate-" + str(token)).encode()
            command = self.command_for(lease, payload, self.command["sha256"])
            start.wait(timeout=2)
            try:
                return self.publish(lease, payload, command)
            except p.PublishRejected as exc:
                return exc
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(candidate, (2, 3)))
        receipts = [result for result in results if isinstance(result, dict)]
        self.assertEqual(len(receipts), 1)
        self.assertEqual(sum(isinstance(result, p.PublishRejected) for result in results), 1)
        self.assertEqual(self.publisher.current(NS, TARGET)["command_id"], receipts[0]["command_id"])

    def test_stale_database_owner_is_rejected_before_activation(self):
        @contextmanager
        def stale():
            raise StaleLease("owner replaced")
            yield
        with self.assertRaises(StaleLease):
            self.publish(guard=stale())
        self.assertIsNone(self.publisher.current(NS, TARGET))
        self.assertIsNone(self.publisher.reconcile(NS, TARGET, self.command["command_id"], self.command["sha256"]))

    def test_destination_checks_authority_scope_deadline_and_clock(self):
        for changes in ({"owner": "other"}, {"scope": "melon_hot100"},
                        {"phase": "validated"}, {"deadline_at": self.when},
                        {"lease_until": self.when}, {"db_now": self.when}):
            with self.subTest(changes=changes), self.assertRaises(p.PublishRejected):
                self.publish(guard=self.guard(**changes))
            self.assertIsNone(self.publisher.current(NS, TARGET))

    def test_ack_lost_after_activation_reconciles_without_republication(self):
        real = p.atomic_write
        def lose_ack(path, raw):
            real(path, raw)
            raise OSError("simulated lost acknowledgement after pointer activation")
        with patch.object(p, "atomic_write", side_effect=lose_ack), self.assertRaises(OSError):
            self.publish()
        pointer = self.publisher.current(NS, TARGET)
        self.assertEqual(pointer["command_id"], self.command["command_id"])
        with patch.object(p, "atomic_write", side_effect=AssertionError("must not republish")):
            receipt = self.publisher.reconcile(NS, TARGET, self.command["command_id"], self.command["sha256"])
        self.assertTrue(receipt["reconciled"])
        self.assertEqual(receipt["published_at"], pointer["published_at"])

    def test_database_guard_exit_failure_is_also_reconciled(self):
        @contextmanager
        def lost_commit_ack():
            with self.guard() as authority:
                yield authority
            raise ConnectionError("lost database commit acknowledgement")
        with self.assertRaises(ConnectionError):
            self.publish(guard=lost_commit_ack())
        receipt = self.publisher.reconcile(NS, TARGET, self.command["command_id"], self.command["sha256"])
        self.assertTrue(receipt["verified"])
        self.assertTrue(receipt["reconciled"])

    def test_next_publication_preserves_receipt_of_an_interrupted_prior_activation(self):
        real = p.atomic_write
        def lose_ack(path, raw):
            real(path, raw)
            raise OSError("lost ack")
        with patch.object(p, "atomic_write", side_effect=lose_ack), self.assertRaises(OSError):
            self.publish()
        lease = self.lease_for(self.when + timedelta(seconds=1), 2)
        command = self.command_for(lease, b"newer", self.command["sha256"])
        latest = self.publish(lease, b"newer", command)
        original = self.publisher.reconcile(NS, TARGET, self.command["command_id"], self.command["sha256"])
        self.assertTrue(original["verified"])
        self.assertNotEqual(original["command_id"], latest["command_id"])
        self.assertEqual(self.publisher.current(NS, TARGET)["command_id"], latest["command_id"])

    def test_stored_object_or_pointer_tampering_is_not_success(self):
        self.publish()
        folder = self.root / NS / TARGET
        raw = (folder / "current.json").read_bytes()
        (folder / "current.json").write_bytes(raw.replace(b"batch_v3_current", b"batch_v3_corrupt"))
        with self.assertRaises(p.PublicationCorrupt):
            self.publisher.reconcile(NS, TARGET, self.command["command_id"], self.command["sha256"])
        (folder / "current.json").write_bytes(raw)
        (folder / "objects" / (self.command["sha256"] + ".bin")).write_bytes(b"tampered")
        with self.assertRaises(p.PublicationCorrupt):
            self.publisher.reconcile(NS, TARGET, self.command["command_id"], self.command["sha256"])

    def test_unowned_production_or_symlink_paths_are_refused(self):
        with self.assertRaises(ValueError):
            p.FsPublisher("/web/isegye-idol/.v3-trial")
        foreign = Path(self.temporary.name) / "foreign"; foreign.mkdir()
        (foreign / "important.txt").write_text("preserve")
        with self.assertRaises(p.PublishRejected):
            p.FsPublisher(foreign)
        (self.root / NS).symlink_to(foreign, target_is_directory=True)
        with self.assertRaises(p.PublicationCorrupt):
            self.publish()
        self.assertEqual(list(foreign.iterdir()), [foreign / "important.txt"])

    def test_namespace_target_and_future_source_are_rejected(self):
        for changes in ({"namespace": "production"}, {"target": "../current"},
                        {"target": "melon--melon_hot100"},
                        {"source_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat()}):
            with self.subTest(changes=changes), self.assertRaises(p.PublishRejected):
                self.publish(command={**self.command, **changes})
        self.assertEqual(list(self.root.iterdir()), [self.root / ".owner"])

    def test_prepared_bytes_are_not_proof_of_activation(self):
        with patch.object(p, "atomic_write", side_effect=OSError("before activation")), self.assertRaises(OSError):
            self.publish()
        self.assertIsNone(self.publisher.reconcile(NS, TARGET, self.command["command_id"], self.command["sha256"]))
        self.assertIsNone(self.publisher.current(NS, TARGET))


if __name__ == "__main__":
    unittest.main()
