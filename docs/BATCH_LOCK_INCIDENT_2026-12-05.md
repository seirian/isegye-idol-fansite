# 2026-12-05 production lock incident

## Evidence
- Production 47474291331/1: deploy blocked, production_lock_busy, owner unconfirmed.
- Monitor 47520307459/1: busy, no publication.
- Albums 47520244844/1: restore stopped, no publication.
- Watchdog 47520192070/1: older deployment 47450517190/1 still request_unknown; do not supersede merely because a later run was blocked.
- Schedule 47520271376/1: publication and readback reported; capture 47520157052/1: success, not publication.
- External wakeup 46630282013/25: unresolved, do not expire or fabricate original POST evidence.

## Immediate operational runbook
1. Run production-lock-recovery.yml on exact current main in initial audit mode; allow_recovery_on_rerun may be selected only to permit a subsequent separately reviewed rerun. Initial attempt is read-only.
2. Review exact attempt, original ZIP size/digest, diagnostic digest, current main, complete active writer scan, remote owner and terminal execution identity, protected routes and pointers. No age-based reclaim. If legacy empty or malformed, do not apply the historical incident ID to this incident without separately verifying the association.
3. Only if eligible and unchanged, explicitly apply the reviewed audit using the existing guarded workflow. Check lock absence, recovery guard release, protected paths and pointers unchanged.
4. Reconcile the earlier unknown production mutation independently; do not dispatch blindly. Once safe, verify current main deployment, browser tests, lock release, source publication/readback and administrator monitor. Preserve all original incident evidence.
5. Pending gate /25 remains until original or approved successor evidence meets the reconciliation contract.

## Prevention workstreams
This PR adds bounded read-only contention diagnostics and tests; observed owner metadata is not ownership confirmation or recovery authorization. No nonce, raw owner JSON, token, credential or account data is emitted. No pause, concurrency, retry, schedule, access or release behavior is relaxed.

Remaining implementation: separate independent collection/inspection artifacts from publication; record unknown acquisition/release outcomes and exact producer lineage; reconcile unknown mutations only with explicit verified remote evidence; coalesce duplicate incident notifications while retaining failed jobs and audit trail; compact external automation STATE only after lossless archive and concurrency checks. V3 shadow mode must not write production or issue additional dispatches.

## Acceptance gates
- CI regression tests for missing, malformed, oversized, changing and inaccessible owner metadata, no writes on contention, exact owner release, protected files and access policies.
- 72h comparative observation after actual deployment: all due slots tracked (including night pauses), collection and publication independently measured, exact readback, no duplicate write/dispatch, lock contention classified, zero unauthorized lock retirement, no increased retry limits. Include real weekly history slot if in observation period.
- No claim of recovery or deployment before verified evidence. No historical chart fabrication or hiding failure via continue-on-error.
