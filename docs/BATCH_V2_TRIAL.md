# Batch V2: isolated 72-hour comparison

## Purpose and current scope

The 2026-11-30 request authorizes a new durable request/receipt/execution/output
protocol and a parallel trial before deciding whether to replace the operating
batch version. V1 continues serving production throughout this experiment.

The implementation supplies the same state machine and due-slot planner for
`capture`, `albums`, `schedule`, `music`, `history`, `playground`, `catalog`, and
`production`. Its trial worker performs independent live Melon TOP100/HOT100
collection. It also reads verified V1 evidence and independently computes all
eight scheduling decisions. Observed V1 jobs and decision replay are explicitly
labeled; neither is counted as execution of a new V2 production worker.

This trial does not certify SFTP publication or replacement production workers.
A clean observation window is evidence for the next deployment review, not
automatic authorization or a claim that every production path was tested.

## Isolated surfaces

| Surface | Trial behavior |
| --- | --- |
| Operating `main`, V1 workflows and production data | Unchanged by this experiment |
| Code/execution branch | `experiment/batch-v2-72h` |
| Frozen review branch | `review/batch-v2-20261130` (no hourly request commits) |
| Immutable inbox | `trial/requests/batch-v2-20261130/YYYY-MM-DDTHH.json`, UTC hour |
| Journal branch | `batch-v2-trial-ledger`, data only; no workflows in its tree |
| Journal | `trials/batch-v2-20261130/ledger.json` |
| Stop control | `trials/batch-v2-20261130/control.json` |
| Artifact | `batch-v2-shadow-RUN_ID-RUN_ATTEMPT`, retained for 14 days |
| Verification/accounting artifact | `batch-v2-verification-RUN_ID-RUN_ATTEMPT`, final REST counter and verified result |
| Existing recovery automation and seven-day evaluation | Remain separate and unchanged |

Do not merge trial-only files into `main` during the observation period: this
repository starts production on a main push. Do not open the review PR from the
request-bearing branch, because each hourly request would restart the full PR
CI suite. The frozen review branch runs full CI once; the trial branch runs the
targeted V2 failure tests for each real request.

## Durable protocol

1. The external requester creates one immutable inbox file before waiting for
   a worker response. Its operation/request ID is derived from trial, batch,
   and due slot (production operations also include their target revision).
2. The worker records `requested`, then a uniquely owned `received` claim in the
   append-only hash-chained journal. It reads back the exact persisted claim.
3. A matching owner, attempt, revision, fresh pause policy, and remote trial
   stop control are required before recording `executing` and reading sources.
4. `collected` records checksums, source hours, completeness and provenance.
   Local process success has not yet verified delivery.
5. An Actions artifact is uploaded. Finalization independently retrieves the
   exact run/attempt/branch/SHA artifact, verifies archive and member digests,
   and then commits `output_verified` and a verified-cycle checkpoint.

Git storage creates a single-parent candidate commit from the expected branch
head and uses a non-force ref update. Concurrent siblings cannot both replace
that head. Every accepted update includes digest-checked readback. An ambiguous
response is reconciled against the exact candidate/event; it never causes a
new request identity or blind repeat of source work.

Failures, rejected requests and unresolved delivery are retained. Time passing
alone does not convert unknown delivery to failure or success. A request that
does not reach the worker remains visible in the inbox and expected-slot
coverage. Unresolved work for one old slot does not freeze unrelated new slots.
No implementation can reconstruct a source hour that the source no longer
provides: a missing actual observation stays missing.

The code fingerprint covers the complete local runtime import closure, policy
data and the V2 workflow. Inbox commits do not change that fingerprint. Runtime
changes require an explicit reviewed epoch migration; the original T0 and old
failures must remain. There is no automatic migration or reset-until-success.

## Pause, permission and API boundaries

A fixed inline job reads effective `production` environment variables with
`deployment: false`, `permissions: {}`, no checkout and no secret references.
It creates no deployment object. Existing environment protection rules remain
in force. The worker has no environment or production credentials. It merges
repository and environment pause controls conservatively: either `true` stops
the relevant work, and unknown/malformed values stay unknown. The snapshot is
bound to the same run/attempt/head and must be no older than ten minutes.

