"""Operator boundary tests. All DB/network calls are fakes; no trial is started."""
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from batch_v3 import cli
from batch_v3.config import Config
from batch_v3.store import Store as RealStore, IntentConflict

UTC = timezone.utc
NOW = datetime(2026, 12, 1, 12, 30, tzinfo=UTC)
START = datetime(2026, 12, 1, 13, 0, tzinfo=UTC)
STATE_ROOT = Path("/var/lib/isegye-batch-v3-unit-test")
REVISION = "a" * 40


class FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


class CliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.config_path = self.directory / "trial.json"
        self.deployment_path = self.directory / "deployment.json"
        self.document = cli.configuration(START.isoformat(), "melon")
        self.config_path.write_text(json.dumps(self.document))
        self.deployment = {"purpose": "isegye-batch-v3-shadow", "hostId": "test-dedicated-worker",
                           "durableStorage": True, "supervisor": "docker-compose", "stateRoot": str(STATE_ROOT)}
        self.deployment_path.write_text(json.dumps(self.deployment))
        self.enterContext(patch.dict(os.environ, {"BATCH_V3_DATABASE_URL": "postgresql://synthetic-dedicated/trial"}, clear=True))
        self.enterContext(patch.object(cli, "datetime", FixedClock))
        self.store = Mock(spec=RealStore)
        self.store.db_now.return_value = NOW
        self.store_class = self.enterContext(patch.object(cli, "Store", return_value=self.store))
        self.plan = self.enterContext(patch.object(cli, "install_plan", return_value={"expected_count": 144}))
        self.runtime = self.enterContext(patch.object(cli, "runtime_digest", return_value="b" * 64))
        self.execute = self.enterContext(patch.object(cli, "execute_one", return_value={"state": "no_work"}))
        self.report = self.enterContext(patch.object(cli, "build_report", return_value={
            "summary": {"evaluation_finished": False}, "trialStarted": False, "readyForCutover": False}))
        self.archive = self.enterContext(patch.object(cli, "Archive"))
        self.publisher = self.enterContext(patch.object(cli, "FsPublisher"))
        self.storage = self.enterContext(patch.object(cli, "storage_probe", return_value=dict(cli.STORAGE_PROBE_CHECKS)))

    def arguments(self, action, *, state_root=STATE_ROOT, config=None):
        return [action, "--config", str(config or self.config_path), "--state-root", str(state_root),
                "--deployment", str(self.deployment_path), "--code-revision", REVISION]

    def invoke(self, action, *, state_root=STATE_ROOT, extra=()):
        output = StringIO()
        with redirect_stdout(output):
            code = cli.main([*self.arguments(action, state_root=state_root), *extra])
        return code, json.loads(output.getvalue())

    def assert_no_start_or_write(self):
        self.store.migrate.assert_not_called()
        self.store.register_trial.assert_not_called()
        self.store.enqueue.assert_not_called()
        self.store.set_control.assert_not_called()
        self.plan.assert_not_called()
        self.execute.assert_not_called()
        self.archive.assert_not_called()
        self.publisher.assert_not_called()

    def test_preflight_can_read_database_but_never_arm_or_collect(self):
        code, report = self.invoke("preflight")
        self.assertEqual(code, 0)
        self.assertTrue(report["readyToArm"])
        self.assertFalse(report["trialStarted"])
        self.assertFalse(report["productionChanged"])
        self.assertEqual(report["details"]["plannedJobs"], 144)
        self.assertEqual(report["details"]["plannedPausedJobs"], 36)
        self.store.db_now.assert_called_once()
        self.storage.assert_called_once_with(STATE_ROOT)
        self.assert_no_start_or_write()

    def test_unusable_state_volume_blocks_arm_and_runtime_before_any_trial_write(self):
        self.storage.side_effect = OSError("sensitive filesystem detail")
        for action in ("preflight", "arm", "run"):
            with self.subTest(action=action):
                code, report = self.invoke(action, extra=("--once",))
                self.assertEqual(code, 2)
                self.assertIn("state_volume_write_fsync_rename_lock_probe_failed", report["problems"])
                self.assertNotIn("sensitive filesystem", json.dumps(report))
                self.assert_no_start_or_write()
        self.assertEqual(self.storage.call_count, 3)

    def test_missing_database_connection_cannot_mutate_or_arm(self):
        del os.environ["BATCH_V3_DATABASE_URL"]
        code, report = self.invoke("arm")
        self.assertEqual(code, 2)
        self.assertIn("dedicated_postgresql_connection_required", report["problems"])
        self.store_class.assert_not_called()
        self.storage.assert_not_called()
        self.assert_no_start_or_write()

    def test_unreachable_database_cannot_mutate_or_arm(self):
        self.store.db_now.side_effect = ConnectionError("sensitive internal connection detail")
        code, report = self.invoke("arm")
        self.assertEqual(code, 2)
        self.assertNotIn("sensitive internal", json.dumps(report))
        self.assertFalse(report["readyToArm"])
        self.assert_no_start_or_write()

    def test_missing_or_non_durable_host_cannot_arm(self):
        for changes in (None, {"durableStorage": False}, {"supervisor": None},
                        {"stateRoot": "/some/other/volume"}, {"purpose": "production"}):
            if changes is None:
                self.deployment_path.unlink(missing_ok=True)
            else:
                self.deployment_path.write_text(json.dumps({**self.deployment, **changes}))
            with self.subTest(changes=changes):
                code, report = self.invoke("arm")
                self.assertEqual(code, 2)
                self.assertIn("dedicated_durable_host_and_storage_required", report["problems"])
                self.assert_no_start_or_write()

    def test_exact_and_nested_ephemeral_paths_cannot_arm(self):
        for root in ("/tmp", "/tmp/trial", "/var/tmp", "/var/tmp/trial", "/run", "/run/trial",
                     "/workspace/scratch", "/workspace/scratch/trial"):
            self.deployment_path.write_text(json.dumps({**self.deployment, "stateRoot": root}))
            with self.subTest(root=root):
                # Exercise the environment guard even on hosts that map a
                # temporary root through a symlink and reject it earlier.
                report = cli.preflight(Config.load(self.config_path), Path(root), REVISION,
                                       self.deployment_path, arming=True)
                self.assertFalse(report["readyToArm"])
                self.assertIn("transient_execution_environment_cannot_host_the_72_hour_trial", report["problems"])
                try:
                    code, report = self.invoke("arm", state_root=Path(root))
                except ValueError as exc:
                    self.assertIn("symlink", str(exc))
                    self.assertTrue(any(p.is_symlink() for p in (Path(root), *Path(root).parents)))
                else:
                    self.assertEqual(code, 2)
                    self.assertFalse(report["readyToArm"])
                self.assert_no_start_or_write()

    def test_github_actions_cannot_arm_even_with_a_durable_looking_path(self):
        os.environ["GITHUB_ACTIONS"] = "true"
        code, report = self.invoke("arm")
        self.assertEqual(code, 2)
        self.assertFalse(report["readyToArm"])
        self.assert_no_start_or_write()

    def test_missing_required_source_credentials_block_full_scope(self):
        self.config_path.write_text(json.dumps(cli.configuration(START.isoformat(), "all")))
        with patch.object(cli.importlib.util, "find_spec", return_value=None):
            code, report = self.invoke("arm")
        self.assertEqual(code, 2)
        self.assertIn("approved_naver_source_credentials_required", report["problems"])
        self.assertIn("approved_youtube_catalog_api_key_required", report["problems"])
        self.assertIn("public_browser_runtime_required", report["problems"])
        self.assert_no_start_or_write()

    def test_browser_python_package_alone_does_not_make_full_scope_ready(self):
        self.config_path.write_text(json.dumps(cli.configuration(START.isoformat(), "all")))
        credentials = {"ISEGYE_NAVER_CLIENT_ID": "synthetic-id", "ISEGYE_NAVER_CLIENT_SECRET": "synthetic-secret",
                       "ISEGYE_YOUTUBE_API_KEY": "synthetic-api-key", "PLAYWRIGHT_BROWSERS_PATH": "/opt/playwright"}
        with patch.dict(os.environ, credentials), patch.object(cli.importlib.util, "find_spec", return_value=object()), \
                patch("batch_v3.adapters.validate_browser_path", side_effect=ValueError("chromium_installation_required")):
            code, report = self.invoke("arm")
        self.assertEqual(code, 2)
        self.assertIn("installed_public_chromium_cache_required", report["problems"])
        self.assert_no_start_or_write()

    def test_full_scope_preflight_is_ready_when_its_explicit_dependencies_are_available(self):
        self.config_path.write_text(json.dumps(cli.configuration(START.isoformat(), "all")))
        credentials = {"ISEGYE_NAVER_CLIENT_ID": "synthetic-id", "ISEGYE_NAVER_CLIENT_SECRET": "synthetic-secret",
                       "ISEGYE_YOUTUBE_API_KEY": "synthetic-api-key", "PLAYWRIGHT_BROWSERS_PATH": "/opt/playwright"}
        with patch.dict(os.environ, credentials), patch.object(cli.importlib.util, "find_spec", return_value=object()), \
                patch("batch_v3.adapters.validate_browser_path", return_value="/opt/playwright") as browser:
            code, report = self.invoke("preflight")
        self.assertEqual(code, 0)
        self.assertTrue(report["readyToArm"])
        browser.assert_called_once_with("/opt/playwright")
        self.assert_no_start_or_write()

    def test_production_release_cannot_be_armed_as_an_isolated_adapter(self):
        self.document["batches"].append({"name": "production", "scope": "release", "cadence": "daily"})
        self.config_path.write_text(json.dumps(self.document))
        code, report = self.invoke("arm")
        self.assertEqual(code, 2)
        self.assertIn("production_release_adapter_not_qualified", report["problems"])
        self.assert_no_start_or_write()

    def test_past_t0_or_less_than_two_minute_lead_cannot_arm(self):
        for offset in (timedelta(hours=-1), timedelta(seconds=119), timedelta(minutes=2)):
            clock = START - offset
            with self.subTest(lead_seconds=offset.total_seconds()), patch.object(FixedClock, "now", return_value=clock):
                self.store.db_now.return_value = clock
                code, report = self.invoke("arm")
                self.assertEqual(code, 2)
                self.assertIn("declare_a_future_T0_at_least_two_minutes_before_activation", report["problems"])
                self.assert_no_start_or_write()

    def test_database_clock_cannot_already_be_past_declared_t0(self):
        self.store.db_now.return_value = START + timedelta(minutes=1)
        code, report = self.invoke("arm")
        self.assertEqual(code, 2)
        self.assertFalse(report["readyToArm"])
        self.assertIn("declare_a_future_T0_at_least_two_minutes_before_activation", report["problems"])
        self.assert_no_start_or_write()

    def test_clock_skew_blocks_activation_before_schema_migration(self):
        self.store.db_now.return_value = NOW + timedelta(seconds=2)
        code, report = self.invoke("arm")
        self.assertEqual(code, 2)
        self.assertIn("worker_database_clock_skew_exceeds_one_second", report["problems"])
        self.assert_no_start_or_write()

    def test_explicit_future_arm_preserves_fixed_window_and_does_not_run_workers(self):
        code, report = self.invoke("arm")
        self.assertEqual(code, 0)
        self.assertTrue(report["armed"])
        self.assertEqual(report["startAt"], START.isoformat())
        self.assertEqual(report["endAt"], (START + timedelta(hours=72)).isoformat())
        self.store.migrate.assert_called_once()
        self.plan.assert_called_once()
        sealed = self.plan.call_args.args[1]
        self.assertEqual(sealed.start_at, START)
        self.assertEqual(sealed.end_at - sealed.start_at, timedelta(hours=72))
        self.execute.assert_not_called()
        self.archive.assert_not_called()
        self.publisher.assert_not_called()

    def test_init_config_never_uses_first_success_or_overwrites_existing_window(self):
        self.config_path.unlink()
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(cli.main([*self.arguments("init-config"), "--start", START.isoformat(), "--scope", "melon"]), 0)
        self.assertFalse(json.loads(output.getvalue())["trialStarted"])
        original = self.config_path.read_bytes()
        with redirect_stdout(StringIO()), patch("sys.stderr", StringIO()), self.assertRaises(SystemExit):
            cli.main([*self.arguments("init-config"), "--start", (START + timedelta(days=1)).isoformat()])
        self.assertEqual(self.config_path.read_bytes(), original)
        self.assertEqual(Config.load(self.config_path).start_at, START)
        self.store_class.assert_not_called()
        self.assert_no_start_or_write()

    def test_report_from_scratch_is_read_only_and_does_not_require_source_credentials(self):
        os.environ["GITHUB_ACTIONS"] = "true"
        self.config_path.write_text(json.dumps(cli.configuration(START.isoformat(), "all")))
        self.deployment_path.unlink()
        code, result = self.invoke("report", state_root=self.directory / "report-only")
        self.assertEqual(code, 0)
        self.assertFalse(result["readyForCutover"])
        self.report.assert_called_once()
        self.store.db_now.assert_not_called()
        self.storage.assert_not_called()
        self.assert_no_start_or_write()

    def test_source_probe_is_separate_from_arming(self):
        del os.environ["BATCH_V3_DATABASE_URL"]
        self.config_path.unlink()
        with patch.object(cli, "source_probe", return_value={"status": "complete", "trialStarted": False}) as probe:
            code, result = self.invoke("probe", state_root=self.directory / "probe")
        self.assertEqual(code, 0)
        self.assertFalse(result["trialStarted"])
        probe.assert_called_once()
        self.store_class.assert_not_called()
        self.assert_no_start_or_write()

    def test_runtime_cannot_bypass_host_guard_after_a_trial_was_armed_elsewhere(self):
        for changes in ({"GITHUB_ACTIONS": "true"}, {}):
            self.deployment_path.unlink(missing_ok=True)
            with self.subTest(environment=changes), patch.dict(os.environ, changes), patch.object(cli, "atomic_write") as write:
                code, report = self.invoke("run", extra=("--once",))
                self.assertEqual(code, 2)
                self.assertEqual(report["state"], "runtime_host_not_ready")
                write.assert_not_called()
                self.assert_no_start_or_write()

    def test_ready_runtime_executes_without_rearming_or_resetting_t0(self):
        with patch.object(cli, "atomic_write") as write:
            code, report = self.invoke("run", extra=("--once",))
        self.assertEqual(code, 0)
        self.assertEqual(report["state"], "no_work")
        self.execute.assert_called_once()
        self.storage.assert_called_once_with(STATE_ROOT)
        self.store.migrate.assert_not_called()
        self.plan.assert_not_called()
        self.assertEqual(self.execute.call_args.args[1].start_at, START)
        self.assertEqual(write.call_count, 2)
        self.assertEqual(json.loads(write.call_args_list[0].args[1])["reconciliation"], {"resolved": 0, "errors": []})

    def test_runtime_persists_reconciliation_diagnostics_alongside_the_report(self):
        diagnostic = {"resolved": 1, "errors": [{"jobId": "synthetic-job", "type": "PublicationCorrupt"}]}
        self.execute.return_value = {"state": "no_work", "reconciliation": diagnostic}
        with patch.object(cli, "atomic_write") as write:
            code, _ = self.invoke("run", extra=("--once",))
        self.assertEqual(code, 0)
        persisted = json.loads(write.call_args_list[0].args[1])
        self.assertEqual(persisted["reconciliation"], diagnostic)
        self.assertFalse(persisted["readyForCutover"])
        self.plan.assert_not_called()
        self.store.migrate.assert_not_called()

    def test_pause_and_resume_do_not_clear_a_terminal_stop(self):
        class ControlStore:
            set_control = RealStore.set_control
            def __init__(self):
                self.row = {"paused": False, "stop_requested": False}
                self.mutations = []
            @contextmanager
            def _tx(self):
                yield self
            def _trial(self, *args, **kwargs):
                return self.row.copy()
            def trial(self, *args, **kwargs):
                return self.row.copy()
            def execute(self, query, params):
                if "UPDATE batch_v3.trials" not in query:
                    raise AssertionError("unexpected database command")
                self.mutations.append(params)
                self.row.update(paused=params[0], stop_requested=params[1])
                return self
            def fetchone(self):
                return self.row.copy()
            def _event(self, *args, **kwargs):
                pass
        control = ControlStore()
        self.store_class.return_value = control
        self.assertEqual(self.invoke("stop")[0], 0)
        self.assertTrue(control.row["stop_requested"])
        original_mutations = len(control.mutations)
        for action in ("pause", "resume"):
            try:
                self.invoke(action)
            except IntentConflict:
                pass  # The store deliberately refuses clearing a terminal stop.
            self.assertTrue(control.row["stop_requested"])
        self.assertEqual(len(control.mutations), original_mutations)
        self.plan.assert_not_called()
        self.execute.assert_not_called()


class StorageProbeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "existing.json").write_bytes(b"existing trial evidence")
        old_probe = self.root / ".batch-v3-probe-previous"
        old_probe.mkdir()
        (old_probe / "pending.bin").write_bytes(b"preserve interrupted evidence")

    def assert_existing_unchanged(self):
        self.assertEqual((self.root / "existing.json").read_bytes(), b"existing trial evidence")
        self.assertEqual((self.root / ".batch-v3-probe-previous/pending.bin").read_bytes(),
                         b"preserve interrupted evidence")
        self.assertEqual({p.name for p in self.root.iterdir()}, {"existing.json", ".batch-v3-probe-previous"})

    def test_real_filesystem_probe_and_bounded_child_clean_only_their_own_files(self):
        self.assertEqual(cli._storage_probe_filesystem(self.root), cli.STORAGE_PROBE_CHECKS)
        self.assert_existing_unchanged()
        self.assertEqual(cli.storage_probe(self.root), cli.STORAGE_PROBE_CHECKS)
        self.assert_existing_unchanged()

    def test_file_fsync_failure_is_not_reported_ready_and_owned_files_are_cleaned(self):
        real_fsync = os.fsync
        def fail_file_fsync(fd):
            if stat.S_ISREG(os.fstat(fd).st_mode):
                raise OSError("simulated volume cannot sync files")
            real_fsync(fd)
        with patch.object(cli.os, "fsync", side_effect=fail_file_fsync), self.assertRaises(OSError):
            cli._storage_probe_filesystem(self.root)
        self.assert_existing_unchanged()

    def test_directory_fsync_failure_is_not_reported_ready(self):
        with patch.object(cli.os, "fsync", side_effect=OSError("directory fsync unavailable")), self.assertRaises(OSError):
            cli._storage_probe_filesystem(self.root)
        self.assert_existing_unchanged()

    def test_unwritable_root_is_rejected_without_creating_any_probe(self):
        with patch.object(cli.os, "mkdir", side_effect=PermissionError("read-only volume")), self.assertRaises(PermissionError):
            cli._storage_probe_filesystem(self.root)
        self.assert_existing_unchanged()

    def test_atomic_rename_failure_is_not_reported_ready_and_owned_files_are_cleaned(self):
        with patch.object(cli.os, "replace", side_effect=OSError("atomic rename unavailable")), self.assertRaises(OSError):
            cli._storage_probe_filesystem(self.root)
        self.assert_existing_unchanged()

    def test_volume_without_lock_exclusion_is_not_reported_ready(self):
        with patch.object(cli.fcntl, "flock", return_value=None), self.assertRaisesRegex(ValueError, "lock_exclusion"):
            cli._storage_probe_filesystem(self.root)
        self.assert_existing_unchanged()

    def test_symlink_missing_or_production_root_is_rejected_without_creating_directories(self):
        linked = self.root / "linked"
        linked.symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "symlink"):
            cli._storage_probe_filesystem(linked)
        linked.unlink()
        with self.assertRaises(FileNotFoundError):
            cli._storage_probe_filesystem(self.root / "missing-volume")
        with self.assertRaisesRegex(ValueError, "production"):
            cli._storage_probe_filesystem("/web/production")
        self.assert_existing_unchanged()

    def test_probe_name_collision_cannot_remove_a_preexisting_directory(self):
        collision = self.root / (".batch-v3-probe-" + "00" * 16)
        collision.mkdir()
        evidence = collision / "current.bin"
        evidence.write_bytes(b"not owned by the new probe")
        with patch.object(cli.os, "urandom", return_value=b"\0" * 16), self.assertRaises(FileExistsError):
            cli._storage_probe_filesystem(self.root)
        self.assertEqual(evidence.read_bytes(), b"not owned by the new probe")

    def test_probe_deadline_kills_child_and_does_not_inherit_service_credentials(self):
        process = Mock()
        process.communicate.side_effect = subprocess.TimeoutExpired("storage probe", 0.01)
        process.wait.side_effect = subprocess.TimeoutExpired("kernel blocked", 1)
        with patch.dict(os.environ, {"BATCH_V3_DATABASE_URL": "synthetic-private", "ISEGYE_SFTP_PASSWORD": "synthetic-private"}), \
                patch.object(cli.subprocess, "Popen", return_value=process) as spawn, self.assertRaises(TimeoutError):
            cli.storage_probe(self.root, timeout_seconds=0.01)
        process.kill.assert_called_once()
        process.wait.assert_called_once_with(timeout=1)
        process.stdout.close.assert_called_once()
        self.assertNotIn("BATCH_V3_DATABASE_URL", spawn.call_args.kwargs["env"])
        self.assertNotIn("ISEGYE_SFTP_PASSWORD", spawn.call_args.kwargs["env"])
        self.assert_existing_unchanged()


