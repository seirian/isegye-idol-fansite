"""Bounded worker supervision. Collectors have no DB or production credentials."""
from datetime import datetime, timezone
from pathlib import Path
import contextlib
import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import uuid

from .archive import Archive
from .config import canonical, runtime_digest, stamp
from .melon import CaptureError, fetch_chart, validate_chart
from .store import StaleLease, TrialNotReady


def parent_death_guard(expected_parent_pid):
    """Linux supervisor contract; no orphan source collector after parent loss."""
    import ctypes
    if sys.platform != "linux" or type(expected_parent_pid) is not int:
        raise ValueError("A supervised Linux collector is required")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(1, signal.SIGTERM, 0, 0, 0) != 0 or os.getppid() != expected_parent_pid:
        raise RuntimeError("Collector parent no longer owns this process")


def _collect(request):
    """Subprocess boundary: bounded source reads and immutable archive writes only."""
    from .adapters import run_adapter
    namespace, job = request["namespace"], request["job"]
    due = stamp(job["due_at"])
    archive = Archive(request["archive_root"])
    references = {}
    try:
        if job["batch"] == "melon":
            raw, timings = fetch_chart(job["scope"])
            references["raw"] = archive.put(namespace, "melon", job["scope"], due, raw, kind="raw")
            references["raw"]["source_clock_verified"] = False
            payload = validate_chart(job["scope"], due, raw)
            content = canonical(payload)
            evidence = {"source_at": due.isoformat(), "independent_source": True,
                        "source_kind": job["scope"], "rows": 100, "timings": timings, **references}
        else:
            charts = None
            if job["batch"] == "albums":
                charts = []
                for kind in ("melon_top100", "melon_hot100"):
                    refs = archive.find(namespace, "melon", kind, due)
                    if refs:
                        charts.append(json.loads(archive.read(refs[-1])))
            credentials = {key: os.environ[key] for key in (
                "ISEGYE_NAVER_CLIENT_ID", "ISEGYE_NAVER_CLIENT_SECRET", "ISEGYE_YOUTUBE_API_KEY")
                if os.environ.get(key)}
            prior_state = None
            if request.get("prior_reference"):
                prior_payload = json.loads(archive.read(request["prior_reference"]))
                prior_state = prior_payload.get("data", {}).get("state")
            result = run_adapter(job["batch"], Path(request["repo_root"]), due,
                                 timeout_seconds=request["timeout_seconds"],
                                 captured_charts=charts, source_credentials=credentials,
                                 prior_state=prior_state, initialize_state=request.get("initialize_state", False),
                                 browser_path=request.get("browser_path"))
            content = result.payload
            evidence = {"source_at": result.source_at.isoformat() if result.source_at else None,
                        "independent_source": job["batch"] != "albums", "adapter": dict(result.evidence),
                        "errors": list(result.errors), "outcome": result.outcome}
            if not result.completeness:
                reference = archive.put(namespace, job["batch"], job["scope"], due, content, kind="incomplete")
                return {"ok": False, "reason": "adapter_" + result.outcome,
                        "retryable": result.outcome in ("failed", "timed_out", "incomplete"),
                        "detail": {"evidence": evidence, "archive": reference}}
            if result.source_at is None:
                raise CaptureError("missing_source_clock")
        reference = archive.put(namespace, job["batch"], job["scope"], due, content, kind="validated")
        return {"ok": True, "reference": reference, "sha256": reference["sha256"],
                "verified": True, "evidence": evidence}
    except CaptureError as exc:
        return {"ok": False, "reason": exc.reason, "retryable": exc.retryable,
                "detail": {**exc.detail, **references}}
    except Exception as exc:
        return {"ok": False, "reason": "collector_exception", "retryable": False,
                "detail": {"type": type(exc).__name__, **references}}


def _terminate(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=3)


