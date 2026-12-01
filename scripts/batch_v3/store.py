"""Transactional, trial-only queue and audit journal.

No network collection or publication belongs in these transactions. The one
exception is ``publication_guard``: its caller may perform a *short local*
filesystem activation while the authoritative owner row is locked. A remote
publisher must enforce fencing itself; a PostgreSQL lease cannot fence SFTP.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Iterator
import uuid


UTC = timezone.utc
NAMESPACE = re.compile(r"trial-[a-z0-9][a-z0-9-]{0,73}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")
ACTIVE = ("queued", "running", "retry_wait")
VERIFIED = ("collected_verified", "published_verified")
PHASE_ORDER = {"claimed": 0, "fetching": 1, "captured": 2, "validated": 3, "publishing": 4}


class StoreError(RuntimeError):
    """An explicit protocol rejection, without credential-bearing messages."""


class IntentConflict(StoreError):
    pass


class StaleLease(StoreError):
    pass


class TrialNotReady(StoreError):
    pass


@dataclass(frozen=True)
class Lease:
    job_id: str
    attempt_id: str
    owner: str
    generation: int
    fence_token: int
    job: dict[str, Any]


def instant(value: datetime | str) -> datetime:
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("an explicit timezone is required")
    return value.astimezone(UTC)


def canonical(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if len(text.encode("utf-8")) > 262144:
        raise ValueError("bounded metadata exceeds 256 KiB; store source bytes in the archive")
    return text


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def _name(value: str, *, limit: int = 200) -> str:
    if not isinstance(value, str) or not value or len(value) > limit or any(ord(x) < 32 for x in value):
        raise ValueError("invalid bounded identifier")
    return value


def _namespace(value: str) -> str:
    if not isinstance(value, str) or not NAMESPACE.fullmatch(value):
        raise ValueError("V3 currently permits only a dedicated trial-* namespace")
    return value


class Store:
    def __init__(self, dsn: str):
        if not dsn:
            raise ValueError("PostgreSQL DSN is required")
        # Lazy imports allow ordinary repository tests to discover these tests
        # without silently substituting an in-memory database implementation.
        import psycopg
        from psycopg.rows import dict_row
        from psycopg.types.json import Jsonb
        self._psycopg, self._dict_row, self._Jsonb = psycopg, dict_row, Jsonb
        self._dsn = dsn

    @contextmanager
    def _tx(self):
        with self._psycopg.connect(self._dsn, autocommit=True, row_factory=self._dict_row,
                                  connect_timeout=10, application_name="isegye-batch-v3") as conn:
            with conn.transaction():
                conn.execute("SET LOCAL statement_timeout = '15s'")
                conn.execute("SET LOCAL lock_timeout = '5s'")
                # Timestamp identities and archive keys must not depend on the
                # server host's default timezone (the test host uses KST).
                conn.execute("SET LOCAL TIME ZONE 'UTC'")
                # A receipt must not be acknowledged using asynchronous commit.
                conn.execute("SET LOCAL synchronous_commit = on")
                yield conn

    def _json(self, value):
        canonical(value)
        return self._Jsonb(value)

    def _event(self, conn, namespace, kind, *, job=None, detail=None):
        conn.execute(
            """INSERT INTO batch_v3.events(namespace,job_id,attempt_id,generation,kind,detail)
               VALUES (%s,%s,%s,%s,%s,%s)""",
            (namespace, job.get("job_id") if job else None,
             job.get("active_attempt_id") if job else None,
             job.get("generation") if job else None, kind, self._json(detail or {})),
        )

    def migrate(self) -> None:
        sql = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        with self._tx() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(1732173, 3)")
            exists = conn.execute("SELECT to_regclass('batch_v3.schema_versions') AS name").fetchone()["name"]
            if exists:
                previous = conn.execute("SELECT checksum FROM batch_v3.schema_versions WHERE version=1").fetchone()
                if previous:
                    if previous["checksum"] != checksum:
                        raise IntentConflict("schema version 1 checksum changed; an explicit migration is required")
                    return
            conn.execute(sql)
            conn.execute("INSERT INTO batch_v3.schema_versions(version,checksum) VALUES (1,%s)", (checksum,))

    def db_now(self) -> datetime:
        with self._tx() as conn:
            return conn.execute("SELECT clock_timestamp() AS now").fetchone()["now"]

    def register_trial(self, namespace: str, start_at, end_at, config: dict, code_revision: str) -> dict:
        namespace = _namespace(namespace)
        start_at, end_at = instant(start_at), instant(end_at)
        if not start_at < end_at or end_at - start_at > timedelta(days=31):
            raise ValueError("trial must have a fixed positive window of at most 31 days")
        if not isinstance(config, dict):
            raise ValueError("config must be an object")
        _name(code_revision)
        config_hash = digest(config)
        with self._tx() as conn:
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 1))", (namespace,))
            old = conn.execute("SELECT * FROM batch_v3.trials WHERE namespace=%s FOR UPDATE", (namespace,)).fetchone()
            if old:
                if (old["start_at"], old["end_at"], old["config_hash"], old["code_revision"]) != (
                        start_at, end_at, config_hash, code_revision):
                    raise IntentConflict("trial window, configuration and code revision are immutable")
                return old
            now = conn.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
            if start_at <= now:
                raise TrialNotReady("declare T0 before activation; first success cannot start the clock")
            row = conn.execute(
                """INSERT INTO batch_v3.trials(namespace,start_at,end_at,config,config_hash,code_revision)
                   VALUES (%s,%s,%s,%s,%s,%s) RETURNING *""",
                (namespace, start_at, end_at, self._json(config), config_hash, code_revision),
            ).fetchone()
            self._event(conn, namespace, "trial_registered", detail={
                "start_at": start_at.isoformat(), "end_at": end_at.isoformat(),
                "config_hash": config_hash, "code_revision": code_revision,
            })
            return row

    def _trial(self, conn, namespace, *, lock="SHARE"):
        # lock is internal, never user SQL.
        row = conn.execute(f"SELECT *,clock_timestamp() AS db_now FROM batch_v3.trials WHERE namespace=%s FOR {lock}",
                           (_namespace(namespace),)).fetchone()
        if not row:
            raise KeyError("unknown V3 trial")
        return row

    def trial(self, namespace: str) -> dict:
        with self._tx() as conn:
            return self._trial(conn, namespace)

    def set_control(self, namespace: str, *, paused: bool, stop_requested: bool = False, reason: str = "") -> dict:
        if type(paused) is not bool or type(stop_requested) is not bool or not isinstance(reason, str) or len(reason) > 1000:
            raise ValueError("invalid explicit control")
        with self._tx() as conn:
            old = self._trial(conn, namespace, lock="UPDATE")
            if old["stop_requested"] and not stop_requested:
                raise IntentConflict("a stopped trial cannot be restarted or have its clock reset")
            row = conn.execute(
                """UPDATE batch_v3.trials SET paused=%s,stop_requested=%s,control_reason=%s,
                   control_updated_at=clock_timestamp() WHERE namespace=%s RETURNING *""",
                (paused, stop_requested, reason, namespace),
            ).fetchone()
            self._event(conn, namespace, "control_changed", detail={
                "paused": paused, "stop_requested": stop_requested, "reason": reason,
            })
            return row

    def enqueue(self, namespace: str, batch: str, scope: str, due_at, deadline_at, payload: dict,
                *, not_before=None, max_attempts: int = 3, retry_seconds: int = 900,
                policy_paused: bool = False) -> dict:
        namespace, batch, scope = _namespace(namespace), _name(batch), _name(scope)
        due_at, deadline_at = instant(due_at), instant(deadline_at)
        not_before = instant(not_before) if not_before is not None else due_at
        if not due_at <= not_before < deadline_at:
            raise ValueError("not_before must lie within the source slot deadline")
        if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
            raise ValueError("at most three total attempts are permitted")
        if type(retry_seconds) is not int or not 900 <= retry_seconds <= 86400:
            raise ValueError("retry cooldown must be at least 15 minutes")
        if type(policy_paused) is not bool or not isinstance(payload, dict):
            raise ValueError("invalid job intent")
        key = [namespace, batch, scope, due_at.isoformat()]
        job_id = digest(key)
        intent = {"key": key, "deadline_at": deadline_at.isoformat(), "not_before": not_before.isoformat(),
                  "payload": payload, "max_attempts": max_attempts, "retry_seconds": retry_seconds,
                  "policy_paused": policy_paused}
        intent_hash = digest(intent)
        with self._tx() as conn:
            trial = self._trial(conn, namespace)
            if not trial["start_at"] <= due_at < trial["end_at"] or deadline_at > trial["end_at"]:
                raise ValueError("job is outside the fixed trial window")
            old = conn.execute("SELECT * FROM batch_v3.jobs WHERE job_id=%s", (job_id,)).fetchone()
            if old:
                if old["intent_hash"] != intent_hash:
                    raise IntentConflict("same logical job has different immutable intent")
                return old
            if trial["plan_sealed_at"]:
                raise IntentConflict("sealed evaluation plan does not admit new jobs")
            if trial["db_now"] >= trial["start_at"]:
                raise TrialNotReady("the complete expected-slot plan must be stored before T0")
            row = conn.execute(
                """INSERT INTO batch_v3.jobs(job_id,namespace,batch,scope,due_at,deadline_at,not_before,
                   payload,intent_hash,state,phase,max_attempts,retry_seconds)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (job_id) DO NOTHING RETURNING *""",
                (job_id, namespace, batch, scope, due_at, deadline_at, not_before, self._json(payload),
                 intent_hash, "paused_by_policy" if policy_paused else "queued",
                 "paused_by_policy" if policy_paused else "requested", max_attempts, retry_seconds),
            ).fetchone()
            if row is None:
                row = conn.execute("SELECT * FROM batch_v3.jobs WHERE job_id=%s", (job_id,)).fetchone()
                if row["intent_hash"] != intent_hash:
                    raise IntentConflict("concurrent enqueue supplied conflicting intent")
                return row
            self._event(conn, namespace, "paused_by_policy" if policy_paused else "requested",
                        job=row, detail={"intent_hash": intent_hash})
            return row

    def seal_plan(self, namespace: str, expected_job_ids) -> dict:
        ids = sorted(expected_job_ids)
        if not ids or len(ids) > 3000 or len(set(ids)) != len(ids) or any(not HEX.fullmatch(x) for x in ids):
            raise ValueError("expected plan must contain 1..3000 unique job identifiers")
        plan_hash = digest(ids)
        with self._tx() as conn:
            trial = self._trial(conn, namespace, lock="UPDATE")
            if trial["plan_sealed_at"]:
                if trial["plan_hash"] != plan_hash or trial["expected_job_ids"] != ids:
                    raise IntentConflict("the expected evaluation set is immutable")
                return trial
            if trial["db_now"] >= trial["start_at"]:
                raise TrialNotReady("a trial must be fully planned before its declared T0")
            actual = [r["job_id"] for r in conn.execute(
                "SELECT job_id FROM batch_v3.jobs WHERE namespace=%s ORDER BY job_id", (namespace,)).fetchall()]
            if actual != ids:
                raise IntentConflict("expected plan and persisted job set differ")
            row = conn.execute(
                """UPDATE batch_v3.trials SET expected_job_ids=%s,expected_job_count=%s,
                   plan_hash=%s,plan_sealed_at=clock_timestamp() WHERE namespace=%s RETURNING *""",
                (self._json(ids), len(ids), plan_hash, namespace),
            ).fetchone()
            self._event(conn, namespace, "plan_sealed", detail={"plan_hash": plan_hash, "expected_count": len(ids)})
            return row

    @staticmethod
    def _running_trial(trial):
        now = trial["db_now"]
        if trial["paused"] or trial["stop_requested"] or not trial["plan_sealed_at"]:
            raise TrialNotReady("trial is paused, stopped, or its expected plan is not sealed")
        if not trial["start_at"] <= now < trial["end_at"]:
            raise TrialNotReady("outside the predeclared evaluation window")

    def claim(self, namespace: str, owner: str, *, lease_seconds: int = 120, batches=None,
              code_revision: str | None = None) -> Lease | None:
        _namespace(namespace)
        _name(owner)
        self._lease_duration(lease_seconds)
        if batches is not None:
            if not batches or len(batches) > 100:
                raise ValueError("invalid batch filter")
            batches = [_name(x) for x in batches]
        self.reconcile(namespace)
        with self._tx() as conn:
            trial = self._trial(conn, namespace)
            try:
                self._running_trial(trial)
            except TrialNotReady:
                return None
            if code_revision is not None and code_revision != trial["code_revision"]:
                raise IntentConflict("worker code differs from the pinned trial revision")
            # Serialize only the short admission decision, so two concurrent
            # retries cannot both consume the last rolling-hour budget slot.
            locked = conn.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 3)) AS yes", (namespace,)).fetchone()["yes"]
            if not locked:
                return None
            row = conn.execute(
                """SELECT j.* FROM batch_v3.jobs j
                   WHERE j.namespace=%s AND j.state IN ('queued','retry_wait')
                     AND j.not_before<=clock_timestamp() AND j.deadline_at>clock_timestamp()
                     AND j.attempt_count<j.max_attempts
                     AND (%s::text[] IS NULL OR j.batch=ANY(%s::text[]))
                     AND (j.attempt_count=0 OR (
                       (SELECT count(*) FROM batch_v3.attempts a JOIN batch_v3.jobs x ON x.job_id=a.job_id
                        WHERE x.namespace=j.namespace AND x.batch=j.batch AND a.generation>1
                          AND a.started_at>clock_timestamp()-interval '1 hour')<2
                       AND NOT EXISTS (
                        SELECT 1 FROM batch_v3.attempts a JOIN batch_v3.jobs x ON x.job_id=a.job_id
                        WHERE x.namespace=j.namespace AND x.batch=j.batch AND a.generation>1
                          AND a.started_at>clock_timestamp()-interval '15 minutes')))
                   ORDER BY j.not_before,j.due_at,j.job_id FOR UPDATE OF j SKIP LOCKED LIMIT 1""",
                (namespace, batches, batches),
            ).fetchone()
            if row is None:
                return None
            attempt_id = uuid.uuid4()
            generation = row["generation"] + 1
            attempt = conn.execute(
                """INSERT INTO batch_v3.attempts(attempt_id,job_id,generation,owner,code_revision)
                   VALUES (%s,%s,%s,%s,%s) RETURNING fence_token""",
                (attempt_id, row["job_id"], generation, owner, trial["code_revision"]),
            ).fetchone()
            row = conn.execute(
                """UPDATE batch_v3.jobs SET state='running',phase='claimed',generation=%s,
                   attempt_count=attempt_count+1,owner=%s,active_attempt_id=%s,fence_token=%s,
                   lease_until=LEAST(deadline_at,clock_timestamp()+(%s*interval '1 second')),
                   updated_at=clock_timestamp() WHERE job_id=%s RETURNING *""",
                (generation, owner, attempt_id, attempt["fence_token"], lease_seconds, row["job_id"]),
            ).fetchone()
            self._event(conn, namespace, "claimed", job=row, detail={
                "owner": owner, "fence_token": row["fence_token"], "code_revision": trial["code_revision"],
            })
            return Lease(row["job_id"], str(attempt_id), owner, generation, row["fence_token"], row)

    @staticmethod
    def _lease_duration(seconds):
        if type(seconds) is not int or not 1 <= seconds <= 600:
            raise ValueError("lease duration must be 1..600 seconds")

    def _owned(self, conn, lease: Lease, *, require_running_trial=True):
        target = conn.execute("SELECT namespace FROM batch_v3.jobs WHERE job_id=%s", (lease.job_id,)).fetchone()
        if not target:
            raise StaleLease("unknown job")
        trial = self._trial(conn, target["namespace"])
        if require_running_trial:
            self._running_trial(trial)
        row = conn.execute("SELECT *,clock_timestamp() AS db_now FROM batch_v3.jobs WHERE job_id=%s FOR UPDATE",
                           (lease.job_id,)).fetchone()
        if (row["state"] != "running" or row["owner"] != lease.owner or row["generation"] != lease.generation
                or str(row["active_attempt_id"]) != lease.attempt_id or row["fence_token"] != lease.fence_token
                or row["lease_until"] <= row["db_now"] or row["deadline_at"] <= row["db_now"]):
            raise StaleLease("owner, attempt, generation, fence or lease no longer authorizes this operation")
        return row

    def assert_lease(self, lease: Lease) -> dict:
        with self._tx() as conn:
            return self._owned(conn, lease)

    def heartbeat(self, lease: Lease, *, lease_seconds: int = 120) -> dict:
        self._lease_duration(lease_seconds)
        with self._tx() as conn:
            self._owned(conn, lease)
            return conn.execute(
                """UPDATE batch_v3.jobs SET lease_until=LEAST(deadline_at,
                   clock_timestamp()+(%s*interval '1 second')),updated_at=clock_timestamp()
                   WHERE job_id=%s RETURNING *""", (lease_seconds, lease.job_id)).fetchone()

    def checkpoint(self, lease: Lease, phase: str, evidence: dict) -> dict:
        if phase not in PHASE_ORDER or phase == "claimed" or not isinstance(evidence, dict):
            raise ValueError("invalid checkpoint")
        canonical(evidence)
        if phase in ("captured", "validated", "publishing"):
            self._sha(evidence.get("sha256"))
        if phase == "validated" and evidence.get("verified") is not True:
            raise ValueError("validated checkpoint requires explicit verification")
        if phase == "publishing":
            _name(evidence.get("command_id"))
        with self._tx() as conn:
            row = self._owned(conn, lease)
            prior = row["checkpoints"].get(phase)
            if row["phase"] == phase and prior and prior["generation"] == lease.generation:
                if prior["evidence"] != evidence:
                    raise IntentConflict("a checkpoint cannot change after its acknowledgement is lost")
                return row
            if PHASE_ORDER[phase] <= PHASE_ORDER.get(row["phase"], -1):
                raise IntentConflict("stage progress cannot move backwards")
            if phase == "validated":
                captured = row["checkpoints"].get("captured", {})
                if captured.get("generation") != lease.generation or captured.get("evidence", {}).get("sha256") != evidence["sha256"]:
                    raise IntentConflict("validation must refer to the exact captured bytes in this attempt")
            if phase == "publishing":
                validated = row["checkpoints"].get("validated", {})
                if row["phase"] != "validated" or validated.get("generation") != lease.generation or validated.get("evidence", {}).get("sha256") != evidence["sha256"]:
                    raise IntentConflict("publication must refer to this attempt's validated bytes")
            value = {"generation": lease.generation, "attempt_id": lease.attempt_id,
                     "recorded_at": row["db_now"].isoformat(), "evidence": evidence}
            result = conn.execute(
                """UPDATE batch_v3.jobs SET phase=%s,checkpoints=checkpoints||%s,
                   updated_at=clock_timestamp() WHERE job_id=%s RETURNING *""",
                (phase, self._json({phase: value}), lease.job_id),
            ).fetchone()
            self._event(conn, row["namespace"], phase, job=row, detail=evidence)
            return result

    @staticmethod
    def _sha(value):
        if not isinstance(value, str) or not HEX.fullmatch(value):
            raise ValueError("exact SHA-256 digest required")

    def _receipt(self, row, evidence):
        if not isinstance(evidence, dict) or evidence.get("verified") is not True:
            raise ValueError("verified readback receipt required")
        canonical(evidence)
        sha = evidence.get("sha256")
        self._sha(sha)
        intent = row["checkpoints"].get("publishing", {}).get("evidence", {})
        if (evidence.get("command_id") != intent.get("command_id") or sha != intent.get("sha256")
                or evidence.get("readback_sha256") != sha):
            raise IntentConflict("readback receipt does not match the immutable publication command")
        published_at, readback_at = instant(evidence["published_at"]), instant(evidence["readback_at"])
        command_at = instant(row["checkpoints"]["publishing"]["recorded_at"])
        if not command_at <= published_at <= readback_at <= row["db_now"] + timedelta(seconds=1):
            raise ValueError("publication receipt clocks are out of order or in the future")

    def _finish(self, conn, row, outcome, evidence, *, error=None, event_kind=None):
        conn.execute(
            """UPDATE batch_v3.attempts SET finished_at=clock_timestamp(),outcome=%s,detail=%s
               WHERE attempt_id=%s AND finished_at IS NULL""",
            (outcome, self._json(evidence), row["active_attempt_id"]),
        )
        result = conn.execute(
            """UPDATE batch_v3.jobs SET state=%s,phase=%s,result=%s,last_error=COALESCE(%s,last_error),
               owner=NULL,lease_until=NULL,active_attempt_id=NULL,updated_at=clock_timestamp(),
               completed_at=clock_timestamp(),deadline_met=(clock_timestamp()<=deadline_at)
               WHERE job_id=%s RETURNING *""",
            (outcome, outcome, self._json(evidence), self._json(error) if error is not None else None, row["job_id"]),
        ).fetchone()
        self._event(conn, row["namespace"], event_kind or outcome, job=row, detail=evidence)
        return result

    def complete(self, lease: Lease, outcome: str, evidence: dict) -> dict:
        if outcome not in VERIFIED:
            raise ValueError("completion requires an explicit verified output outcome")
        canonical(evidence)
        with self._tx() as conn:
            # The transaction may have committed before its acknowledgement was
            # lost. Repeating exactly that receipt is a read of the established
            # fact, including after T1; it must not manufacture a new attempt.
            prior = conn.execute("SELECT * FROM batch_v3.jobs WHERE job_id=%s", (lease.job_id,)).fetchone()
            if prior and prior["state"] in VERIFIED:
                attempt = conn.execute(
                    """SELECT owner,generation,fence_token,outcome FROM batch_v3.attempts
                       WHERE attempt_id=%s AND job_id=%s""", (lease.attempt_id, lease.job_id)).fetchone()
                if (prior["state"] == outcome and prior["result"] == evidence
                        and prior["generation"] == lease.generation and prior["fence_token"] == lease.fence_token
                        and attempt and attempt["owner"] == lease.owner and attempt["generation"] == lease.generation
                        and attempt["fence_token"] == lease.fence_token and attempt["outcome"] == outcome):
                    return prior
                raise IntentConflict("verified completion receipt is immutable and bound to its exact attempt")
            row = self._owned(conn, lease)
            if outcome == "published_verified":
                if row["phase"] != "publishing":
                    raise IntentConflict("publication was not durably requested")
                self._receipt(row, evidence)
            else:
                self._sha(evidence.get("sha256"))
                validated = row["checkpoints"].get("validated", {})
                if (row["phase"] != "validated" or evidence.get("verified") is not True
                        or validated.get("generation") != lease.generation
                        or validated.get("evidence", {}).get("sha256") != evidence["sha256"]):
                    raise IntentConflict("collection completion lacks this attempt's verified bytes")
            return self._finish(conn, row, outcome, evidence)

    def fail(self, lease: Lease, reason: str, *, retryable: bool = False, detail=None) -> dict:
        _name(reason)
        if type(retryable) is not bool:
            raise ValueError("retryable must be explicit")
        error = {"reason": reason, "detail": detail or {}}
        canonical(error)
        with self._tx() as conn:
            row = self._owned(conn, lease, require_running_trial=False)
            trial = self._trial(conn, row["namespace"])
            if row["phase"] == "publishing":
                return self._finish(conn, row, "publication_unknown", error, error=error)
            if (retryable and not trial["stop_requested"] and row["attempt_count"] < row["max_attempts"]
                    and row["db_now"] + timedelta(seconds=row["retry_seconds"]) < row["deadline_at"]):
                conn.execute("""UPDATE batch_v3.attempts SET finished_at=clock_timestamp(),outcome='failed',detail=%s
                                WHERE attempt_id=%s AND finished_at IS NULL""",
                             (self._json(error), row["active_attempt_id"]))
                result = conn.execute(
                    """UPDATE batch_v3.jobs SET state='retry_wait',phase='retry_wait',last_error=%s,
                       not_before=clock_timestamp()+(retry_seconds*interval '1 second'),
                       owner=NULL,lease_until=NULL,active_attempt_id=NULL,updated_at=clock_timestamp()
                       WHERE job_id=%s RETURNING *""", (self._json(error), row["job_id"])).fetchone()
                self._event(conn, row["namespace"], "retry_wait", job=row, detail=error)
                return result
            outcome = "source_unavailable" if reason == "source_unavailable" else "failed"
            return self._finish(conn, row, outcome, error, error=error)

    @contextmanager
    def publication_guard(self, lease: Lease) -> Iterator[dict]:
        """Hold authority during a short LOCAL activation; never perform network I/O.

        Do not call another Store method inside this context. Commit the local
        activation first, exit the guard, read back, then call ``complete``.
        Lost DB acknowledgements require reconciliation of the same command.
        """
        with self._tx() as conn:
            row = self._owned(conn, lease)
            if row["phase"] != "publishing":
                raise IntentConflict("record publication intent before activating a candidate")
            yield row

    def resolve_publication_unknown(self, job_id: str, command_id: str, verified_receipt: dict) -> dict:
        _name(command_id)
        with self._tx() as conn:
            target = conn.execute("SELECT namespace FROM batch_v3.jobs WHERE job_id=%s", (job_id,)).fetchone()
            if not target:
                raise KeyError("unknown job")
            self._trial(conn, target["namespace"])
            row = conn.execute("SELECT *,clock_timestamp() AS db_now FROM batch_v3.jobs WHERE job_id=%s FOR UPDATE", (job_id,)).fetchone()
            if row["state"] == "published_verified":
                if row["result"] != verified_receipt or verified_receipt.get("command_id") != command_id:
                    raise IntentConflict("resolved publication receipt is immutable")
                return row
            if row["state"] != "publication_unknown" or verified_receipt.get("command_id") != command_id:
                raise IntentConflict("only the exact unknown publication may be reconciled")
            self._receipt(row, verified_receipt)
            result = conn.execute(
                """UPDATE batch_v3.jobs SET state='published_verified',phase='published_verified',result=%s,
                   updated_at=clock_timestamp(),completed_at=clock_timestamp(),
                   deadline_met=(clock_timestamp()<=deadline_at) WHERE job_id=%s RETURNING *""",
                (self._json(verified_receipt), job_id),
            ).fetchone()
            # Keep the attempt's original unknown outcome and every failure
            # event. Reconciliation adds a fact; it never rewrites history.
            self._event(conn, row["namespace"], "publication_reconciled", job=row, detail=verified_receipt)
            return result

    def record_reconciliation_failure(self, job_id: str, *, error_type: str) -> bool:
        """Append one diagnostic per error type/generation without altering outcome.

        Publication uncertainty remains scoped to this job. Repeated observer
        polls cannot flood the journal, and an observer never changes a verified
        job back into failure. A database error propagates to stop new work.
        """
        self._sha(job_id)
        if not isinstance(error_type, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.]{0,119}", error_type):
            raise ValueError("a bounded exception class name is required")
        with self._tx() as conn:
            target = conn.execute("SELECT namespace FROM batch_v3.jobs WHERE job_id=%s", (job_id,)).fetchone()
            if not target:
                raise KeyError("unknown job")
            self._trial(conn, target["namespace"])
            row = conn.execute("SELECT * FROM batch_v3.jobs WHERE job_id=%s FOR UPDATE", (job_id,)).fetchone()
            if row["state"] != "publication_unknown":
                return False
            prior = conn.execute(
                """SELECT event_id FROM batch_v3.events WHERE namespace=%s AND job_id=%s
                   AND generation=%s AND kind='publication_reconciliation_failed'
                   AND detail->>'error_type'=%s LIMIT 1""",
                (row["namespace"], job_id, row["generation"], error_type),
            ).fetchone()
            if prior:
                return False
            command_id = row["checkpoints"].get("publishing", {}).get("evidence", {}).get("command_id")
            self._event(conn, row["namespace"], "publication_reconciliation_failed", job=row,
                        detail={"error_type": error_type, "command_id": command_id})
            return True

    def reconcile(self, namespace: str) -> dict:
        counts = {"retry_wait": 0, "deadline_missed": 0, "publication_unknown": 0, "failed": 0, "stopped": 0}
        with self._tx() as conn:
            trial = self._trial(conn, namespace)
            rows = conn.execute(
                """SELECT *,clock_timestamp() AS db_now FROM batch_v3.jobs
                   WHERE namespace=%s AND state IN ('queued','running','retry_wait')
                     AND (%s OR deadline_at<=clock_timestamp()
                          OR (state='running' AND lease_until<=clock_timestamp()))
                   ORDER BY due_at,job_id FOR UPDATE SKIP LOCKED LIMIT 1000""",
                (namespace, trial["stop_requested"]),
            ).fetchall()
            for row in rows:
                reason = "worker_lease_expired" if row["state"] == "running" else "expected_slot_not_completed"
                if row["phase"] == "publishing":
                    outcome = "publication_unknown"
                elif trial["stop_requested"]:
                    outcome, reason = "stopped", "trial_stopped"
                elif row["deadline_at"] <= row["db_now"]:
                    outcome = "deadline_missed"
                elif (row["attempt_count"] < row["max_attempts"]
                      and row["db_now"] + timedelta(seconds=row["retry_seconds"]) < row["deadline_at"]):
                    outcome = "retry_wait"
                else:
                    outcome = "failed"
                detail = {"reason": reason, "previous_phase": row["phase"], "generation": row["generation"]}
                if row["active_attempt_id"]:
                    conn.execute(
                        """UPDATE batch_v3.attempts SET finished_at=clock_timestamp(),outcome=%s,detail=%s
                           WHERE attempt_id=%s AND finished_at IS NULL""",
                        (outcome, self._json(detail), row["active_attempt_id"]),
                    )
                conn.execute(
                    """UPDATE batch_v3.jobs SET state=%s,phase=%s,last_error=%s,
                       not_before=CASE WHEN %s='retry_wait' THEN clock_timestamp()+(retry_seconds*interval '1 second') ELSE not_before END,
                       owner=NULL,lease_until=NULL,active_attempt_id=NULL,updated_at=clock_timestamp(),
                       completed_at=CASE WHEN %s='retry_wait' THEN NULL ELSE clock_timestamp() END,
                       deadline_met=CASE WHEN %s='retry_wait' THEN NULL ELSE false END
                       WHERE job_id=%s""",
                    (outcome, outcome, self._json(detail), outcome, outcome, outcome, row["job_id"]),
                )
                self._event(conn, namespace, outcome, job=row, detail=detail)
                counts[outcome] += 1
        return counts

    def jobs(self, namespace: str) -> list[dict]:
        with self._tx() as conn:
            return conn.execute("SELECT * FROM batch_v3.jobs WHERE namespace=%s ORDER BY due_at,batch,scope", (_namespace(namespace),)).fetchall()

    def events(self, namespace: str, job_id: str | None = None, *, after_id: int = 0, limit: int = 10000) -> list[dict]:
        if not 1 <= limit <= 20000 or after_id < 0:
            raise ValueError("invalid bounded event page")
        with self._tx() as conn:
            return conn.execute(
                """SELECT * FROM batch_v3.events WHERE namespace=%s AND event_id>%s
                   AND (%s::text IS NULL OR job_id=%s) ORDER BY event_id LIMIT %s""",
                (_namespace(namespace), after_id, job_id, job_id, limit),
            ).fetchall()

    def attempts(self, namespace: str) -> list[dict]:
        with self._tx() as conn:
            return conn.execute(
                """SELECT a.* FROM batch_v3.attempts a JOIN batch_v3.jobs j ON a.job_id=j.job_id
                   WHERE j.namespace=%s ORDER BY a.fence_token""", (_namespace(namespace),)).fetchall()

    def summary(self, namespace: str) -> dict:
        # A single repeatable-read snapshot keeps counts and expected IDs aligned
        # while workers finish concurrently. This is not a queue claim query.
        with self._tx() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            trial = conn.execute("SELECT *,clock_timestamp() AS db_now FROM batch_v3.trials WHERE namespace=%s", (_namespace(namespace),)).fetchone()
            if not trial:
                raise KeyError("unknown V3 trial")
            jobs = conn.execute("SELECT job_id,state,deadline_met,attempt_count FROM batch_v3.jobs WHERE namespace=%s", (namespace,)).fetchall()
            return self._summarize(trial, jobs)

    @staticmethod
    def _summarize(trial, jobs):
        counts = {}
        for row in jobs:
            counts[row["state"]] = counts.get(row["state"], 0) + 1
        expected = set(trial["expected_job_ids"] or [])
        actual = {x["job_id"] for x in jobs}
        return {
            "namespace": trial["namespace"], "start_at": trial["start_at"], "end_at": trial["end_at"],
            "checked_at": trial["db_now"], "config_hash": trial["config_hash"],
            "code_revision": trial["code_revision"], "plan_hash": trial["plan_hash"],
            "plan_sealed": trial["plan_sealed_at"] is not None,
            "expected_count": trial["expected_job_count"], "registered_count": len(jobs),
            "missing_expected_ids": sorted(expected - actual), "unexpected_job_ids": sorted(actual - expected),
            "counts": counts, "paused": trial["paused"], "stop_requested": trial["stop_requested"],
            "evaluation_started": trial["db_now"] >= trial["start_at"],
            "evaluation_finished": trial["db_now"] >= trial["end_at"],
            "verified_count": sum(x["state"] in VERIFIED for x in jobs),
            "on_time_verified_count": sum(x["state"] in VERIFIED and x["deadline_met"] is True for x in jobs),
            "recovered_verified_count": sum(x["state"] in VERIFIED and x["attempt_count"] > 1 for x in jobs),
            "attempt_count": sum(x["attempt_count"] for x in jobs),
            "qualification": "facts_only_requires_external_trial_acceptance",
        }

    def report_snapshot(self, namespace: str) -> dict:
        """Return report inputs from one consistent MVCC snapshot.

        The caller must use ``trial`` to check the pinned configuration rather
        than perform another read that could observe a different control state.
        No rows are locked or mutated by this reporting transaction.
        """
        with self._tx() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            trial = conn.execute("SELECT *,clock_timestamp() AS db_now FROM batch_v3.trials WHERE namespace=%s",
                                 (_namespace(namespace),)).fetchone()
            if not trial:
                raise KeyError("unknown V3 trial")
            jobs = conn.execute("SELECT * FROM batch_v3.jobs WHERE namespace=%s ORDER BY due_at,batch,scope",
                                (namespace,)).fetchall()
            attempts = conn.execute(
                """SELECT a.* FROM batch_v3.attempts a JOIN batch_v3.jobs j ON a.job_id=j.job_id
                   WHERE j.namespace=%s ORDER BY a.fence_token""", (namespace,)).fetchall()
            return {"summary": self._summarize(trial, jobs), "jobs": jobs, "attempts": attempts, "trial": trial}