class DeploymentIsolationTests(unittest.TestCase):
    def test_compose_has_durable_volumes_without_production_ports_paths_or_credentials(self):
        import yaml
        doc = yaml.safe_load((ROOT / "deploy/batch-v3/compose.yml").read_text())
        database, worker = doc["services"]["database"], doc["services"]["worker"]
        self.assertNotIn("ports", database)
        self.assertNotIn("ports", worker)
        self.assertTrue(worker["read_only"])
        self.assertIn("ALL", worker["cap_drop"])
        self.assertIn("database:/var/lib/postgresql/data", database["volumes"])
        self.assertIn("state:/var/lib/isegye-batch-v3", worker["volumes"])
        self.assertFalse(any(key in worker["environment"] for key in
                             ("ISEGYE_SFTP_PASSWORD", "GH_TOKEN", "GITHUB_TOKEN", "PRODUCTION_ENABLED")))
        self.assertFalse(any("/web" in mount or "/var/www" in mount for mount in worker["volumes"]))

    def test_ci_validates_protocol_without_arming_or_production_secrets(self):
        import yaml
        doc = yaml.safe_load((ROOT / ".github/workflows/batch-v3-validate.yml").read_text())
        self.assertEqual(doc["permissions"], {"contents": "read"})
        protocol = doc["jobs"]["protocol"]
        self.assertNotIn("environment", protocol)
        commands = "\n".join(step.get("run", "") for step in protocol["steps"])
        self.assertIn("unittest discover", commands)
        self.assertIn("docker compose", commands)
        self.assertIn("config --quiet", commands)
        self.assertNotIn("batch_v3 arm", commands)
        self.assertNotIn("batch_v3 run", commands)
        self.assertNotIn("secrets.", json.dumps(doc))
        self.assertIn("'live72HourTrialStarted':False", commands)


if __name__ == "__main__":
    unittest.main()
