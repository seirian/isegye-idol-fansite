#!/usr/bin/env python3
"""Read-only proof that a later controller inspected an ambiguous wakeup's work.

The original POST remains unconfirmed. This never establishes current health,
absence of active runs, or permission to dispatch. A new wakeup must still pass
the existing fresh main/pause/history/cooldown/budget checks inside Actions.

The CLI reads downloaded run metadata and exact artifact ZIPs; it has no network
or mutation path. Callers must select each exact artifact from an authenticated,
complete run artifact inventory. Local ZIP validation does not prove remote
inventory completeness. The pure validator accepts preverified archive metadata.
"""
import argparse
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import re
import zipfile

import batch_watchdog as policy
from batch_publication_evidence import read_json_artifact

GATE = 'batch-watchdog-wakeup.yml'
CONTROLLER = 'batch-watchdog.yml'
SAFE_STATES = {'healthy', 'active', 'cooldown', 'grace', 'retry_budget', 'dispatched'}


class InvalidProof(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise InvalidProof(reason)


def digest_json(value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return hashlib.sha256(raw).hexdigest()


def revision(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[0-9a-f]{40}', value))


def run_identity(run, workflow, conclusion):
    require(isinstance(run, dict), 'invalid_run')
    require(type(run.get('id')) is int and run['id'] > 0 and
            type(run.get('run_attempt')) is int and run['run_attempt'] > 0,
            'invalid_run_identity')
    require(run.get('path') == '.github/workflows/' + workflow and
            run.get('head_branch') == 'main' and revision(run.get('head_sha')) and
            run.get('repository', {}).get('full_name') == policy.REPO and
            run.get('head_repository', {}).get('full_name') == policy.REPO,
            'untrusted_run')
    events = {'push', 'workflow_run', 'workflow_dispatch'}
    if workflow == CONTROLLER:
        events.add('schedule')
    require(run.get('status') == 'completed' and run.get('conclusion') == conclusion and
            run.get('event') in events,
            'incomplete_run')
    start, updated = policy.clock(run['run_started_at']), policy.clock(run['updated_at'])
    require(start <= updated, 'invalid_run_clock')
    # updated_at is only an upper bound, not an invented job completion timestamp.
    end = policy.clock(run['completed_at']) if run.get('completed_at') else updated
    require(start <= end <= updated, 'invalid_run_clock')
    return start, end


def inspection(value, workflow):
    require(isinstance(value, dict) and value.get('complete') is True and
            value.get('scope') == 'workflow' and value.get('workflow') == workflow and
            value.get('pageSize') == policy.RUN_PAGE_SIZE, 'incomplete_inspection')
    for key in ('pageBudget', 'pagesRead', 'expectedRuns', 'observedRuns', 'mainRuns'):
        require(type(value.get(key)) is int, 'invalid_inspection_counts')
    total = value['expectedRuns']
    require(0 <= value['mainRuns'] <= total == value['observedRuns'] and
            1 <= value['pageBudget'] <= policy.MAX_RUN_PAGES and
            1 <= value['pagesRead'] <= value['pageBudget'] and
            value['pagesRead'] == max(1, (total + policy.RUN_PAGE_SIZE - 1) // policy.RUN_PAGE_SIZE),
            'invalid_inspection_counts')


def archive_binding(proof, run, report, prefix):
    require(isinstance(proof, dict) and proof.get('archiveVerified') is True,
            'archive_unverified')
    require(proof.get('repository') == policy.REPO and
            proof.get('runId') == run['id'] and proof.get('runAttempt') == run['run_attempt'] and
            proof.get('runHeadSha') == run['head_sha'] and
            proof.get('artifactName') == f"{prefix}-{run['id']}-{run['run_attempt']}" and
            type(proof.get('artifactId')) is int and proof['artifactId'] > 0,
            'archive_provenance_mismatch')
    require(type(proof.get('archiveSize')) is int and 0 < proof['archiveSize'] <= 4_000_000 and
            proof.get('apiSize') == proof['archiveSize'] and
            isinstance(proof.get('archiveSha256'), str) and
            bool(re.fullmatch(r'[0-9a-f]{64}', proof['archiveSha256'])) and
            proof.get('apiDigest') == 'sha256:' + proof['archiveSha256'] and
            proof.get('reportCanonicalSha256') == digest_json(report),
            'archive_digest_mismatch')


def reconcile(pending, controller_run, controller_report, verification):
    """Return historical intent supersession, never original delivery success.

pending is {run: exact gate-attempt metadata, report: exact gate artifact JSON}.
verification contains gate/controller metadata returned by verify_local_archive.
An optional controller.auditedPolicyRevision records separately audited checkout
evidence; neither this field nor the immutable run head is a new dispatch permit.
"""
    result = {'schemaVersion': 1, 'state': 'unreconciled', 'intentSatisfied': False,
              'originalRequestOutcome': 'unconfirmed', 'authorizesDispatch': False,
              'currentHealthVerified': False, 'publicationVerified': False,
              'requiresFreshGuardedInspection': True}
    try:
        gate_run, gate = pending['run'], pending['report']
        gate_start, gate_end = run_identity(gate_run, GATE, 'failure')
        controller_start, controller_end = run_identity(controller_run, CONTROLLER, 'success')
        archive_binding(verification['gate'], gate_run, gate, 'batch-watchdog-wakeup')
        archive_binding(verification['controller'], controller_run, controller_report, 'batch-watchdog')
        require(type(gate.get('schemaVersion')) is int and gate['schemaVersion'] == 1 and
                gate.get('kind') == 'guarded_watchdog_wakeup' and
                gate.get('target') == CONTROLLER and gate.get('mode') == 'apply' and
                gate.get('state') == 'request_unknown' and gate.get('requestOutcome') == 'unconfirmed' and
                gate.get('requestAttempted') is True and gate.get('recoveryRequestSent') is False and
                gate.get('recheckedBeforeDispatch') is True and
                type(gate.get('runId')) is int and gate['runId'] == gate_run['id'] and
                type(gate.get('runAttempt')) is int and gate['runAttempt'] == gate_run['run_attempt'] and
                gate.get('runHeadSha') == gate_run['head_sha'] and revision(gate.get('policyRevision')) and
                gate.get('expectedHead') == gate['policyRevision'], 'invalid_pending_gate')
        requested = policy.clock(gate['requestAttemptedAt'])
        require(gate_start <= policy.clock(gate['checkedAt']) <= requested <= gate_end and
                requested < controller_start, 'successor_not_after_request')
        inspection(gate.get('inspection'), CONTROLLER)
        due_slots = gate.get('dueSlots')
        require(isinstance(due_slots, dict) and due_slots and
                set(due_slots) <= set(policy.SPECS) - {'production'}, 'invalid_pending_slots')
        for kind, value in due_slots.items():
            expected = policy.due_slot(kind, requested)
            require((value is None and expected is None) or
                    (value is not None and policy.clock(value) == expected), 'invalid_pending_slots')

        report = controller_report
        require(report.get('schemaVersion') == 2 and report.get('mode') == 'apply' and
                report.get('state') in {'checked', 'pending', 'attention'} and
                not any(report.get(key) for key in ('incidentError', 'incidentFailure', 'triggerError',
                                                   'triggerFailure', 'error', 'reasonCode')),
                'invalid_successor_report')
        checked = policy.clock(report['checkedAt'])
        require(controller_start <= checked <= controller_end and checked > requested,
                'invalid_successor_clock')
        rows = report.get('batches')
        require(isinstance(rows, list) and len(rows) == len(policy.SPECS) and
                all(isinstance(row, dict) for row in rows) and
                {row.get('batch') for row in rows} == set(policy.SPECS), 'incomplete_successor_targets')
        covered = {}
        for row in rows:
            kind = row['batch']
            workflow = policy.SPECS[kind][0]
            require(row.get('workflow') == workflow and row.get('state') in SAFE_STATES and
                    not any(row.get(key) for key in ('error', 'reasonCode', 'inspectionError')) and
                    row.get('requestOutcome') != 'unconfirmed', 'successor_target_unresolved')
            row_checked = policy.clock(row['checkedAt'])
            require(checked <= row_checked <= controller_end, 'invalid_target_clock')
            inspection(row.get('inspection'), workflow)
            require(type(row.get('inspectedRuns')) is int and
                    row['inspectedRuns'] == row['inspection']['mainRuns'], 'invalid_inspection_counts')
            if row['state'] == 'active':
                active, latest = row.get('activeRuns'), row.get('latestAttempt')
                require(isinstance(active, list) and active and
                        all(type(ident) is int and ident > 0 for ident in active) and
                        len(set(active)) == len(active) and isinstance(latest, dict) and
                        type(latest.get('runId')) is int and latest['runId'] > 0 and
                        type(latest.get('attempt')) is int and latest['attempt'] > 0 and
                        latest.get('status') in policy.ACTIVE | {'completed'} and
                        latest.get('event') in {'push', 'schedule', 'workflow_run', 'workflow_dispatch'} and
                        policy.clock(latest['startedAt']) <= row_checked + timedelta(minutes=2) and
                        ((latest['runId'] in active) == (latest['status'] in policy.ACTIVE)) and
                        len(set(active) | {latest['runId']}) <= row['inspectedRuns'],
                        'invalid_active_run_evidence')
            if kind != 'production':
                due = policy.due_slot(kind, row_checked)
                require(due is not None and policy.clock(row.get('dueAt')) == due,
                        'invalid_successor_slot')
                original_due = due_slots.get(kind)
                if original_due is not None:
                    require(due >= policy.clock(original_due), 'successor_slot_regressed')
                covered[kind] = row['dueAt']
        require(report['state'] == policy.report_state(rows), 'invalid_successor_state')
        audited = verification['controller'].get('auditedPolicyRevision')
        require(audited is None or revision(audited), 'invalid_audited_revision')
        result.update(state='superseded_by_verified_controller', intentSatisfied=True,
                      originalGate={'runId': gate_run['id'], 'attempt': gate_run['run_attempt'],
                                    'requestAttemptedAt': gate['requestAttemptedAt'],
                                    'runHeadSha': gate_run['head_sha'], 'policyRevision': gate['policyRevision']},
                      successor={'runId': controller_run['id'], 'attempt': controller_run['run_attempt'],
                                 'event': controller_run['event'], 'checkedAt': report['checkedAt'],
                                 'runHeadSha': controller_run['head_sha'], 'auditedPolicyRevision': audited,
                                 'state': report['state'], 'coveredSlots': covered},
                      evidence={'gate': dict(verification['gate']), 'controller': dict(verification['controller'])})
    except InvalidProof as exc:
        result['reasonCode'] = str(exc)
    except (KeyError, TypeError, ValueError, AttributeError):
        result['reasonCode'] = 'malformed_reconciliation_evidence'
    return result


def verify_local_archive(run, artifact, raw, prefix):
    """Verify one exact ZIP, not completeness of the caller's remote inventory."""
    member = 'batch-watchdog-wakeup.json' if prefix == 'batch-watchdog-wakeup' else 'batch-watchdog.json'

    def local_getter(path, binary=False):
        if path == f"actions/runs/{run['id']}/artifacts?per_page=100" and not binary:
            return {'total_count': 1, 'artifacts': [artifact]}
        if path == f"actions/artifacts/{artifact['id']}/zip" and binary:
            return raw
        raise InvalidProof('unexpected_local_evidence_request')

    report = read_json_artifact(local_getter, run, prefix, member, max_archive=4_000_000)
    return report, {'repository': policy.REPO, 'runId': run['id'], 'runAttempt': run['run_attempt'],
                    'runHeadSha': run['head_sha'], 'artifactId': artifact['id'], 'artifactName': artifact['name'],
                    'apiDigest': artifact['digest'], 'apiSize': artifact['size_in_bytes'],
                    'archiveSize': len(raw), 'archiveSha256': hashlib.sha256(raw).hexdigest(),
                    'archiveVerified': True, 'reportCanonicalSha256': digest_json(report)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for kind in ('gate', 'controller'):
        for field in ('run', 'artifact', 'archive'):
            parser.add_argument('--' + kind + '-' + field, required=True, type=Path)
    parser.add_argument('--controller-policy-revision', help='Checkout revision separately verified in the job log')
    args = parser.parse_args(argv)
    try:
        reports, runs, verification = {}, {}, {}
        for kind, prefix in (('gate', 'batch-watchdog-wakeup'), ('controller', 'batch-watchdog')):
            runs[kind] = json.loads(getattr(args, kind + '_run').read_text())
            artifact = json.loads(getattr(args, kind + '_artifact').read_text())
            archive = getattr(args, kind + '_archive')
            require(0 < archive.stat().st_size <= 4_000_000, 'archive_size_invalid')
            reports[kind], verification[kind] = verify_local_archive(runs[kind], artifact, archive.read_bytes(), prefix)
        if args.controller_policy_revision:
            verification['controller']['auditedPolicyRevision'] = args.controller_policy_revision
        result = reconcile({'run': runs['gate'], 'report': reports['gate']},
                           runs['controller'], reports['controller'], verification)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile):
        result = {'schemaVersion': 1, 'state': 'unreconciled', 'intentSatisfied': False,
                  'reasonCode': 'local_archive_verification_failed',
                  'originalRequestOutcome': 'unconfirmed', 'authorizesDispatch': False,
                  'currentHealthVerified': False, 'publicationVerified': False,
                  'requiresFreshGuardedInspection': True}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result['state'] != 'superseded_by_verified_controller')


if __name__ == '__main__':
    raise SystemExit(main())
