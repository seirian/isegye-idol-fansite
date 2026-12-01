"""V3 calendar, source, archive and real PostgreSQL/FS runtime boundary tests.

Network tests use explicit synthetic responses. PostgreSQL tests use brief,
clearly labelled protocol fixtures so they do not pretend that72 hours elapsed.
The production configuration's fixed72-hour calendar is tested independently.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from batch_v3.archive import Archive
from batch_v3.config import BatchSpec, Config, KST, canonical, example, runtime_digest
from batch_v3.melon import CaptureError, fetch_chart, validate_chart
from batch_v3.publisher import FsPublisher
from batch_v3.scheduler import install_plan, slots
from batch_v3.store import Store, TrialNotReady
from batch_v3.worker import _collect, execute_one, supervised_collect

UTC = timezone.utc
DSN = os.environ.get("TEST_BATCH_V3_DSN")


def chart_html(at, *, count=100, duplicate=False):
    local = at.astimezone(KST)
    rows = [f'<tr data-song-no="{100000+i}"><td><span class="rank">{i}</span></td></tr>'
            for i in range(1, count + 1)]
    if duplicate:
        rows.append(rows[0])
    return (f'<div class="calendar_prid"><span class="year">{local:%Y.%m.%d}</span>'
            f'<span class="hour">{local:%H:%M}</span></div><table><tbody>'
            + "".join(rows) + "</tbody></table>").encode()


class CalendarAndArchiveTests(unittest.TestCase):
    def test_fixed_72_hours_include_all_144_chart_jobs_and_54_pairs(self):
        start = datetime(2026, 11, 30, 23, tzinfo=KST)
        config = Config.from_dict(example(start))
        planned = list(slots(config))
        self.assertEqual(len(planned), 144)
        self.assertEqual(sum(j["policy_paused"] for j in planned), 36)
        active = [j for j in planned if not j["policy_paused"]]
        self.assertEqual(len(active), 108)
        self.assertEqual(len({j["due_at"] for j in active}), 54)
        self.assertEqual(len({(j["batch"], j["scope"], j["due_at"]) for j in planned}), 144)
        self.assertEqual(min(j["due_at"] for j in planned), config.start_at)
        self.assertTrue(all(config.start_at <= j["due_at"] < config.end_at for j in planned))
        self.assertTrue(all(j["deadline_at"] <= config.end_at for j in planned))
        self.assertEqual((config.end_at - config.start_at).total_seconds(), 72 * 3600)

    def test_configuration_rejects_fractional_calendar_values_and_mutable_source(self):
        doc = example(datetime(2026, 12, 2, tzinfo=KST))
        config = Config.from_dict(doc)
        before = config.sha256
        doc["cutoverTargets"].clear()
        doc["batches"][0]["scope"] = "changed"
        self.assertEqual(config.sha256, before)
        for field, value in (("hour", 1.5), ("minute", True), ("weekday", 2.5),
                             ("night_pause", "false"), ("required", 1), ("grace_seconds", 0.5)):
            with self.subTest(field=field), self.assertRaises((TypeError, ValueError)):
                BatchSpec("fixture", "snapshot", "daily", **{field: value})

    def test_configuration_rejects_success_conditioned_or_shifted_window(self):
        doc = example(datetime(2026, 12, 2, tzinfo=KST))
        for field, value in (("startAt", "2026-12-02T00:01:00+09:00"),
                             ("endAt", "2026-12-05T01:00:00+09:00"),
                             ("timezone", "UTC"), ("mode", "production")):
            altered = deepcopy(doc)
            altered[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                Config.from_dict(altered)

    def test_duplicate_json_config_keys_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text('{"schemaVersion":3,"schemaVersion":3}')
            with self.assertRaises(ValueError):
                Config.load(path)

    def test_runtime_pin_tracks_executable_material_not_catalog_only_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "scripts/batch_v3").mkdir(parents=True)
            (root / "scripts/example.py").write_text("VERSION = 1\n")
            (root / "scripts/batch_v3/schema.sql").write_text("SELECT 1;\n")
            (root / "deploy/batch-v3").mkdir(parents=True)
            (root / "deploy/batch-v3/requirements.txt").write_text("fixture==1\n")
            before = runtime_digest(root)
            (root / "catalog").mkdir()
            (root / "catalog/data.json").write_text('{"new":"data"}')
            self.assertEqual(runtime_digest(root), before)
            (root / "scripts/example.py").write_text("VERSION = 2\n")
            self.assertNotEqual(runtime_digest(root), before)

    def test_archive_exact_replay_does_not_overwrite_corruption(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Archive(directory)
            at = datetime(2026, 12, 1, 12, tzinfo=UTC)
            ref = archive.put("trial-archive-test", "melon", "melon_top100", at, b"original raw body")
            self.assertEqual(archive.put("trial-archive-test", "melon", "melon_top100", at, b"original raw body"), ref)
            self.assertNotIn("source_at", ref)
            self.assertEqual(ref["indexed_at"], at.isoformat())
            self.assertEqual(archive.read(ref), b"original raw body")
            with self.assertRaises(ValueError):
                archive.read({**ref, "bytes": ref["bytes"] + 1})
            (archive.root / ref["path"]).write_bytes(b"corrupted")
            with self.assertRaises(ValueError):
                archive.read(ref)
            with self.assertRaises(ValueError):
                archive.put("trial-archive-test", "melon", "melon_top100", at, b"original raw body")
            self.assertEqual((archive.root / ref["path"]).read_bytes(), b"corrupted")

    def test_archive_lookup_rejects_cross_namespace_traversal_and_symlinks(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as outside:
            archive = Archive(directory)
            at = datetime(2026, 12, 1, 12, tzinfo=UTC)
            with self.assertRaises(ValueError):
                archive.find("trial-a/../trial-b", "melon", "melon_top100", at)
            with self.assertRaises(ValueError):
                archive.find("trial-archive-test", "melon", "melon_top100", at, kind="*")
            (archive.root / "trial-linked-test").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                archive.put("trial-linked-test", "melon", "melon_top100", at, b"bytes")
            self.assertEqual(list(Path(outside).iterdir()), [])


class SourceAndSupervisorTests(unittest.TestCase):
    def setUp(self):
        self.at = datetime(2026, 12, 1, 12, tzinfo=UTC)

    def test_actual_source_clock_full_100_unique_ranks_are_required(self):
        raw = chart_html(self.at)
        value = validate_chart("melon_top100", self.at, raw, self.at + timedelta(minutes=10))
        chart = value["charts"]["melon_top100"]
        self.assertEqual(len(chart["rows"]), 100)
        self.assertEqual(chart["sourceAt"], self.at.isoformat())
        self.assertEqual(chart["responseSha256"], hashlib.sha256(raw).hexdigest())
        for invalid in (chart_html(self.at, count=99), chart_html(self.at, duplicate=True),
                        chart_html(self.at - timedelta(hours=1)), b"no original source clock"):
            with self.subTest(invalid=invalid[:70]), self.assertRaises(CaptureError):
                validate_chart("melon_top100", self.at, invalid, self.at + timedelta(minutes=10))
        with self.assertRaises(CaptureError):
            validate_chart("melon_top100", self.at, raw, self.at - timedelta(minutes=1))

    def test_http_failure_is_bounded_and_retains_retry_after_and_phase(self):
        for status, retry_after, retryable in ((429, "120", True), (503, "120", True),
                                               (429, "1200", False), (503, "malformed", False),
                                               (403, "120", False), (302, "120", False)):
            response = MagicMock(status=status)
            response.getheader.return_value = retry_after
            connection = MagicMock()
            connection.getresponse.return_value = response
            fake_socket = MagicMock()
            with self.subTest(status=status, retry_after=retry_after), \
                 patch("batch_v3.melon.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 443))]), \
                 patch("batch_v3.melon.socket.socket", return_value=fake_socket), \
                 patch("batch_v3.melon.ssl.create_default_context") as tls, \
                 patch("batch_v3.melon.http.client.HTTPSConnection", return_value=connection):
                tls.return_value.wrap_socket.return_value = fake_socket
                with self.assertRaises(CaptureError) as caught:
                    fetch_chart("melon_top100")
                self.assertEqual(caught.exception.retryable, retryable)
                self.assertEqual(caught.exception.detail["phase"], "headers")
                self.assertEqual(caught.exception.detail["retry_after"], retry_after)
                self.assertEqual(connection.request.call_count, 1)

    def test_wrong_hour_raw_body_is_preserved_without_a_successful_observation(self):
        with tempfile.TemporaryDirectory() as directory:
            request = {"namespace": "trial-source-test", "job": {"batch": "melon", "scope": "melon_top100",
                       "due_at": self.at.isoformat()}, "archive_root": directory, "repo_root": directory, "timeout_seconds": 5}
            original = chart_html(self.at - timedelta(hours=1))
            with patch("batch_v3.worker.fetch_chart", return_value=(original, {"total_ms": 1})), \
                 patch("batch_v3.worker.validate_chart", side_effect=CaptureError("wrong_source_hour", retryable=True)):
                result = _collect(request)
            self.assertFalse(result["ok"])
            self.assertEqual(result["reason"], "wrong_source_hour")
            self.assertFalse(result["detail"]["raw"]["source_clock_verified"])
            self.assertEqual(Archive(directory).read(result["detail"]["raw"]), original)
            self.assertEqual(Archive(directory).find(request["namespace"], "melon", "melon_top100", self.at), [])

    def test_supervisor_drains_large_receipt_and_does_not_inherit_operating_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            module = repo / "scripts/batch_v3"
            module.mkdir(parents=True)
            (module / "__init__.py").write_text("")
            (module / "worker.py").write_text(
                "import json,os,sys\n"
                "sys.stdin.buffer.read()\n"
                "seen={k:k in os.environ for k in ('ISEGYE_SFTP_PASSWORD','GITHUB_TOKEN','DATABASE_URL','ISEGYE_YOUTUBE_API_KEY')}\n"
                "print(json.dumps({'ok':False,'reason':'synthetic_large_receipt','retryable':False,'detail':{'padding':'x'*100000,'seen':seen}}))\n")
            now = datetime.now(UTC)
            lease = SimpleNamespace(job={"namespace": "trial-supervisor-test", "batch": "melon", "scope": "melon_top100",
                                         "due_at": now, "deadline_at": now + timedelta(seconds=30)})
            store = SimpleNamespace(db_now=lambda: datetime.now(UTC), heartbeat=lambda *_: None)
            env = {"ISEGYE_SFTP_PASSWORD": "test-secret", "GITHUB_TOKEN": "test-token", "DATABASE_URL": "test-dsn",
                   "ISEGYE_YOUTUBE_API_KEY": "test-source-key"}
            with patch.dict(os.environ, env):
                result = supervised_collect(store, lease, repo / "archive", repo, max_seconds=5)
            self.assertEqual(len(result["detail"]["padding"]), 100000)
            self.assertEqual(result["detail"]["seen"], {
                "ISEGYE_SFTP_PASSWORD": False, "GITHUB_TOKEN": False, "DATABASE_URL": False,
                "ISEGYE_YOUTUBE_API_KEY": True})


class WorkerLifecycleTests(unittest.TestCase):
    def test_prior_state_uses_latest_earlier_validated_slot_and_explicit_initialization(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            module = repo / "scripts/batch_v3"
            module.mkdir(parents=True)
            (module / "__init__.py").write_text("")
            (module / "worker.py").write_text(
                "import json,sys\n"
                "request=json.load(sys.stdin)\n"
                "print(json.dumps({'ok':False,'reason':'protocol_fixture','detail':{'prior':request.get('prior_reference'),'initialize':request.get('initialize_state')}}))\n")
            now = datetime.now(UTC)
            due = now.replace(minute=0, second=0, microsecond=0)
            lease = SimpleNamespace(job={"namespace": "trial-state-routing", "batch": "albums", "scope": "registered",
                                         "due_at": due, "deadline_at": now + timedelta(minutes=5)})

            def prior(hours, *, scope="registered", validated=True):
                return {"batch": "albums", "scope": scope, "due_at": due + timedelta(hours=hours),
                        "checkpoints": {"validated": {"evidence": {"archive": {"path": "fixture-" + str(hours)}}}}
                        if validated else {}}

            rows = [prior(-2), prior(-1), prior(1), prior(-0.5, validated=False), prior(-0.25, scope="other")]
            store = SimpleNamespace(db_now=lambda: datetime.now(UTC), heartbeat=lambda *_: None,
                                    jobs=lambda _: rows)
            result = supervised_collect(store, lease, repo / "archive", repo, max_seconds=5)
            self.assertEqual(result["detail"], {"prior": {"path": "fixture--1"}, "initialize": False})
            rows.clear()
            result = supervised_collect(store, lease, repo / "archive", repo, max_seconds=5)
            self.assertEqual(result["detail"], {"prior": None, "initialize": True})

    def fixture(self, directory, now, *, paused=False, stopped=False, start=None, end=None, unknown=False):
        repo = Path(directory)
        (repo / "scripts").mkdir(exist_ok=True)
        document = {"protocolFixture": True}
        config = SimpleNamespace(namespace="trial-lifecycle-test", document=document)
        trial = {"config": {**document, "runtimeSha256": runtime_digest(repo)},
                 "paused": paused, "stop_requested": stopped,
                 "start_at": start or now - timedelta(hours=1), "end_at": end or now + timedelta(hours=1)}
        store = MagicMock()
        store.trial.return_value = trial
        store.db_now.return_value = now
        store.claim.return_value = None
        store.jobs.return_value = ([{"job_id": "a" * 64, "state": "publication_unknown", "checkpoints": {
            "publishing": {"evidence": {"target": "melon--melon_top100", "command_id": "b" * 64,
                                        "sha256": "c" * 64}}}}] if unknown else [])
        archive = SimpleNamespace(root=repo / "archive")
        publisher = MagicMock()
        return store, config, archive, publisher, repo

    def test_db_clock_and_controls_prevent_work_before_start_or_after_fixed_end(self):
        now = datetime(2026, 12, 1, 12, tzinfo=UTC)
        cases = [({"start": now + timedelta(seconds=1)}, "planned_wait"),
                 ({"end": now}, "window_finished"),
                 ({"paused": True}, "paused"), ({"stopped": True}, "stopped")]
        for settings, expected in cases:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as directory:
                store, config, archive, publisher, repo = self.fixture(directory, now, **settings)
                collector = MagicMock(side_effect=AssertionError("source must not execute"))
                with patch("batch_v3.worker.datetime") as local_clock:
                    local_clock.now.side_effect = AssertionError("DB clock must decide the window")
                    result = execute_one(store, config, archive, publisher, repo, "fixture", collector=collector)
                self.assertEqual(result["state"], expected)
                store.claim.assert_not_called()
                collector.assert_not_called()
                publisher.publish.assert_not_called()

    def test_unknown_target_error_is_durable_and_does_not_block_unrelated_admission(self):
        with tempfile.TemporaryDirectory() as directory:
            now = datetime.now(UTC)
            store, config, archive, publisher, repo = self.fixture(directory, now, unknown=True)
            publisher.reconcile.side_effect = ValueError("synthetic corrupt target")
            result = execute_one(store, config, archive, publisher, repo, "fixture")
            self.assertEqual(result["state"], "idle")
            self.assertEqual(result["reconciliation"]["errorCount"], 1)
            self.assertEqual(result["reconciliation"]["resolved"], 0)
            store.record_reconciliation_failure.assert_called_once_with("a" * 64, error_type="ValueError")
            store.resolve_publication_unknown.assert_not_called()
            store.claim.assert_called_once()

    def test_failed_diagnostic_persistence_stops_new_work_on_database_uncertainty(self):
        with tempfile.TemporaryDirectory() as directory:
            now = datetime.now(UTC)
            store, config, archive, publisher, repo = self.fixture(directory, now, unknown=True)
            publisher.reconcile.side_effect = ValueError("synthetic corrupt target")
            store.record_reconciliation_failure.side_effect = ConnectionError("synthetic database outage")
            with self.assertRaises(ConnectionError):
                execute_one(store, config, archive, publisher, repo, "fixture")
            store.claim.assert_not_called()
            publisher.publish.assert_not_called()


@unittest.skipUnless(DSN, "real PostgreSQL + filesystem integration requires TEST_BATCH_V3_DSN")
class WorkerDatabaseIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = Store(DSN)
        cls.store.migrate()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.repo = self.root / "source"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "scripts/runtime_fixture.py").write_text("TEST_PROTOCOL = 1\n")
        self.archive = Archive(self.root / "archive")
        self.publisher = FsPublisher(self.root / "publisher")

    def protocol_fixture(self):
        # This is deliberately a brief protocol fixture, NOT Config.load and
        # NOT an activated72-hour evaluation. Real DB clocks and leases apply.
        namespace = "trial-runtime-" + uuid.uuid4().hex
        start = self.store.db_now() + timedelta(seconds=0.4)
        end = start + timedelta(hours=1)
        document = {"testOnly": "short_real_database_protocol_fixture", "namespace": namespace}
        config = SimpleNamespace(namespace=namespace, document=document, start_at=start, end_at=end)
        self.store.register_trial(namespace, start, end,
                                  {**document, "runtimeSha256": runtime_digest(self.repo)}, "runtime-fixture")
        job = self.store.enqueue(namespace, "runtime_test", "snapshot", start, end, {"fixture": True})
        self.store.seal_plan(namespace, [job["job_id"]])
        while self.store.db_now() < start:
            time.sleep(0.015)
        return config, job

    @staticmethod
    def collector(store, lease, archive_root, repo_root):
        raw = canonical({"fixture": "immutable_source", "job": lease.job_id,
                         "source_at": lease.job["due_at"].isoformat()})
        ref = Archive(archive_root).put(lease.job["namespace"], lease.job["batch"], lease.job["scope"],
                                      lease.job["due_at"], raw, kind="validated")
        return {"ok": True, "verified": True, "reference": ref, "sha256": ref["sha256"],
                "evidence": {"source_at": lease.job["due_at"].isoformat(), "independent_source": True}}

    def run_worker(self, config, *, publisher=None, collector=None):
        return execute_one(self.store, config, self.archive, publisher or self.publisher, self.repo,
                           "runtime-fixture", collector=collector or self.collector)

    def test_full_worker_commits_exact_fs_readback_and_does_not_publish_twice(self):
        config, job = self.protocol_fixture()
        result = self.run_worker(config)
        self.assertEqual(result["state"], "published_verified")
        before = self.publisher.current(config.namespace, "runtime_test--snapshot")
        self.assertEqual(before["job_id"], job["job_id"])
        self.assertEqual(self.run_worker(config)["state"], "idle")
        self.assertEqual(self.publisher.current(config.namespace, "runtime_test--snapshot"), before)
        snapshot = self.store.report_snapshot(config.namespace)
        self.assertEqual(snapshot["summary"]["verified_count"], 1)
        self.assertEqual(snapshot["summary"]["registered_count"], len(snapshot["jobs"]))
        self.assertEqual(snapshot["summary"]["attempt_count"], len(snapshot["attempts"]))
        self.assertEqual(len(snapshot["attempts"]), 1)
        self.assertEqual(snapshot["jobs"][0]["result"]["verification_scope"], "isolated_filesystem")
        self.assertFalse(snapshot["jobs"][0]["result"]["production_qualified"])

    def test_lost_publish_ack_reconciles_same_pointer_without_second_write(self):
        config, _ = self.protocol_fixture()
        actual = self.publisher

        class LoseAck:
            publish_count = 0

            def current(self, *args):
                return actual.current(*args)

            def reconcile(self, *args):
                return actual.reconcile(*args)

            def publish(self, *args, **kwargs):
                self.publish_count += 1
                actual.publish(*args, **kwargs)
                raise OSError("synthetic acknowledgement loss after durable activation")

        unreliable = LoseAck()
        self.assertEqual(self.run_worker(config, publisher=unreliable)["state"], "publication_unknown")
        before = actual.current(config.namespace, "runtime_test--snapshot")
        self.assertIsNotNone(before)
        self.assertEqual(self.run_worker(config, publisher=unreliable)["state"], "idle")
        self.assertEqual(actual.current(config.namespace, "runtime_test--snapshot"), before)
        self.assertEqual(unreliable.publish_count, 1)
        self.assertEqual(self.store.jobs(config.namespace)[0]["state"], "published_verified")
        self.assertEqual(self.store.attempts(config.namespace)[0]["outcome"], "publication_unknown")

    def test_reconciliation_diagnostics_are_deduplicated_and_never_change_publication_state(self):
        config, _ = self.protocol_fixture()
        actual = self.publisher

        class LoseAck:
            current = actual.current
            reconcile = actual.reconcile

            def publish(self, *args, **kwargs):
                actual.publish(*args, **kwargs)
                raise OSError("synthetic ack loss")

        self.assertEqual(self.run_worker(config, publisher=LoseAck())["state"], "publication_unknown")
        unknown = self.store.jobs(config.namespace)[0]
        self.assertTrue(self.store.record_reconciliation_failure(unknown["job_id"], error_type="PublicationCorrupt"))
        self.assertFalse(self.store.record_reconciliation_failure(unknown["job_id"], error_type="PublicationCorrupt"))
        self.assertEqual(self.store.jobs(config.namespace)[0]["state"], "publication_unknown")
        diagnostics = [e for e in self.store.events(config.namespace) if e["kind"] == "publication_reconciliation_failed"]
        self.assertEqual(len(diagnostics), 1)
        self.assertEqual(diagnostics[0]["detail"]["error_type"], "PublicationCorrupt")
        self.run_worker(config)
        self.assertEqual(self.store.jobs(config.namespace)[0]["state"], "published_verified")
        self.assertFalse(self.store.record_reconciliation_failure(unknown["job_id"], error_type="DifferentError"))

    def test_revoked_lease_after_collection_cannot_create_a_publication(self):
        config, _ = self.protocol_fixture()

        def revoke(store, lease, archive_root, repo_root):
            result = self.collector(store, lease, archive_root, repo_root)
            with store._tx() as conn:
                conn.execute("UPDATE batch_v3.jobs SET lease_until=clock_timestamp()-interval '1 second' WHERE job_id=%s", (lease.job_id,))
            return result

        self.assertEqual(self.run_worker(config, collector=revoke)["state"], "authority_lost")
        self.assertIsNone(self.publisher.current(config.namespace, "runtime_test--snapshot"))
        self.assertEqual(self.store.reconcile(config.namespace)["retry_wait"], 1)
        self.assertEqual(len(list(self.archive.root.rglob("validated-*.bin"))), 1)

    def test_config_and_runtime_drift_fail_before_claim_or_source_request(self):
        config, _ = self.protocol_fixture()
        wrong = SimpleNamespace(namespace=config.namespace, document={**config.document, "changed": True})
        with self.assertRaises(TrialNotReady):
            self.run_worker(wrong)
        (self.repo / "scripts/runtime_fixture.py").write_text("TEST_PROTOCOL = 2\n")
        with self.assertRaises(TrialNotReady):
            self.run_worker(config)
        self.assertEqual(self.store.attempts(config.namespace), [])

    def test_another_trial_archive_cannot_be_accepted_as_this_job_output(self):
        config, _ = self.protocol_fixture()

        def wrong_archive(store, lease, archive_root, repo_root):
            raw = canonical({"source_at": lease.job["due_at"].isoformat(), "wrong_trial": True})
            ref = Archive(archive_root).put("trial-unrelated-source", lease.job["batch"], lease.job["scope"],
                                          lease.job["due_at"], raw, kind="validated")
            return {"ok": True, "verified": True, "reference": ref, "sha256": ref["sha256"],
                    "evidence": {"source_at": lease.job["due_at"].isoformat(), "independent_source": True}}

        result = self.run_worker(config, collector=wrong_archive)
        self.assertEqual(result["state"], "failed")
        self.assertIsNone(self.publisher.current(config.namespace, "runtime_test--snapshot"))

    def test_sealed_calendar_report_keeps_declared_54_pair_denominator(self):
        from batch_v3.report import build_report
        start = (self.store.db_now() + timedelta(hours=2)).replace(minute=0, second=0, microsecond=0)
        doc = example(start)
        doc["namespace"] = "trial-report-" + uuid.uuid4().hex
        config = Config.from_dict(doc)
        install_plan(self.store, config, "runtime-fixture", runtime_digest(self.repo))
        report = build_report(self.store, config)
        self.assertEqual(report["eligibleJobs"], 108)
        self.assertEqual(report["plannedPausedJobs"], 36)
        self.assertEqual(report["expectedMelonPairs"], 54)
        self.assertEqual(report["verifiedMelonPairs"], 0)
        self.assertFalse(report["isolatedTrialPassed"])
        self.assertFalse(report["readyForCutover"])
        self.assertFalse(report["fullCutoverGates"]["v1_same_slot_comparison_qualified"])
        self.assertFalse(report["fullCutoverGates"]["independent_watchdog_qualified"])

        # Fault-injected read snapshot: two expected rows are unavailable.
        # Reporting must show the fixed denominator and fail the exact-plan gate.
        snapshot = self.store.report_snapshot(config.namespace)
        missing_hour = next(j["due_at"] for j in snapshot["jobs"] if j["state"] != "paused_by_policy")
        missing = [j for j in snapshot["jobs"] if j["due_at"] == missing_hour]
        snapshot["jobs"] = [j for j in snapshot["jobs"] if j["due_at"] != missing_hour]
        snapshot["summary"]["missing_expected_ids"] = [j["job_id"] for j in missing]
        snapshot["summary"]["registered_count"] = len(snapshot["jobs"])
        simulated = SimpleNamespace(report_snapshot=lambda _: deepcopy(snapshot))
        report = build_report(simulated, config)
        self.assertEqual(report["expectedMelonPairs"], 54)
        self.assertEqual(report["eligibleJobs"], 108)
        self.assertFalse(report["trialGates"]["exact_plan_present"])
        self.assertFalse(report["isolatedTrialPassed"])


if __name__ == "__main__":
    unittest.main()
