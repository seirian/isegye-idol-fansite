"""Calendar-derived denominator. No dependence on successfully delivered timer ticks."""
from datetime import timedelta
from .config import KST, stamp


def slots(config):
    """Yield every planned job, including explicit nightly pauses, before T0."""
    at = config.start_at
    while at < config.end_at:
        local = at.astimezone(KST)
        for spec in config.batches:
            matches = (spec.cadence == "hourly" or
                       spec.cadence == "two_hourly" and local.hour % 2 == 0 or
                       spec.cadence == "daily" and local.hour == spec.hour or
                       spec.cadence == "weekly" and local.hour == spec.hour and local.weekday() == spec.weekday)
            if not matches:
                continue
            due = at + timedelta(minutes=spec.minute)
            if due >= config.end_at:
                continue
            paused = spec.night_pause and 1 <= due.astimezone(KST).hour < 7
            yield {"batch": spec.name, "scope": spec.scope, "due_at": due,
                   "deadline_at": min(due + timedelta(seconds=spec.deadline_seconds), config.end_at),
                   "not_before": due + timedelta(seconds=spec.grace_seconds),
                   "policy_paused": paused,
                   "payload": {"schemaVersion": 3, "required": spec.required,
                               "sourceSlot": due.isoformat(), "configSha256": config.sha256}}
        at += timedelta(hours=1)


def install_plan(store, config, code_revision, runtime_sha256):
    document = {**config.document, "runtimeSha256": runtime_sha256}
    store.register_trial(config.namespace, config.start_at, config.end_at, document, code_revision)
    ids = []
    for item in slots(config):
        job = store.enqueue(config.namespace, **item, max_attempts=3, retry_seconds=900)
        ids.append(job["job_id"])
    return store.seal_plan(config.namespace, ids)