The live Melon worker additionally rereads the separate trial control before
source access. `paused: true` or `stopRequested: true` prevents new trial work.
Only the journal path is writable through the storage adapter; control changes
remain an explicit operator action. The V1 observer transport permits GET only.
There is no Actions dispatch permission, SFTP step, production queue write or
production publish lock acquisition in the new worker.

The default explicit GitHub REST budget is 360 calls per trial occurrence,
shared across execute/finalize, including failed requests and journal writes.
Forty-eight calls are reserved for final/failure receipts, and inspection has
an additional dynamic limit so it cannot consume delivery capacity. Response
rate-limit headers are retained; explicit throttling stops further calls
until Retry-After/reset. This is a ceiling, not an intended usage target, and
it shares the repository's existing GitHub API allowance. Actions' artifact
upload protocol and public Melon reads are outside that REST counter and are
reported as separate activities. No new paid service or copied secret is used.

## Window and comparison criteria

T0 is the first verified live collection cycle with durable request/claim,
source-complete capture, exact artifact readback, verified report, and journal
checkpoint. Code publication, local test success, or a successful request send
does not start the window. The end is fixed at T0 + 72 elapsed hours (KST is
used in user reports). The original failure history is never removed.

Every hour requires a parent inspection output, including 01:00–06:59 KST when
Melon capture is intentionally paused. Capture expectations use the real
eligible schedule, source hour and grace period. Boundary slots are calculated
from actual T0/end; do not assume exactly 72 requests or 54 capture outputs.

The final review must include:

- Expected slots versus requested, received, executing and verified outputs,
  including a missing requester/worker occurrence and all unresolved chains.
- Request-to-receipt and request-to-verified-output latency, with p50/p95/max;
  count late or missing work rather than dropping it from the denominator.
- Duplicate claims/effects, stale evidence accepted, false success reports,
  source-hour mismatches, partial charts and retained first failures.
- Exact same-hour TOP100/HOT100 agreement by normalized song ID and rank;
  absence of comparable V1 evidence is `unavailable`, never agreement.
- Eight scheduling decision comparisons, explaining conservative differences
  when legacy V1 evidence lacks explicit publication readback proof.
- Actual REST calls/rate-limit pressure, worker duration and any interference
  with V1. V2 production mutations must remain zero.
- Coverage limitations: other seven worker/publish paths are decision replay
  against live V1 evidence; weekly work may have no live occurrence within
  this particular 72-hour interval. Boundary and failure tests are separate
  evidence, not substitute live occurrences.

Zero duplicate effects, no false completion, no unresolved/unfinished chains,
no unexplained chart disagreements, complete eligible capture and hourly
inspection coverage, no material code change after T0, and zero production
mutations are required for a clean trial. Unavailable evidence and intentional
stops must be disclosed. A successful Actions conclusion alone is insufficient.

## Review and controlled transition

At the fixed end, stop creating trial requests and provide the comparison and
failure history. Do not automatically merge the PR, change V1 scheduling,
replace recovery automation, reset the separate seven-day evaluation, or
start production publication.

If the results support proceeding, the next concrete change is reviewed with
the user: connect existing production workers to the new request/receipt
protocol, preserve admin authorization/pause controls/shared write locks,
verify publication readback and recovery for a limited controlled scope, and
then extend adoption. Retain the current V1 configuration and exact rollback
revision until that scope is verified. Rollback stops new V2 dispatch first;
it must reconcile in-flight request ownership before resuming V1 for the same
slot. A version switch must never let two writers publish the same operation.

## Reproducible verification

```sh
python -m unittest discover -s tests -p 'test_batch_v2_*.py' -v
python scripts/batch_v2_report.py --ledger /path/to/verified-ledger.json --at 2026-12-04T00:00:00+09:00
```

Failure tests cover lost acknowledgements before/after durable commits,
concurrent journal writers, corrupt or truncated evidence, foreign owners and
attempts, duplicate delivery, pause/stop controls, wrong source hours, stale
data, shared API exhaustion and exact uploaded-artifact readback. Fault
injection is local and isolated; no production outage is induced for testing.

GitHub references: [environment access without deployments](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/control-deployments),
[Git reference updates](https://docs.github.com/en/rest/git/refs), and
[REST API rate limits](https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api).
