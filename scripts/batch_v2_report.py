#!/usr/bin/env python3
"""Pure 72-hour V2 report from the validated append-only ledger. No network.

Only output_verified parent proof summaries contribute comparison results.
Missing observer executions remain explicit slots. Existing collected-but-not-
delivered data never becomes agreement or a successful worker receipt here.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
import argparse
import math
from pathlib import Path
import re

import batch_v2_core as core
from batch_v2_store import canonical, parse


def distribution(values):
    values = sorted(values)
    if not values:
        return {'count': 0, 'p50': None, 'p95': None, 'max': None}
    def percentile(p):
        return round(values[max(0, math.ceil(len(values) * p) - 1)], 3)
    return {'count': len(values), 'p50': percentile(.5), 'p95': percentile(.95),
            'max': round(values[-1], 3)}


def _proof_reference(state, repository):
    if state is None:
        return None
    owner = state.get('owner') or {}
    run_id, attempt = owner.get('runId'), owner.get('runAttempt')
    run_url = (f'https://github.com/{repository}/actions/runs/{run_id}/attempts/{attempt}'
               if type(run_id) is int and run_id > 0 and type(attempt) is int and attempt > 0 else None)
    output = state.get('output') if state['stage'] == 'output_verified' else None
    artifact = output.get('artifact') if isinstance(output, dict) else None
    valid = (isinstance(artifact, dict) and type(artifact.get('id')) is int and artifact['id'] > 0
             and artifact.get('runId') == run_id and artifact.get('runAttempt') == attempt
             and re.fullmatch(r'sha256:[0-9a-f]{64}', str(artifact.get('digest', '')))
             and type(artifact.get('size')) is int and artifact['size'] > 0
             and re.fullmatch(r'[0-9a-f]{40}', str(artifact.get('headSha', '')))
             and artifact.get('headSha') == owner.get('checkoutRevision'))
    return {'requestId': state['request']['requestId'], 'stage': state['stage'],
            'sourceKind': state['request']['sourceKind'], 'epochId': state['request']['epochId'],
            'runId': run_id, 'runAttempt': attempt, 'runUrl': run_url,
            'outputVerifiedAt': state.get('outputVerifiedAt'),
            'artifactReferenceComplete': bool(valid),
            'artifactId': artifact['id'] if valid else None,
            'artifactDigest': artifact['digest'] if valid else None,
            'artifactUrl': (f'https://github.com/{repository}/actions/runs/{run_id}/artifacts/{artifact["id"]}'
                            if valid else None),
            'payloadSha256': output.get('payloadSha256') if isinstance(output, dict) else None}


def _expected(status, at):
    if status['firstVerifiedCycleAt'] is None:
        return []
    start, end = core.clock(status['firstVerifiedCycleAt']), core.clock(status['windowEndsAt'])
    cutoff = min(at, end)
    cursor = start.replace(minute=0, second=0, microsecond=0)
    rows = []
    while cursor < end and cursor + core.GRACE <= cutoff:
        rows.append({'dueAt': core.stamp(cursor),
                     'intersectionStartAt': core.stamp(max(start, cursor)),
                     'intersectionEndAt': core.stamp(min(end, cursor + timedelta(hours=1))),
                     'captureExpected': core.due_slot('capture', cursor) is not None})
        cursor += timedelta(hours=1)
    return rows


def build_report(ledger, at):
    at = core.clock(core.stamp(at))
    status = core.trial_status(ledger, at)
    states = core.materialize(ledger)
    repository = ledger['trial']['repository']
    expected = _expected(status, at)
    slots = []
    agreement = Counter({'match': 0, 'mismatch': 0, 'unavailable': 0,
                         'incomplete': 0, 'not_applicable': 0})
    stages = {batch: Counter() for batch in ('inspection', 'capture')}
    latencies = {batch: {key: [] for key in ('received', 'executing', 'output_verified')}
                 for batch in ('inspection', 'capture')}
    late = Counter()
    decisions = {'matches': 0, 'mismatches': 0, 'verifiedSummaries': 0, 'missingVerifiedSummaries': 0,
                 'inspectionErrors': 0}
    incomplete_references = 0
    additional_claims = 0
    verified_window_writes = 0
    cycles = {row['event']['requestId'] for row in ledger['events']
              if row['event']['type'] == 'cycle_verified'}
    indexed = {}
    for state in states.values():
        req = state['request']
        if req['batch'] in ('inspection', 'capture') and req['sourceKind'] == 'trial_live':
            key = (req['batch'], core.stamp(req['dueAt']))
            core.require(key not in indexed, 'duplicate_report_operation')
            indexed[key] = state
    for slot in expected:
        due = core.clock(slot['dueAt'])
        row = dict(slot)
        parent = indexed.get(('inspection', slot['dueAt']))
        child = indexed.get(('capture', slot['dueAt'])) if slot['captureExpected'] else None
        for batch, state in (('inspection', parent), ('capture', child)):
            if batch == 'capture' and not slot['captureExpected']:
                row[batch] = {'stage': 'scheduled_night_pause'}
                continue
            stage = state['stage'] if state else 'missing'
            stages[batch][stage] += 1
            row[batch] = _proof_reference(state, repository) if state else {'stage': 'missing'}
            if state is None:
                continue
            if stage == 'output_verified' and not row[batch]['artifactReferenceComplete']:
                incomplete_references += 1
            created = core.clock(state['request']['createdAt'])
            claims = [event for event in state['history'] if event['type'] == 'received']
            additional_claims += max(0, len(claims) - 1)
            for phase in latencies[batch]:
                occurrence = next((event for event in state['history'] if event['type'] == phase), None)
                if occurrence is not None:
                    latency = (core.clock(occurrence['at']) - created).total_seconds()
                    core.require(latency >= 0, 'negative_report_latency')
                    latencies[batch][phase].append(latency)
            row[batch]['outputAfterSlotEnd'] = (stage == 'output_verified' and
                                               core.clock(state['outputVerifiedAt']) >= due + timedelta(hours=1))
            late[batch] += int(row[batch]['outputAfterSlotEnd'])
        summary = (parent['output'].get('summary') if parent and parent['stage'] == 'output_verified'
                   and isinstance(parent.get('output'), dict) else None)
        if isinstance(summary, dict):
            # The core has checked equality with the collected summary. Only
            # the exact verified output proof is used for this aggregation.
            decisions['verifiedSummaries'] += 1
            decisions['matches'] += summary['decisionMatches']
            decisions['mismatches'] += summary['decisionMismatches']
            decisions['inspectionErrors'] += summary['inspectionErrors']
            verified_window_writes += summary['productionWriteCalls']
            row['comparisonEvidence'] = 'verified_output_summary'
            row['inspectionComplete'] = summary['inspectionComplete']
            row['decisionMatches'] = summary['decisionMatches']
            row['decisionMismatches'] = summary['decisionMismatches']
            row['dataAgreement'] = dict(summary['dataAgreement'])
        else:
            decisions['missingVerifiedSummaries'] += 1
            row['comparisonEvidence'] = 'missing_verified_output_summary'
            row['inspectionComplete'] = False
            row['decisionMatches'] = row['decisionMismatches'] = None
            row['dataAgreement'] = {'state': 'unavailable' if slot['captureExpected'] else 'not_applicable',
                                    'chartsCompared': 0, 'rowsCompared': 0}
        agreement[row['dataAgreement']['state']] += 1
        row['cycleVerified'] = bool(parent and parent['request']['requestId'] in cycles)
        slots.append(row)
    ready = bool(status['observationWindowComplete'] and not incomplete_references
                 and decisions['missingVerifiedSummaries'] == 0)
    return {'schemaVersion': 2, 'kind': 'batch_v2_72h_report', 'trialId': status['trialId'],
            'repository': repository, 'generatedAt': core.stamp(at), 'ledgerHead': ledger['head'],
            'window': {'t0': status['firstVerifiedCycleAt'], 'endsAt': status['windowEndsAt'],
                       'hours': 72, 'started': status['firstVerifiedCycleAt'] is not None,
                       'elapsed': status['observationWindowElapsed'],
                       'slotConvention': 'hour_buckets_intersecting_fixed_window_after_five_minute_grace',
                       'expectedInspectionSlots': len(expected),
                       'expectedCaptureSlots': sum(slot['captureExpected'] for slot in expected)},
            'code': {'currentEpoch': status['currentEpoch'], 'epochs': status['epochs'],
                     'materialChangeAfterStart': status['materialChangeAfterStart'],
                     't0Reset': False},
            'scope': {'liveCollector': 'capture', 'decisionComparisonBatches': list(core.BATCHES),
                      'otherLiveWorkerReceipts': 0, 'productionPublicationTested': False,
                      'comparisonEvidence': 'verified_parent_proof_summaries_without_archive_fetches'},
            'counts': {'stages': {key: dict(value) for key, value in stages.items()},
                       'dataAgreement': dict(agreement), 'decisions': decisions,
                       'lateOutputs': dict(late), 'incompleteArtifactReferences': incomplete_references,
                       'additionalClaimAttempts': additional_claims,
                       'duplicateJournalOperationKeys': 0, 'duplicateDeliveryAttemptsObservable': False,
                       'retainedFailureEvents': status['failureCount'],
                       'unresolvedRequests': len(status['unresolvedRequests']),
                       'deliveryUnknownRequests': len(status['deliveryUnknownRequests'])},
            'latencySeconds': {'method': 'nearest_rank_percentile_from_request_createdAt_to_first_stage',
                **{batch: {phase: distribution(values) for phase, values in phases.items()}
                   for batch, phases in latencies.items()}},
            'failureEvents': status['failureEvents'], 'firstFailures': status['firstFailures'],
            'unresolvedStages': status['unresolvedStages'], 'comparisonProblems': status['comparisonProblems'],
            'writeIsolation': {'productionActionsAuthorized': 0,
                               'reportedProductionWriteCalls': status['reportedProductionWriteCalls'],
                               'verifiedWindowReportedWriteCalls': verified_window_writes,
                               'productionWritesExternallyVerified': False},
            'observationCoverageComplete': status['observationCoverageComplete'],
            'observationWindowComplete': ready, 'readyForCutover': False, 'requiresReview': True,
            'existingSevenDayEvaluationChanged': False, 'slots': slots}


def compact(report):
    return {key: report[key] for key in ('schemaVersion', 'trialId', 'generatedAt', 'ledgerHead',
             'window', 'code', 'scope', 'counts', 'latencySeconds', 'writeIsolation',
             'observationCoverageComplete', 'observationWindowComplete', 'readyForCutover', 'requiresReview')}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ledger', required=True)
    parser.add_argument('--at')
    parser.add_argument('--output')
    args = parser.parse_args(argv)
    ledger = parse(Path(args.ledger).read_bytes())
    at = core.clock(args.at) if args.at else datetime.now(timezone.utc)
    report = build_report(ledger, at)
    if args.output:
        Path(args.output).write_bytes(canonical(report))
    print(canonical(compact(report)).decode(), end='')


if __name__ == '__main__':
    main()
