"""Evidence-based acceptance; completed processes and absent jobs never become successes."""
from collections import Counter, defaultdict
from .config import stamp
from .scheduler import slots
from .store import TrialNotReady


def build_report(store, config):
    snapshot = store.report_snapshot(config.namespace)
    summary, jobs, attempts = snapshot["summary"], snapshot["jobs"], snapshot["attempts"]
    if {k: v for k, v in snapshot["trial"]["config"].items() if k != "runtimeSha256"} != config.document:
        raise TrialNotReady("Report configuration differs from the sealed trial")
    planned = list(slots(config))
    planned_eligible = [j for j in planned if not j["policy_paused"]]
    key = lambda j: (j["batch"], j["scope"], j["due_at"])
    expected_keys = {key(j) for j in planned_eligible}
    eligible = [j for j in jobs if key(j) in expected_keys]
    due = [j for j in eligible if j["due_at"] <= summary["checked_at"]]
    pairs = defaultdict(list)
    actual = {key(j): j for j in eligible}
    for job in planned_eligible:
        if job["batch"] == "melon":
            pairs[job["due_at"].isoformat()].append(job)
    complete_pairs = [at for at, rows in pairs.items()
                      if {j["scope"] for j in rows} == {"melon_top100", "melon_hot100"}
                      and all(actual.get(key(j), {}).get("state") == "published_verified"
                              and actual.get(key(j), {}).get("deadline_met") is True for j in rows)]
    failed_attempts = [a for a in attempts if a.get("outcome") not in (None, "collected_verified", "published_verified")]
    gates = {
        "fixed_window_finished": summary["evaluation_finished"],
        "exact_plan_present": (summary["plan_sealed"] and not summary["missing_expected_ids"]
                               and not summary["unexpected_job_ids"]
                               and summary["expected_count"] == len(planned)
                               and {key(j) for j in jobs} == {key(j) for j in planned}),
        "all_planned_jobs_verified_on_time": bool(planned_eligible) and all(
            actual.get(key(j), {}).get("state") == "published_verified"
            and actual.get(key(j), {}).get("deadline_met") is True for j in planned_eligible),
        "no_unknown_publications": all(j["state"] != "publication_unknown" for j in jobs),
        "no_control_stop": not summary["stop_requested"],
    }
    targets = set(config.document.get("cutoverTargets", []))
    executed = {j["batch"] for j in eligible if j["state"] == "published_verified"}
    # A local shadow filesystem is a real isolated adapter, never evidence that
    # the production SFTP/PHP destination supports the same activation contract.
    full_gates = {"all_cutover_targets_executed": bool(targets) and targets <= executed,
                  "production_publisher_qualified": False,
                  "v1_same_slot_comparison_qualified": False,
                  "independent_watchdog_qualified": False,
                  "weekly_and_restore_exercises_qualified": False}
    return {"schemaVersion": 3, "namespace": config.namespace,
            "startAt": config.start_at.isoformat(), "endAt": config.end_at.isoformat(),
            "checkedAt": summary["checked_at"].isoformat(), "codeRevision": summary["code_revision"],
            "planHash": summary["plan_hash"], "summary": summary,
            "eligibleJobs": len(planned_eligible),
            "dueJobs": sum(j["due_at"] <= summary["checked_at"] for j in planned_eligible),
            "plannedPausedJobs": len(planned) - len(planned_eligible),
            "missingPlannedJobs": [{"batch": j["batch"], "scope": j["scope"], "dueAt": j["due_at"].isoformat()}
                                   for j in planned_eligible if key(j) not in actual],
            "expectedMelonPairs": len(pairs), "verifiedMelonPairs": len(complete_pairs),
            "failedAttempts": len(failed_attempts), "attemptOutcomes": dict(Counter(a.get("outcome") or "running" for a in attempts)),
            "trialGates": gates, "isolatedTrialPassed": all(gates.values()),
            "fullCutoverGates": full_gates, "readyForCutover": False,
            "untestedTargets": sorted(targets - executed),
            "qualification": "isolated_adapter_only_no_production_activation",
            "jobs": [{"jobId": j["job_id"], "batch": j["batch"], "scope": j["scope"],
                      "dueAt": j["due_at"].isoformat(), "deadlineAt": j["deadline_at"].isoformat(),
                      "state": j["state"], "attempts": j["attempt_count"], "deadlineMet": j["deadline_met"],
                      "lastError": j.get("last_error")} for j in jobs]}