def supervised_collect(store, lease, archive_root, repo_root, *, max_seconds=480):
    """Network/collector I/O never holds a database transaction open."""
    remaining = (lease.job["deadline_at"] - store.db_now()).total_seconds()
    budget = min(max_seconds, int(remaining) - 3)
    if budget < 1:
        raise CaptureError("source_deadline_elapsed")
    # No inherited SFTP, GitHub, account or database secrets in collection children.
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONUNBUFFERED": "1",
           "PYTHONPATH": str(Path(repo_root) / "scripts"), "LANG": "C.UTF-8"}
    for key in ("ISEGYE_NAVER_CLIENT_ID", "ISEGYE_NAVER_CLIENT_SECRET", "ISEGYE_YOUTUBE_API_KEY"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    request = {"namespace": lease.job["namespace"], "job": {
        "batch": lease.job["batch"], "scope": lease.job["scope"],
        "due_at": lease.job["due_at"].isoformat()}, "archive_root": str(archive_root),
        "repo_root": str(repo_root), "timeout_seconds": max(1, budget - 5),
        "expected_parent_pid": os.getpid(), "browser_path": os.environ.get("PLAYWRIGHT_BROWSERS_PATH")}
    if lease.job["batch"] in ("albums", "playground"):
        prior = [j for j in store.jobs(lease.job["namespace"])
                 if j["batch"] == lease.job["batch"] and j["scope"] == lease.job["scope"]
                 and j["due_at"] < lease.job["due_at"]
                 and j.get("checkpoints", {}).get("validated", {}).get("evidence", {}).get("archive")]
        previous = max(prior, key=lambda j: j["due_at"], default=None)
        request["prior_reference"] = (previous["checkpoints"]["validated"]["evidence"]["archive"]
                                      if previous else None)
        request["initialize_state"] = previous is None
    output = tempfile.TemporaryFile()
    process = subprocess.Popen([sys.executable, "-m", "batch_v3.worker", "--collect"],
                               cwd=repo_root, env=env, stdin=subprocess.PIPE,
                               stdout=output, stderr=subprocess.DEVNULL, start_new_session=True)
    started, heartbeat_at = time.monotonic(), time.monotonic()
    try:
        process.stdin.write(canonical(request))
        process.stdin.close()
        process.stdin = None
        while process.poll() is None:
            if time.monotonic() - started >= budget:
                raise CaptureError("worker_deadline", retryable=True)
            if time.monotonic() - heartbeat_at >= 20:
                store.heartbeat(lease)
                heartbeat_at = time.monotonic()
            time.sleep(0.2)
        output.seek(0)
        stdout = output.read(262145)
        if process.returncode != 0 or not 0 < len(stdout) <= 262144:
            raise CaptureError("collector_process_failed", detail={"exit_code": process.returncode})
        result = json.loads(stdout)
        if not isinstance(result, dict) or type(result.get("ok")) is not bool:
            raise CaptureError("invalid_collector_receipt")
        return result
    finally:
        _terminate(process)
        output.close()


def reconcile_publications(store, publisher, namespace):
    resolved, errors, error_count = 0, [], 0
    for job in store.jobs(namespace):
        if job["state"] != "publication_unknown":
            continue
        try:
            command = job["checkpoints"].get("publishing", {}).get("evidence", {})
            if not all(command.get(key) for key in ("command_id", "sha256", "target")):
                raise ValueError("Missing publication intent")
            receipt = publisher.reconcile(namespace, command["target"], command["command_id"], command["sha256"])
            if receipt:
                store.resolve_publication_unknown(job["job_id"], command["command_id"], receipt)
                resolved += 1
        except Exception as exc:
            # One damaged target must not stop unrelated source captures. Keep
            # the original unknown outcome and a durable, bounded diagnostic.
            error_type = type(exc).__name__
            store.record_reconciliation_failure(job["job_id"], error_type=error_type)
            error_count += 1
            if len(errors) < 50:
                errors.append({"jobId": job["job_id"], "type": error_type})
    return {"resolved": resolved, "errors": errors, "errorCount": error_count}


def execute_one(store, config, archive, publisher, repo_root, code_revision, *, owner=None,
                collector=supervised_collect):
    trial = store.trial(config.namespace)
    if {key: value for key, value in trial["config"].items() if key != "runtimeSha256"} != config.document:
        raise TrialNotReady("Configuration differs from the sealed trial plan")
    if trial["config"].get("runtimeSha256") != runtime_digest(repo_root):
        raise TrialNotReady("Running code differs from the sealed trial release")
    store.reconcile(config.namespace)
    reconciliation = reconcile_publications(store, publisher, config.namespace)
    def outcome(value):
        return {**value, "reconciliation": reconciliation}
    if trial["stop_requested"]:
        return outcome({"state": "stopped"})
    if trial["paused"]:
        return outcome({"state": "paused"})
    now = store.db_now()
    if now < trial["start_at"]:
        return outcome({"state": "planned_wait"})
    if now >= trial["end_at"]:
        return outcome({"state": "window_finished"})
    lease = store.claim(config.namespace, owner or "worker-" + uuid.uuid4().hex,
                        code_revision=code_revision)
    if not lease:
        return outcome({"state": "idle"})
    publishing = False
    try:
        store.checkpoint(lease, "fetching", {"batch": lease.job["batch"], "scope": lease.job["scope"]})
        result = collector(store, lease, archive.root, repo_root)
        store.assert_lease(lease)
        if not result["ok"]:
            job = store.fail(lease, result["reason"], retryable=result.get("retryable", False),
                             detail=result.get("detail", {}))
            return outcome({"state": job["state"], "job_id": lease.job_id, "reason": result["reason"]})
        payload = archive.read(result["reference"])
        prefix = "/".join((config.namespace, lease.job["batch"], lease.job["scope"],
                           stamp(lease.job["due_at"]).strftime("%Y%m%dT%H%M%SZ"))) + "/validated-"
        if not result["reference"]["path"].startswith(prefix):
            raise CaptureError("candidate_scope_mismatch")
        if hashlib.sha256(payload).hexdigest() != result["sha256"] or result.get("verified") is not True:
            raise CaptureError("candidate_evidence_mismatch")
        evidence = {"sha256": result["sha256"], "archive": result["reference"],
                    "source": result["evidence"]}
        store.checkpoint(lease, "captured", evidence)
        store.checkpoint(lease, "validated", {**evidence, "verified": True})
        target = lease.job["batch"] + "--" + lease.job["scope"]
        previous = publisher.current(config.namespace, target)
        command = {"namespace": config.namespace, "target": target,
                   "command_id": hashlib.sha256((config.namespace + "|" + lease.job_id + "|" + result["sha256"]).encode()).hexdigest(),
                   "sha256": result["sha256"], "source_at": result["evidence"]["source_at"],
                   "expected_current_sha256": previous["sha256"] if previous else None,
                   "fence_token": lease.fence_token}
        store.checkpoint(lease, "publishing", command)
        publishing = True
        receipt = publisher.publish(lease, command, payload, guard=store.publication_guard(lease))
        job = store.complete(lease, "published_verified", receipt)
        return outcome({"state": job["state"], "job_id": lease.job_id, "sha256": result["sha256"]})
    except (StaleLease, TrialNotReady):
        # The reconciler, not a revoked worker, records a lost attempt's outcome.
        return outcome({"state": "authority_lost", "job_id": lease.job_id})
    except Exception as exc:
        try:
            job = store.fail(lease, "publication_response_unknown" if publishing else
                             getattr(exc, "reason", "worker_exception"),
                             retryable=False if publishing else getattr(exc, "retryable", False),
                             detail=getattr(exc, "detail", {"type": type(exc).__name__}))
            return outcome({"state": job["state"], "job_id": lease.job_id})
        except Exception:
            # A DB outage cannot create a new external write or a success claim.
            return outcome({"state": "outcome_unknown", "job_id": lease.job_id})


if __name__ == "__main__":
    if sys.argv[1:] != ["--collect"]:
        raise SystemExit("Use the batch_v3 CLI supervisor")
    data = sys.stdin.buffer.read(262145)
    if len(data) > 262144:
        raise SystemExit("Oversize collector request")
    request = json.loads(data)
    parent_death_guard(request.get("expected_parent_pid"))
    # Collector modules may print diagnostics; only the structured bounded result exits.
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        result = _collect(request)
    sys.stdout.buffer.write(canonical(result) + b"\n")
