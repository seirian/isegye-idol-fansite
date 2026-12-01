"""Operator entry point. Arming requires a declared durable deployment, never CI scratch."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import argparse
import fcntl
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
import time

from .archive import Archive, atomic_write
from .config import Config, canonical, example, runtime_digest, safe_root, stamp
from .publisher import FsPublisher
from .report import build_report
from .scheduler import install_plan, slots
from .store import Store, TrialNotReady
from .worker import execute_one, reconcile_publications

ROOT = Path(__file__).resolve().parents[2]
UTC = timezone.utc
STORAGE_PROBE_CHECKS = {"writeFsync": True, "atomicRename": True, "directoryFsync": True,
                        "lockExclusion": True, "readbackVerified": True}


def _storage_probe_filesystem(state_root):
    """Exercise only a new exclusive directory, never existing state artifacts."""
    root = safe_root(state_root)
    # Walk with openat/O_NOFOLLOW so replacing a parent with a symlink cannot
    # redirect the probe after path validation. The volume must already exist.
    root_fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    probe_fd, probe_name, owned = None, None, {}
    try:
        for part in root.parts[1:]:
            next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
            os.close(root_fd)
            root_fd = next_fd
        name = ".batch-v3-probe-" + os.urandom(16).hex()
        os.mkdir(name, mode=0o700, dir_fd=root_fd)
        probe_name = name  # Set only after our exclusive mkdir succeeds.
        probe_fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=root_fd)
        probe_identity = os.fstat(probe_fd)
        os.fsync(root_fd)

        def write_owned(name, payload):
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=probe_fd)
            owned[name] = os.fstat(fd)
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())

        payload = b"isegye-batch-v3-storage-probe\n" + os.urandom(32)
        write_owned("current.bin", b"previous-probe-value")
        write_owned("pending.bin", payload)
        os.replace("pending.bin", "current.bin", src_dir_fd=probe_fd, dst_dir_fd=probe_fd)
        owned["current.bin"] = owned.pop("pending.bin")
        os.fsync(probe_fd)
        fd = os.open("current.bin", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=probe_fd)
        with os.fdopen(fd, "rb") as handle:
            if handle.read(len(payload) + 1) != payload:
                raise ValueError("storage_probe_readback_mismatch")

        write_owned("probe.lock", b"")
        first = os.open("probe.lock", os.O_RDWR | os.O_NOFOLLOW, dir_fd=probe_fd)
        try:
            second = os.open("probe.lock", os.O_RDWR | os.O_NOFOLLOW, dir_fd=probe_fd)
            try:
                fcntl.flock(first, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    raise ValueError("storage_probe_lock_exclusion_unavailable")
                fcntl.flock(first, fcntl.LOCK_UN)
                fcntl.flock(second, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(second, fcntl.LOCK_UN)
            finally:
                os.close(second)
        finally:
            os.close(first)
        return dict(STORAGE_PROBE_CHECKS)
    finally:
        try:
            if probe_fd is not None:
                try:
                    for name, identity in owned.items():
                        try:
                            current = os.stat(name, dir_fd=probe_fd, follow_symlinks=False)
                        except FileNotFoundError:
                            continue
                        if (current.st_dev, current.st_ino) == (identity.st_dev, identity.st_ino):
                            os.unlink(name, dir_fd=probe_fd)
                finally:
                    os.close(probe_fd)
                current = os.stat(probe_name, dir_fd=root_fd, follow_symlinks=False)
                if (current.st_dev, current.st_ino) == (probe_identity.st_dev, probe_identity.st_ino):
                    # Never recursively remove unexpected files or another probe.
                    os.rmdir(probe_name, dir_fd=root_fd)
                    os.fsync(root_fd)
        finally:
            os.close(root_fd)


def storage_probe(state_root, *, timeout_seconds=5):
    """Bound readiness I/O in a credential-free child; it cannot register a trial.

    A killed or externally interrupted probe can leave its unique directory.
    Later probes never remove such preexisting evidence or retry its operations.
    """
    if not 0 < timeout_seconds <= 10:
        raise ValueError("invalid_storage_probe_timeout")
    command = [sys.executable, "-c",
               "import json,sys; from batch_v3.cli import _storage_probe_filesystem; "
               "print(json.dumps(_storage_probe_filesystem(sys.argv[1])))", str(state_root)]
    env = {"PATH": os.defpath, "PYTHONPATH": str(ROOT / "scripts"),
           "PYTHONNOUSERSITE": "1", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8"}
    process = subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, close_fds=True)
    try:
        output, _ = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        process.kill()
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass  # A kernel-blocked write cannot delay or authorize activation.
        if process.stdout:
            process.stdout.close()
        raise TimeoutError("state_storage_probe_deadline") from None
    if process.returncode or len(output) > 4096:
        raise ValueError("state_storage_probe_failed")
    result = json.loads(output)
    if result != STORAGE_PROBE_CHECKS:
        raise ValueError("invalid_storage_probe_result")
    return result


def configuration(start, scope):
    value = example(start)
    if scope == "all":
        value["batches"] += [
            {"name": "albums", "scope": "registered", "cadence": "hourly", "night_pause": True,
             "grace_seconds": 600},
            {"name": "schedule", "scope": "approved", "cadence": "two_hourly", "minute": 5,
             "deadline_seconds": 6600},
            {"name": "music", "scope": "official", "cadence": "daily", "hour": 6, "deadline_seconds": 7200},
            {"name": "catalog", "scope": "channels", "cadence": "daily", "hour": 7, "minute": 15,
             "deadline_seconds": 7200},
            {"name": "playground", "scope": "bank", "cadence": "daily", "hour": 8, "deadline_seconds": 7200},
            {"name": "history", "scope": "weekly", "cadence": "weekly", "hour": 0, "weekday": 6,
             "deadline_seconds": 7200},
        ]
    value["initialStatePolicy"] = "explicit_empty_trial_state_then_prior_verified_v3_state"
    return value


def preflight(config, state_root, code_revision, deployment_path, *, arming=False):
    problems, details, database_now = [], {}, None
    if not re.fullmatch(r"[0-9a-f]{40}", code_revision or ""):
        problems.append("pinned_code_revision_required")
    if not os.environ.get("BATCH_V3_DATABASE_URL"):
        problems.append("dedicated_postgresql_connection_required")
    else:
        try:
            store = Store(os.environ["BATCH_V3_DATABASE_URL"])
            database_now = store.db_now()
            details["databaseClock"] = database_now.isoformat()
            if abs((database_now - datetime.now(UTC)).total_seconds()) > 1:
                problems.append("worker_database_clock_skew_exceeds_one_second")
        except Exception as exc:
            problems.append("postgresql_unavailable:" + type(exc).__name__)
    transient_roots = (Path("/tmp"), Path("/var/tmp"), Path("/run"), Path("/workspace/scratch"))
    if (os.environ.get("GITHUB_ACTIONS") == "true" or any(state_root == p or state_root.is_relative_to(p) for p in transient_roots)):
        problems.append("transient_execution_environment_cannot_host_the_72_hour_trial")
    deployment = None
    try:
        path = Path(deployment_path)
        if path.is_symlink() or path.stat().st_size > 16000:
            raise ValueError("invalid_deployment_attestation")
        deployment = json.loads(path.read_text())
        if (deployment.get("purpose") != "isegye-batch-v3-shadow"
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{2,100}", deployment.get("hostId", ""))
                or deployment.get("durableStorage") is not True
                or deployment.get("supervisor") not in ("systemd", "docker-compose", "managed-worker")
                or deployment.get("stateRoot") != str(state_root)):
            raise ValueError("durable_host_not_declared")
        details["host"] = {key: deployment[key] for key in ("hostId", "supervisor", "stateRoot")}
        details["hostEvidence"] = "operator_deployment_attestation_not_a_high_availability_certificate"
    except (OSError, ValueError, TypeError):
        problems.append("dedicated_durable_host_and_storage_required")
    names = {spec.name for spec in config.batches}
    if names & {"schedule", "history", "playground"}:
        if importlib.util.find_spec("playwright") is None:
            problems.append("public_browser_runtime_required")
        try:
            from .adapters import validate_browser_path
            validate_browser_path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""))
        except (OSError, ValueError, TypeError):
            problems.append("installed_public_chromium_cache_required")
    if names & {"schedule", "history", "playground"}:
        if not all(os.environ.get(k) for k in ("ISEGYE_NAVER_CLIENT_ID", "ISEGYE_NAVER_CLIENT_SECRET")):
            problems.append("approved_naver_source_credentials_required")
    if "catalog" in names and not os.environ.get("ISEGYE_YOUTUBE_API_KEY"):
        problems.append("approved_youtube_catalog_api_key_required")
    if "production" in names:
        problems.append("production_release_adapter_not_qualified")
    authority_now = max(datetime.now(UTC), database_now or datetime.now(UTC))
    if arming and config.start_at <= authority_now + timedelta(minutes=2):
        problems.append("declare_a_future_T0_at_least_two_minutes_before_activation")
    details["runtimeSha256"] = runtime_digest(ROOT)
    details["configSha256"] = config.sha256
    plan = list(slots(config))
    details["plannedJobs"] = len(plan)
    details["plannedPausedJobs"] = sum(x["policy_paused"] for x in plan)
    if not any(not row["policy_paused"] for row in plan):
        problems.append("no_eligible_jobs")
    if not problems:
        try:
            details["storageProbe"] = storage_probe(state_root)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            problems.append("state_volume_write_fsync_rename_lock_probe_failed")
            details["storageProbe"] = {"passed": False, "errorType": type(exc).__name__}
    return {"schemaVersion": 3, "checkedAt": datetime.now(UTC).isoformat(),
            "readyToArm": not problems, "problems": problems, "details": details,
            "trialStarted": False, "productionChanged": False}


def source_probe(state_root):
    """Two bounded live reads; never registers or starts a trial."""
    from album_hourly import allowed
    now = datetime.now(UTC)
    if not allowed(now):
        return {"status": "scheduled_night_pause", "trialStarted": False, "checkedAt": now.isoformat()}
    due = now.replace(minute=0, second=0, microsecond=0)
    results = {}
    for kind in ("melon_top100", "melon_hot100"):
        request = {"namespace": "trial-preflight", "job": {"batch": "melon", "scope": kind, "due_at": due.isoformat()},
                   "archive_root": str(state_root / "archive"), "repo_root": str(ROOT), "timeout_seconds": 40,
                   "expected_parent_pid": os.getpid()}
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONPATH": str(ROOT / "scripts"), "LANG": "C.UTF-8"}
        process = subprocess.Popen([sys.executable, "-m", "batch_v3.worker", "--collect"], cwd=ROOT,
                                   env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            out, _ = process.communicate(canonical(request), timeout=45)
            if process.returncode or len(out) > 262144:
                raise ValueError("invalid_probe_result")
            results[kind] = json.loads(out)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            results[kind] = {"ok": False, "reason": "probe_deadline"}
        except Exception as exc:
            results[kind] = {"ok": False, "reason": "probe_failed", "type": type(exc).__name__}
    report = {"status": "complete" if all(x.get("ok") for x in results.values()) else "incomplete",
              "checkedAt": datetime.now(UTC).isoformat(), "sourceSlot": due.isoformat(),
              "runtimeSha256": runtime_digest(ROOT), "trialStarted": False,
              "networkPolicy": {"mode": "direct_dns_resolved_https", "proxyEnvironmentUsed": False,
                                "proxyVariablesPresent": [key for key in (
                                    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
                                    if os.environ.get(key)]},
              "productionChanged": False, "charts": results}
    atomic_write(state_root / "source-preflight.json", canonical(report) + b"\n")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("init-config", "preflight", "probe", "arm", "run", "report", "pause", "resume", "stop"))
    parser.add_argument("--config", default=os.environ.get("BATCH_V3_CONFIG", "deploy/batch-v3/trial.json"))
    parser.add_argument("--state-root", default=os.environ.get("BATCH_V3_STATE_ROOT", "/var/lib/isegye-batch-v3"))
    parser.add_argument("--deployment", default=os.environ.get("BATCH_V3_DEPLOYMENT", "deploy/batch-v3/deployment.json"))
    parser.add_argument("--code-revision", default=os.environ.get("BATCH_V3_CODE_REVISION", ""))
    parser.add_argument("--start")
    parser.add_argument("--scope", choices=("melon", "all"), default="all")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--reason", default="operator_requested")
    args = parser.parse_args(argv)
    if args.action == "init-config":
        if not args.start or Path(args.config).exists():
            parser.error("Provide a future --start; configuration files are never overwritten")
        value = configuration(args.start, args.scope)
        Config.from_dict(value)
        atomic_write(Path(args.config), canonical(value) + b"\n")
        print(json.dumps({"config": args.config, "startAt": value["startAt"], "endAt": value["endAt"], "trialStarted": False}))
        return 0
    state_root = safe_root(args.state_root)
    if args.action == "probe":
        result = source_probe(state_root)
        print(canonical(result).decode())
        return 0 if result["status"] in ("complete", "scheduled_night_pause") else 1
    config = Config.load(args.config)
    if args.action in ("preflight", "arm"):
        result = preflight(config, state_root, args.code_revision, args.deployment, arming=args.action == "arm")
        if not result["readyToArm"] or args.action == "preflight":
            print(canonical(result).decode())
            return 0 if result["readyToArm"] else 2
    if not os.environ.get("BATCH_V3_DATABASE_URL"):
        parser.error("BATCH_V3_DATABASE_URL must be supplied securely by the selected runtime")
    store = Store(os.environ["BATCH_V3_DATABASE_URL"])
    if args.action == "arm":
        store.migrate()
        result = install_plan(store, config, args.code_revision, runtime_digest(ROOT))
        print(canonical({"armed": True, "startAt": config.start_at, "endAt": config.end_at,
                         "namespace": config.namespace, "plan": result, "productionChanged": False}).decode())
        return 0
    if args.action in ("pause", "resume", "stop"):
        control = {"paused": args.action != "resume", "reason": args.reason}
        if args.action == "stop":
            control["stop_requested"] = True
        result = store.set_control(config.namespace, **control)
        print(canonical({"namespace": config.namespace, "paused": result["paused"],
                         "stopRequested": result["stop_requested"]}).decode())
        return 0
    if args.action == "report":
        report = build_report(store, config)
        print(canonical(report).decode())
        return 0
    readiness = preflight(config, state_root, args.code_revision, args.deployment)
    if not readiness["readyToArm"]:
        print(canonical({**readiness, "state": "runtime_host_not_ready"}).decode())
        return 2
    archive = Archive(state_root / "archive")
    publisher = FsPublisher(state_root / "published")
    owner = "worker-" + str(os.getpid()) + "-" + os.urandom(8).hex()
    while True:
        try:
            outcome = execute_one(store, config, archive, publisher, ROOT, args.code_revision, owner=owner)
            report = build_report(store, config)
            report["reconciliation"] = outcome.get("reconciliation", {"resolved": 0, "errors": []})
            atomic_write(state_root / "report.json", canonical(report) + b"\n")
            atomic_write(state_root / (owner + ".heartbeat.json"), canonical({
                "checkedAt": datetime.now(UTC), "namespace": config.namespace,
                "state": outcome["state"], "codeRevision": args.code_revision}) + b"\n")
            print(canonical({"namespace": config.namespace, **outcome}).decode(), flush=True)
            if args.once:
                return 0
            if report["summary"]["evaluation_finished"]:
                # Keep the supervised service idle, preserving final evidence;
                # a restart must never create another evaluation window.
                time.sleep(60)
                continue
        except TrialNotReady as exc:
            print(canonical({"namespace": config.namespace, "state": "waiting_or_held", "reason": str(exc)}).decode(), flush=True)
            if args.once:
                return 2
        except Exception as exc:
            print(canonical({"namespace": config.namespace, "state": "inspection_failed", "type": type(exc).__name__}).decode(), flush=True)
            if args.once:
                return 2
        time.sleep(5)


if __name__ == "__main__":
    raise SystemExit(main())
