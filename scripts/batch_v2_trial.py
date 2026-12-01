#!/usr/bin/env python3
"""Isolated V2 shadow observer. This module never authorizes production work.

The only live source read is the existing public Melon parser. Its result is
re-enveloped as a V2-only document; neither the name nor the schema is eligible
for V1 capture recovery. GitHub observations are GET-only, bounded, and retain
the original artifact provenance. Durable receipts and artifact verification
are separate phases so a green local process cannot masquerade as delivery.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import zipfile

import batch_watchdog as baseline
from batch_publication_evidence import (ArtifactUnavailable, EvidenceUnavailable,
                                        capture_summary, read_json_artifact)

UTC = timezone.utc
REPOSITORY = 'seirian/isegye-idol-fansite'
WORKFLOW = 'batch-v2-trial.yml'
ARTIFACT_PREFIX = 'batch-v2-shadow'
CAPTURE_FILE = 'batch-v2-capture.json'
REPORT_FILE = 'batch-v2-report.json'
RECEIPT_FILE = 'batch-v2-receipt.json'
BATCHES = tuple(baseline.SPECS)
CHARTS = ('melon_top100', 'melon_hot100')
MAX_API_CALLS = 200
MAX_ARCHIVE_BYTES = 8_000_000
MAX_OUTPUT_BYTES = 1_000_000
PAUSE_MAX_AGE = timedelta(minutes=10)
HEX = re.compile(r'[0-9a-f]{64}')
CODE = re.compile(r'[a-zA-Z0-9_]{1,80}')


class TrialError(ValueError):
    """Safe reason code only; do not include source content or credentials."""


def clock(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise TrialError('timezone_required')
        return value.astimezone(UTC)
    return baseline.clock(value)


def utcnow():
    return datetime.now(UTC)


def encoded(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False,
                       separators=(',', ':'), allow_nan=False) + '\n').encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def strict_json(raw):
    def pairs(values):
        obj = {}
        for key, value in values:
            if key in obj:
                raise TrialError('duplicate_json_key')
            obj[key] = value
        return obj
    def constant(_):
        raise TrialError('invalid_json_constant')
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def safe_reason(exc):
    reason = getattr(exc, 'reason_code', None) or str(exc)
    return reason if isinstance(reason, str) and CODE.fullmatch(reason) else type(exc).__name__


def _safe_code(value):
    return value if isinstance(value, str) and CODE.fullmatch(value) else 'unknown_error'


class ReadOnlyClient:
    """An allowlist at the transport boundary, including injected transports.

    All attempted non-GET calls fail before transport. Successful gh response
    headers provide rate-limit diagnostics; a transport may return (body,meta)
    to expose the same information. No response body or URL is logged publicly.
    """
    def __init__(self, transport=None, max_calls=MAX_API_CALLS, budget=None, critical=False):
        if type(max_calls) is not int or not 1 <= max_calls <= MAX_API_CALLS:
            raise TrialError('invalid_api_budget')
        self.transport = transport
        self.max_calls = max_calls
        self.calls = self.rejected_mutations = self.rejected_paths = 0
        self.binary_bytes = 0
        self.rate_samples = []
        self.paths = []
        self.budget, self.critical = budget, critical

    @staticmethod
    def allowed(path):
        workflows = '|'.join(re.escape(value[0]) for value in baseline.SPECS.values())
        return (path == 'git/ref/heads/main' or bool(re.fullmatch(
            rf'actions/workflows/({workflows})/runs\?per_page=100&page=([1-9]|1[0-9]|20)', path))
            or bool(re.fullmatch(r'actions/runs/[1-9][0-9]*(?:/attempts/[1-9][0-9]*)?', path))
            or bool(re.fullmatch(r'actions/runs/[1-9][0-9]*/artifacts\?per_page=100(?:&page=(?:[1-9]|10))?', path))
            or bool(re.fullmatch(r'actions/artifacts/[1-9][0-9]*(?:/zip)?', path)))

    def _request(self, path, binary):
        args = ['gh', 'api', '--include', '--method', 'GET', 'repos/' + REPOSITORY + '/' + path]
        try:
            result = subprocess.run(args, capture_output=True, timeout=70)
        except subprocess.TimeoutExpired:
            raise baseline.GitHubAPIError('github_timeout') from None
        except OSError:
            raise baseline.GitHubAPIError('github_request_failed') from None
        limit = MAX_ARCHIVE_BYTES if binary else 2_000_000
        if len(result.stdout) > limit + baseline.MAX_HTTP_HEADERS:
            raise TrialError('github_response_too_large')
        if result.returncode and not result.stdout.startswith(b'HTTP/'):
            raise baseline.GitHubAPIError('github_request_failed')
        raw, diagnostics = baseline.http_response(result.stdout)
        if result.returncode or not 200 <= diagnostics['httpStatus'] < 300:
            raise baseline.GitHubAPIError('github_http_error', api_diagnostics=diagnostics)
        if len(raw) > limit:
            raise TrialError('github_response_too_large')
        return (raw if binary else strict_json(raw or b'{}')), diagnostics

    def __call__(self, path, method='GET', payload=None, binary=False):
        if method != 'GET' or payload is not None:
            self.rejected_mutations += 1
            raise TrialError('read_only_transport')
        if not isinstance(path, str) or not self.allowed(path):
            self.rejected_paths += 1
            raise TrialError('endpoint_not_allowed')
        if self.calls >= self.max_calls:
            raise baseline.InspectionError('inspection_budget_exceeded', 'V2 shared API budget exceeded')
        if binary != path.endswith('/zip'):
            raise TrialError('unexpected_binary_response')
        if self.budget is not None:
            self.budget.take('read', critical=self.critical)
        self.calls += 1
        self.paths.append(path)
        try:
            result = (self.transport(path, method='GET', payload=None, binary=binary)
                      if self.transport else self._request(path, binary))
        except Exception as exc:
            self._record_rate(getattr(exc, 'api_diagnostics', {}))
            raise
        if isinstance(result, tuple) and len(result) == 2 and isinstance(result[1], dict):
            value, diagnostics = result
            self._record_rate(diagnostics)
        else:
            value = result
        if binary:
            if not isinstance(value, bytes) or not 0 < len(value) <= MAX_ARCHIVE_BYTES:
                raise TrialError('invalid_archive_response')
            self.binary_bytes += len(value)
        return value

    def _record_rate(self, metadata):
        if not isinstance(metadata, dict):
            return
        row = {key: value for key, value in metadata.items()
               if key in ('httpStatus', 'rateLimitLimit', 'rateLimitRemaining',
                          'rateLimitReset', 'retryAfterSeconds')
               and type(value) is int and value >= 0}
        if row:
            self.rate_samples.append(row)
            if self.budget is not None:
                keys = {'rateLimitLimit': 'x-ratelimit-limit', 'rateLimitRemaining': 'x-ratelimit-remaining',
                        'rateLimitReset': 'x-ratelimit-reset', 'retryAfterSeconds': 'retry-after'}
                headers = {keys[key]: str(value) for key, value in row.items() if key in keys}
                if row.get('httpStatus') == 429 and 'retry-after' not in headers:
                    headers['retry-after'] = '60'
                self.budget.record_rate(headers)

    def summary(self):
        remaining = [r['rateLimitRemaining'] for r in self.rate_samples if 'rateLimitRemaining' in r]
        return {'scope': 'runner_github_read_transport', 'calls': self.calls,
                'maxCalls': self.max_calls, 'bytesDownloaded': self.binary_bytes,
                'rateHeaderSamples': len(self.rate_samples),
                'minimumRateRemaining': min(remaining) if remaining else None,
                'productionWriteCalls': 0, 'deniedMutationAttempts': self.rejected_mutations,
                'deniedEndpointAttempts': self.rejected_paths,
                'artifactUploadIncluded': False, 'ledgerCASIncluded': False,
                'sharedBudget': self.budget.snapshot() if self.budget is not None else None}


class RecordingGetter:
    """Keep validated read inputs in memory for an independent facts adapter.

    Mutable listings are not reused for another inspection. replay() only
    reconstructs facts for the exact inspection that has just completed.
    """
    def __init__(self, getter):
        self.getter = getter
        self.responses = {}

    def __call__(self, path, method='GET', payload=None, binary=False):
        value = self.getter(path, method=method, payload=payload, binary=binary)
        self.responses[(path, binary)] = deepcopy(value)
        return value

    def replay(self, path, method='GET', payload=None, binary=False):
        if method != 'GET' or payload is not None or (path, binary) not in self.responses:
            raise TrialError('unrecorded_evidence_read')
        return deepcopy(self.responses[(path, binary)])

    def runs(self, filename):
        prefix = 'actions/workflows/' + filename + '/runs?'
        return [deepcopy(run) for (path, binary), response in self.responses.items()
                if not binary and path.startswith(prefix)
                for run in response.get('workflow_runs', []) if run.get('head_branch') == 'main']


def validate_pauses(document, config, at, owner=None):
    """A missing scope/value is unknown. Missing repository vars are not false."""
    if (not isinstance(document, dict) or document.get('schemaVersion') != 1
            or document.get('repository') != config['repository']):
        raise TrialError('pause_provenance_unknown')
    checked = clock(document['checkedAt'])
    if not -timedelta(seconds=30) <= at - checked <= PAUSE_MAX_AGE:
        raise TrialError('pause_evidence_stale')
    provenance = document.get('provenance', {})
    if (provenance.get('source') != 'github-actions-environment-variables'
            or provenance.get('environment') != 'production'
            or provenance.get('deployment') is not False
            or provenance.get('repositoryScopeChecked') is not True):
        raise TrialError('pause_provenance_unknown')
    if owner is not None and any(provenance.get(key) != owner[owner_key] for key, owner_key in
                                 (('runId', 'runId'), ('runAttempt', 'runAttempt'), ('headSha', 'checkoutRevision'))):
        raise TrialError('pause_run_identity_mismatch')
    payload = document.get('pauses', {})
    if not isinstance(payload, dict):
        raise TrialError('invalid_pause_values')
    values = {'trial': payload.get('trial'), 'global': payload.get('global')}
    batches = payload.get('batches', {})
    if not isinstance(batches, dict):
        raise TrialError('invalid_pause_values')
    values['batches'] = {kind: batches.get(kind) for kind in BATCHES}
    if any(value is not None and type(value) is not bool for value in
           [values['trial'], values['global'], *values['batches'].values()]):
        raise TrialError('invalid_pause_values')
    return values


@contextmanager
def baseline_pause_environment(global_pause, batch_pause, kind):
    # inspect_batch is the only imported operational entry point. It reads env
    # pauses; the independent planner below additionally keeps unknown values.
    names = {'PRODUCTION_PAUSED': global_pause}
    variable = baseline.SPECS[kind][2]
    names[variable] = (global_pause is True or batch_pause is True) if variable == 'PRODUCTION_PAUSED' else batch_pause
    before = {key: os.environ.get(key) for key in names}
    try:
        for key, value in names.items():
            os.environ[key] = 'true' if value is True else 'false'
        yield
    finally:
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def validated_health(kind, row, recorder, at):
    """Derive health from original evidence, never from baseline state=healthy."""
    due = clock(row['dueAt']) if row.get('dueAt') else None
    if kind == 'production':
        # The trusted validator has already resolved an exact older publication
        # attempt when a monitor-only rerun references it. The latest run list
        # need not contain that older attempt as a separate item.
        return row.get('publicationVerified') is True and due is not None, None
    run = next((r for r in recorder.runs(baseline.SPECS[kind][0])
                if r['id'] == row.get('evidenceRun') and r['run_attempt'] == row.get('evidenceAttempt')), None)
    if run is None or due is None:
        return False, None
    if kind == 'capture':
        data = original_capture(recorder, run)
        proof = capture_summary(data, run, due, at)
        return proof['currentComplete'], data
    if kind == 'catalog':
        return baseline.recent(run.get('run_started_at'), due, at), None
    filename, prefix, _ = baseline.SPECS[kind]
    files = baseline.artifact_files(run, prefix, filename, recorder.replay)
    return baseline.evidence_ok(kind, files, due, at), None


def original_capture(recorder, run):
    options = {'max_archive': 150_000, 'max_member': 100_000}
    try:
        return read_json_artifact(recorder.replay, run, 'melon-chart-capture',
                                  'melon-chart-capture.json', **options)
    except ArtifactUnavailable:
        return read_json_artifact(recorder.replay, run, 'melon-chart-capture',
                                  'melon-chart-capture.json', fixed_name=True, **options)


def inspect_facts(kind, config, pauses, at, getter):
    recorder = RecordingGetter(getter)
    global_pause, batch_pause = pauses['global'], pauses['batches'].get(kind)
    facts = {'repository': config['repository'], 'trialId': config['trialId'],
             'policyRevision': config['policyRevision'], 'codeRevision': config['codeRevision'],
             'mainRevision': None, 'observedAt': at.isoformat(),
             'historyComplete': False, 'provenanceVerified': False,
             'globalPaused': global_pause, 'batchPaused': batch_pause, 'runs': [], 'outcome': None}
    try:
        with baseline_pause_environment(global_pause, batch_pause, kind):
            row = baseline.inspect_batch(kind, at, recorder)
        history_complete = row.get('inspection', {}).get('complete') is True
        runs = recorder.runs(baseline.SPECS[kind][0]) if history_complete else []
        due = clock(row['dueAt']) if row.get('dueAt') else None
        facts.update(historyComplete=history_complete, provenanceVerified=history_complete,
                     mainRevision=row.get('expectedHead'))
        facts['runs'] = [{'batch': kind, 'sourceKind': 'v1_observation', 'runId': run['id'],
                          'runAttempt': run['run_attempt'], 'startedAt': baseline.started(run).isoformat(),
                          'status': run['status'], 'event': run.get('event'),
                          'dueAt': None, 'requestId': None} for run in runs]
        try:
            good, captured = validated_health(kind, row, recorder, at)
        except EvidenceUnavailable:
            good, captured = False, None
        if row.get('failureEvidence') and row.get('state') in (
                'blocked_permanent', 'blocked_dependency', 'request_unknown', 'inspection_failed'):
            facts['recoveryBlock'] = {'state': row['state'], 'reasonCode': _safe_code(row.get('reasonCode')),
                                       'provenanceVerified': True}
        if good:
            # A full current-hour capture proves observation, not publication.
            # Catalog's legacy timestamp-only success is deliberately not
            # promoted to a read-back verified outcome for V2.
            if kind != 'catalog':
                pub = row.get('publicationEvidence', {})
                readback = (row.get('observationEvidence', {}).get('checkedAt') if kind == 'capture'
                            else pub.get('verifiedAt') if kind == 'production' else pub.get('readbackAt'))
                explicit = kind != 'schedule' or row.get('readbackEvidence') == 'explicit'
                if readback is not None and explicit:
                    facts['outcome'] = {'scope': 'v1_artifact' if kind == 'capture' else 'v1_production',
                                    'sourceKind': 'v1_observation', 'provenanceVerified': True,
                                    'allSourcesComplete': True, 'dueAt': due.isoformat(),
                                    'readbackVerified': True, 'readbackAt': readback}
                    if kind == 'production':
                        facts['outcome']['commit'] = row.get('expectedHead')
                else:
                    facts['outcomeUncertainty'] = 'readback_clock_not_reported'
        if global_pause is None or batch_pause is None:
            row = {**row, 'observedState': row.get('state'), 'state': 'pause_unknown'}
        return facts, row, recorder, captured
    except Exception as exc:
        row = {'batch': kind, 'state': 'inspection_failed', 'checkedAt': at.isoformat(),
               'reasonCode': safe_reason(exc)}
        info = getattr(exc, 'inspection', None)
        if isinstance(info, dict):
            row['inspection'] = {key: value for key, value in info.items()
                                 if key in ('pagesRead', 'expectedRuns', 'observedRuns', 'complete')}
        return facts, row, recorder, None


def normalized_rows(chart):
    rows = chart.get('rows') if isinstance(chart, dict) else None
    if not isinstance(rows, list) or len(rows) != 100:
        raise TrialError('incomplete_chart')
    result = {}
    for row in rows:
        if (not isinstance(row, list) or len(row) != 2
                or not isinstance(row[0], str) or not re.fullmatch(r'[0-9]{1,12}', row[0])
                or type(row[1]) is not int or not 1 <= row[1] <= 100 or row[0] in result):
            raise TrialError('invalid_chart_row')
        result[row[0]] = row[1]
    if set(result.values()) != set(range(1, 101)):
        raise TrialError('invalid_chart_ranks')
    return sorted(result.items(), key=lambda pair: pair[0])


def compare_charts(v2, v1, run=None, artifact=None):
    """Compare exact-source-hour normalized rows; absence is never agreement."""
    result = {'state': 'unavailable', 'scope': 'same_hour_original_capture_tables',
              'sourceKind': 'v1_observation', 'chartsCompared': 0, 'rowsCompared': 0,
              'charts': {}}
    if v1 is None or v2 is None:
        return result
    for kind in CHARTS:
        a, b = v2.get('charts', {}).get(kind), v1.get('charts', {}).get(kind)
        if a is None or b is None:
            result['charts'][kind] = {'state': 'unavailable'}
            continue
        if clock(a['sourceAt']) != clock(b['sourceAt']) or clock(a['sourceAt']) != clock(v2['dueAt']):
            result['charts'][kind] = {'state': 'different_source_hour',
                                      'v2SourceAt': a['sourceAt'], 'v1SourceAt': b['sourceAt']}
            continue
        aa, bb = normalized_rows(a), normalized_rows(b)
        left, right = dict(aa), dict(bb)
        mismatches = sum(left.get(key) != right.get(key) for key in set(left) | set(right))
        result['charts'][kind] = {'state': 'match' if aa == bb else 'mismatch',
                                  'sourceAt': a['sourceAt'], 'rowsCompared': 100,
                                  'differentSongRankPairs': mismatches,
                                  'v2Sha256': digest(encoded(aa)), 'v1Sha256': digest(encoded(bb))}
        result['chartsCompared'] += 1
        result['rowsCompared'] += 100
    states = [row['state'] for row in result['charts'].values()]
    result['state'] = ('mismatch' if 'mismatch' in states else 'match' if states == ['match', 'match']
                       else 'incomplete' if result['chartsCompared'] else 'unavailable')
    if run is not None:
        result['v1Run'] = {'runId': run['id'], 'runAttempt': run['run_attempt'],
                           'commit': run['head_sha']}
    if artifact is not None:
        result['v1Artifact'] = {key: artifact[key] for key in ('id', 'digest', 'size_in_bytes')}
    return result


def v2_capture_document(raw, config, request, owner, at):
    """Validate the reused parser result, then remove every V1 import marker."""
    due = clock(request['dueAt'])
    fake_run = {'id': owner['runId'], 'run_attempt': owner['runAttempt'],
                'run_started_at': at.isoformat()}
    capture_summary(raw, fake_run, due, at)
    if clock(raw['checkedAt']).replace(minute=0, second=0, microsecond=0) != due:
        raise TrialError('capture_slot_changed')
    result = {'schemaVersion': 2, 'documentType': 'batch_v2_shadow_capture',
              'repository': config['repository'], 'workflow': WORKFLOW,
              'trialBranch': config['trialBranch'], 'trialId': config['trialId'],
              'requestId': request['requestId'], 'runId': owner['runId'],
              'runAttempt': owner['runAttempt'], 'codeRevision': request['codeRevision'],
              'policyRevision': request['policyRevision'], 'dueAt': due.isoformat(),
              'checkedAt': raw['checkedAt'], 'sourceKind': 'trial_live',
              'productionPublished': False, 'status': raw['status'],
              'charts': deepcopy(raw['charts']),
              'errors': {key: _safe_code(value) for key, value in raw.get('errorClasses', raw.get('errors', {})).items()
                         if key in CHARTS}}
    return result


def validate_v2_capture(data, config, request, owner):
    expected = {'schemaVersion': 2, 'documentType': 'batch_v2_shadow_capture',
                'repository': config['repository'], 'workflow': WORKFLOW,
                'trialBranch': config['trialBranch'], 'trialId': config['trialId'],
                'requestId': request['requestId'], 'runId': owner['runId'],
                'runAttempt': owner['runAttempt'], 'codeRevision': request['codeRevision'],
                'policyRevision': request['policyRevision'], 'sourceKind': 'trial_live',
                'productionPublished': False}
    if (not isinstance(data, dict) or any(data.get(key) != value for key, value in expected.items())
            or data.get('status') != 'complete' or set(data.get('charts', {})) != set(CHARTS)
            or 'sourceType' in data or clock(data['dueAt']) != clock(request['dueAt'])):
        raise TrialError('invalid_v2_capture_provenance')
    checked, due = clock(data['checkedAt']), clock(request['dueAt'])
    if not due + timedelta(minutes=5) <= checked < due + timedelta(hours=1):
        raise TrialError('invalid_v2_capture_clock')
    for kind, chart in data['charts'].items():
        from batch_publication_evidence import CAPTURE_SOURCES
        if (chart.get('source') != CAPTURE_SOURCES[kind] or clock(chart['sourceAt']) != due
                or not HEX.fullmatch(str(chart.get('responseSha256', '')))):
            raise TrialError('invalid_v2_chart_source')
        normalized_rows(chart)
    return data


def verified_artifact(getter, config, owner, artifact_id, artifact_name, expected_digest):
    """Re-download the exact uploaded artifact and validate archive membership."""
    if (type(artifact_id) is not int or artifact_id <= 0
            or artifact_name != f"{ARTIFACT_PREFIX}-{owner['runId']}-{owner['runAttempt']}"
            or not re.fullmatch(r'sha256:[0-9a-f]{64}', str(expected_digest))):
        raise TrialError('invalid_artifact_reference')
    run = getter(f"actions/runs/{owner['runId']}/attempts/{owner['runAttempt']}")
    if (run.get('id') != owner['runId'] or run.get('run_attempt') != owner['runAttempt']
            or run.get('head_branch') != config['trialBranch']
            or run.get('head_sha') != owner['checkoutRevision']
            or run.get('repository', {}).get('full_name') != config['repository']
            or run.get('head_repository', {}).get('full_name') != config['repository']
            or run.get('path') != '.github/workflows/' + WORKFLOW or run.get('event') != 'push'):
        raise TrialError('untrusted_trial_run')
    artifact = getter(f'actions/artifacts/{artifact_id}')
    provenance = artifact.get('workflow_run', {})
    if (artifact.get('id') != artifact_id or artifact.get('name') != artifact_name
            or artifact.get('expired') is not False or artifact.get('digest') != expected_digest
            or type(artifact.get('size_in_bytes')) is not int
            or not 0 < artifact['size_in_bytes'] <= MAX_ARCHIVE_BYTES
            or provenance.get('id') != owner['runId']
            or provenance.get('head_branch') != config['trialBranch']
            or provenance.get('head_sha') != owner['checkoutRevision']):
        raise TrialError('untrusted_trial_artifact')
    raw = getter(f'actions/artifacts/{artifact_id}/zip', binary=True)
    if len(raw) != artifact['size_in_bytes'] or 'sha256:' + digest(raw) != expected_digest:
        raise TrialError('trial_artifact_checksum_mismatch')
    members = {}
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        if (not 2 <= len(infos) <= 3 or sum(row.file_size for row in infos) > MAX_OUTPUT_BYTES
                or set(row.filename for row in infos) - {CAPTURE_FILE, REPORT_FILE, RECEIPT_FILE}):
            raise TrialError('unexpected_trial_artifact_members')
        for row in infos:
            if (row.filename in members or stat.S_ISLNK(row.external_attr >> 16)
                    or not 0 < row.file_size <= MAX_OUTPUT_BYTES or row.is_dir()):
                raise TrialError('unsafe_trial_artifact_member')
            members[row.filename] = archive.read(row)
            strict_json(members[row.filename])
    if REPORT_FILE not in members or RECEIPT_FILE not in members:
        raise TrialError('incomplete_trial_artifact')
    return artifact, members


class Journal:
    """CAS + exact durable readback before any claimed work starts."""
    def __init__(self, config, store):
        import batch_v2_core as core
        self.config, self.store = core.normalize_config(config), store
        self.path = f"trials/{config['trialId']}/ledger.json"

    def load(self):
        import batch_v2_core as core
        ledger, revision = self.store.load_json(self.path)
        if ledger is None or ledger.get('trial') != self.config:
            raise TrialError('trial_ledger_config_mismatch')
        states = core.materialize(ledger)
        return ledger, revision, states

    def append(self, event):
        import batch_v2_core as core
        from batch_v2_store import StoreConflict
        for retry in range(3):
            ledger, revision, _ = self.load()
            candidate = core.append_event(ledger, event, ledger['head'])
            if candidate == ledger:
                return self.load()
            record = candidate['events'][-1]
            try:
                self.store.compare_and_swap_json(self.path, candidate, revision)
            except StoreConflict:
                if retry == 2:
                    raise
                continue
            except Exception:
                # An ambiguous mutation is never repeated. Only the identical
                # proposed event and chain hash can resolve an acknowledged loss.
                found, _, _ = self.load()
                if not any(row == record for row in found['events']):
                    raise
            durable, remote_revision, states = self.load()
            if not any(row == record for row in durable['events']):
                raise TrialError('durable_event_readback_mismatch')
            return durable, remote_revision, states
        raise TrialError('ledger_conflict_budget_exceeded')

    def event(self, request, stage, at, owner=None, evidence=None, reason=None, attempt=1):
        import batch_v2_core as core
        return self.append(core.make_event(request, stage, at, owner=owner, attempt=attempt,
                                           evidence=evidence, reason=reason))


def current_control(store, config):
    control, _ = store.load_json(f"trials/{config['trialId']}/control.json")
    if (not isinstance(control, dict) or control.get('schemaVersion') != 1
            or control.get('trialId') != config['trialId']
            or type(control.get('paused')) is not bool or type(control.get('stopRequested')) is not bool):
        raise TrialError('trial_control_unknown')
    return control


def execution_pauses(document, config, owner, store, at, batch):
    pauses = validate_pauses(document, config, at, owner)
    control = current_control(store, config)
    if control['paused'] or control['stopRequested'] or pauses['trial'] is True:
        raise TrialError('trial_paused')
    if pauses['trial'] is not False or pauses['global'] is None:
        raise TrialError('pause_state_unknown')
    if pauses['global']:
        raise TrialError('paused')
    if batch == 'capture':
        relevant = (pauses['batches'].get('capture'), pauses['batches'].get('albums'))
        if any(value is True for value in relevant):
            raise TrialError('paused')
        if any(value is not False for value in relevant):
            raise TrialError('pause_state_unknown')
    return pauses


def start_request(journal, request, owner, pause_document, now):
    """Returns False for an already started request, without replaying effects."""
    import batch_v2_core as core
    at = clock(now())
    core.validate_request(request, journal.config)
    if request['codeRevision'] != journal.config['codeRevision'] or request['policyRevision'] != journal.config['policyRevision']:
        raise TrialError('request_revision_changed')
    ledger, _, states = journal.load()
    state = states.get(request['requestId'])
    if state is None:
        ledger, _, states = journal.event(request, 'requested', at)
        state = states[request['requestId']]
    elif state['request'] != request:
        raise TrialError('immutable_request_conflict')
    if state['stage'] not in ('requested', 'received'):
        return False
    if state['stage'] == 'received' and state['owner'] != owner:
        return False
    try:
        execution_pauses(pause_document, journal.config, owner, journal.store, at, request['batch'])
        # The guard describes the trial journal readback. It does not claim any
        # V1 history has been inspected before the observer itself has started.
        if state['stage'] == 'requested':
            ledger, _, states = journal.event(request, 'received', at, owner=owner)
            state = states[request['requestId']]
        at = clock(now())
        execution_pauses(pause_document, journal.config, owner, journal.store, at, request['batch'])
        ledger, _, states = journal.load()
        state = states[request['requestId']]
        guard = core.execution_guard(request, {
            'guardScope': 'trial_ledger', 'ledgerHead': ledger['head'],
            'historyComplete': True, 'provenanceVerified': True, 'checkedAt': at.isoformat(),
            'globalPaused': False, 'batchPaused': False,
            'policyRevision': request['policyRevision'], 'codeRevision': request['codeRevision']}, at)
        journal.event(request, 'executing', at, owner=owner,
                      evidence={'claimHead': state['claimHead'], 'guard': guard})
        return True
    except (TrialError, core.InvalidEvidence) as exc:
        ledger, _, states = journal.load()
        state = states[request['requestId']]
        journal.event(request, 'rejected', clock(now()),
                      owner=None if state['stage'] == 'requested' else owner,
                      evidence={'definitive': True}, reason=safe_reason(exc),
                      attempt=state['attempt'] or 1)
        return False


def _safe_failure(journal, request, owner, reason, now):
    """Failure reporting may use the reserved ledger budget, never retry work."""
    critical = getattr(journal.store, 'critical', None)
    if critical is not None:
        journal.store.critical = True
    try:
        _, _, states = journal.load()
        state = states.get(request['requestId'])
        if state and state['stage'] in ('received', 'executing', 'collected') and state['owner'] == owner:
            journal.event(request, 'failed', clock(now()), owner=owner,
                          evidence={'definitive': True}, reason=_safe_code(reason),
                          attempt=state['attempt'])
    finally:
        if critical is not None:
            journal.store.critical = critical


def _collected_evidence(request, owner, payload, observed, sources, summary=None):
    import batch_v2_core as core
    proof = core.evidence_identity(request, owner)
    proof.update(payloadSha256=digest(payload), observedAt=clock(observed).isoformat(),
                 requiredSources=request['requiredSources'], sources=sources)
    if summary is not None:
        proof['summary'] = summary
    return proof


def decision_request(config, parent, kind, at, main_revision):
    import batch_v2_core as core
    return core.make_plan_request(config, kind, at,
                                  target_revision=main_revision if kind == 'production' else None)


def _decision_comparison(row, decision):
    equivalents = {'healthy': {'verified_outcome'}, 'night_pause': {'night_pause_or_not_due'},
                  'not_due': {'night_pause_or_not_due'}, 'paused': {'paused'},
                  'pause_unknown': {'pause_state_unknown'}, 'dispatch': {'due_unverified'},
                  'active': {'active'}, 'cooldown': {'cooldown'}, 'grace': {'grace'},
                  'retry_budget': {'retry_budget'}, 'inspection_failed': {
                      'untrusted_facts', 'incomplete_history', 'malformed_facts', 'main_revision_unknown', 'inspection_failed'},
                  'blocked_permanent': {'blocked_permanent'}, 'blocked_dependency': {'blocked_dependency'},
                  'request_unknown': {'request_unknown'}}
    return 'match' if decision['reason'] in equivalents.get(row['state'], set()) else 'different'


def _artifact_reference(recorder, run):
    expected = {f"melon-chart-capture-{run['id']}-{run['run_attempt']}", 'melon-chart-capture'}
    candidates = [entry for (path, binary), response in recorder.responses.items()
                  if not binary and path.startswith(f"actions/runs/{run['id']}/artifacts?")
                  for entry in response.get('artifacts', []) if entry.get('name') in expected and not entry.get('expired')]
    exact = [entry for entry in candidates if entry['name'] != 'melon-chart-capture']
    selected = exact or candidates
    return selected[0] if len(selected) == 1 else None


def execute(config, request, pause_document, store, owner, output_dir,
            client=None, capture_fn=None, now=utcnow):
    """Collect + inspect, ending at COLLECTED. Upload/finalize is a separate step."""
    import batch_v2_core as core
    config = core.normalize_config(config)
    request = core.validate_request(request, config)
    if request['batch'] != 'inspection':
        raise TrialError('inspection_envelope_required')
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    journal = Journal(config, store)
    client = client or ReadOnlyClient(budget=getattr(store, 'budget', None))
    cache = baseline.EvidenceCache(client, max_calls=MAX_API_CALLS)
    if not start_request(journal, request, owner, pause_document, now):
        _, _, states = journal.load()
        return {'status': 'not_started', 'requestId': request['requestId'],
                'stage': states[request['requestId']]['stage'], 'productionWriteCalls': 0}

    captured = child = None
    capture_state = 'not_due'
    at = clock(now())
    try:
        if core.due_slot('capture', at) is not None:
            child = core.make_request(config, 'capture', request['dueAt'], at,
                                      source_kind='trial_live', parent_request_id=request['requestId'])
            if start_request(journal, child, owner, pause_document, now):
                at = clock(now())
                # Recheck the actual clock and the remote stop control directly
                # before public network reads, after durable executing receipt.
                execution_pauses(pause_document, config, owner, store, at, 'capture')
                if core.due_slot('capture', at) != clock(child['dueAt']):
                    raise TrialError('capture_slot_changed')
                if capture_fn is None:
                    from album_chart_capture import capture as capture_fn
                raw = capture_fn(at=at, run_id=owner['runId'], attempt=owner['runAttempt'])
                captured = v2_capture_document(raw, config, child, owner, at)
                payload = encoded(captured)
                (output_dir / CAPTURE_FILE).write_bytes(payload)
                capture_state = captured['status']
                if capture_state == 'complete':
                    validate_v2_capture(captured, config, child, owner)
                    sources = {name: {'state': 'complete', 'sourceAt': chart['sourceAt'],
                                       'sha256': digest(encoded(normalized_rows(chart))), 'count': 100}
                               for name, chart in captured['charts'].items()}
                    journal.event(child, 'collected', clock(now()), owner=owner,
                                  evidence=_collected_evidence(child, owner, payload, at, sources))
                else:
                    _safe_failure(journal, child, owner, 'capture_' + capture_state, now)
            else:
                _, _, states = journal.load()
                capture_state = states[child['requestId']]['stage']
    except Exception as exc:
        capture_state = safe_reason(exc)
        if child is not None:
            _safe_failure(journal, child, owner, capture_state, now)

    decisions = []
    v1_capture = v1_run = v1_artifact = None
    budget = getattr(store, 'budget', None)
    if budget is not None:
        # Exact receipts, artifact readback, and the final journal checkpoint
        # must remain possible even if a V1 history consumes its read budget.
        client.max_calls = min(client.max_calls, max(0, budget.max_calls - budget.calls - 100))
    try:
        main_revision = cache('git/ref/heads/main')['object']['sha']
        if not re.fullmatch(r'[0-9a-f]{40}', str(main_revision)):
            raise TrialError('main_revision_unknown')
    except Exception:
        main_revision = None
    for kind in BATCHES:
        at = clock(now())
        try:
            pauses = validate_pauses(pause_document, config, at, owner)
        except Exception:
            pauses = {'global': None, 'trial': None, 'batches': {name: None for name in BATCHES}}
        facts, row, recorder, original = inspect_facts(kind, config, pauses, at, cache)
        facts['mainRevision'] = facts['mainRevision'] or main_revision
        facts['pauseProvenanceVerified'] = pauses['global'] is not None and pauses['batches'].get(kind) is not None
        planned_request = decision_request(config, request, kind, at, facts['mainRevision'])
        decision = core.plan(planned_request, facts, at)
        row_summary = {key: row[key] for key in ('batch', 'state', 'observedState', 'reasonCode', 'dueAt',
                       'evidenceRun', 'evidenceAttempt', 'inspectedRuns', 'readbackEvidence') if key in row}
        report_facts = deepcopy(facts)
        report_facts['observedRunCount'] = len(facts['runs'])
        report_facts['runFactsScope'] = 'active_or_last_hour_from_complete_history'
        report_facts['runs'] = [run for run in facts['runs'] if run['status'] in baseline.ACTIVE
                                or clock(run['startedAt']) >= at - timedelta(hours=1)]
        decisions.append({'batch': kind, 'coverage': 'simulated_replay', 'sourceKind': 'v1_observation',
                          'baseline': row_summary, 'decision': decision,
                          'comparison': _decision_comparison(row, decision),
                          'facts': report_facts})
        if kind == 'capture' and original is not None:
            v1_capture = original
            v1_run = next((run for run in recorder.runs(baseline.SPECS[kind][0])
                           if run['id'] == row.get('evidenceRun') and run['run_attempt'] == row.get('evidenceAttempt')), None)
            if v1_run is not None:
                v1_artifact = _artifact_reference(recorder, v1_run)
    agreement = compare_charts(captured, v1_capture, v1_run, v1_artifact)
    if child is None and core.due_slot('capture', clock(now())) is None:
        agreement['state'] = 'not_applicable'
    errors = sum(row['baseline']['state'] == 'inspection_failed' for row in decisions)
    inspection_complete = (errors == 0 and main_revision is not None
                           and all(row['facts']['pauseProvenanceVerified']
                                   and (row['facts']['historyComplete'] or row['baseline']['state'] in
                                        ('paused', 'night_pause', 'not_due')) for row in decisions))
    at = clock(now())
    summary = {'inspectionComplete': inspection_complete, 'inspectedBatches': len(decisions),
               'inspectionErrors': errors,
               'decisionMatches': sum(row['comparison'] == 'match' for row in decisions),
               'decisionMismatches': sum(row['comparison'] != 'match' for row in decisions),
               'dataAgreement': {key: agreement[key] for key in ('state', 'chartsCompared', 'rowsCompared')},
               'productionWriteCalls': 0, 'apiCalls': client.calls}
    report = {'schemaVersion': 2, 'documentType': 'batch_v2_shadow_report',
              'repository': config['repository'], 'workflow': WORKFLOW, 'trialId': config['trialId'],
              'trialBranch': config['trialBranch'], 'requestId': request['requestId'],
              'dueAt': request['dueAt'], 'checkedAt': at.isoformat(), 'runId': owner['runId'],
              'runAttempt': owner['runAttempt'], 'checkoutRevision': owner['checkoutRevision'],
              'codeRevision': request['codeRevision'], 'policyRevision': request['policyRevision'],
              'status': 'collected_awaiting_artifact_verification',
              'productionPublished': False, 'liveCapture': {'requestId': child['requestId'] if child else None,
                  'state': capture_state, 'sourceTimes': {key: value['sourceAt'] for key, value in
                                                        (captured or {}).get('charts', {}).items()}},
              'decisions': decisions, 'dataAgreement': agreement, 'summary': summary,
              'api': client.summary(), 'artifactCacheHits': cache.cacheHits,
              'coverage': {'liveCollectors': ['capture'], 'decisionOnlyBatches': list(BATCHES),
                           'productionPublicationTested': False},
              'writeIsolation': {'transportAllows': ['GET'], 'productionWriteCalls': 0,
                                 'productionSecretsUsed': False, 'productionEnvironmentUsed': False,
                                 'ledgerWriteScope': f"{config['ledgerBranch']}:trials/{config['trialId']}/ledger.json",
                                 'artifactUpload': 'separate_workflow_step'}}
    report_bytes = encoded(report)
    (output_dir / REPORT_FILE).write_bytes(report_bytes)
    sources = {'normalized_decisions': {'state': 'complete', 'sourceAt': request['dueAt'],
                                        'sha256': digest(encoded(decisions)), 'count': len(decisions)}}
    journal.event(request, 'collected', at, owner=owner,
                  evidence=_collected_evidence(request, owner, report_bytes, at, sources, summary))
    receipt = {'schemaVersion': 2, 'documentType': 'batch_v2_artifact_receipt',
               'trialId': config['trialId'], 'request': request, 'captureRequest': child,
               'owner': owner, 'reportSha256': digest(report_bytes),
               'captureSha256': digest(encoded(captured)) if captured is not None else None,
               'artifactName': f"{ARTIFACT_PREFIX}-{owner['runId']}-{owner['runAttempt']}"}
    (output_dir / RECEIPT_FILE).write_bytes(encoded(receipt))
    return {'status': report['status'], 'requestId': request['requestId'], 'summary': summary,
            'artifactName': receipt['artifactName'], 'productionWriteCalls': 0}


def _finalize(config, request, store, owner, artifact_id, artifact_name, artifact_digest,
              client=None, now=utcnow):
    """Only verified uploaded bytes can advance an output receipt or start T0."""
    import batch_v2_core as core
    config = core.normalize_config(config)
    request = core.validate_request(request, config)
    journal = Journal(config, store)
    client = client or ReadOnlyClient(budget=getattr(store, 'budget', None), critical=True)
    artifact, members = verified_artifact(client, config, owner, artifact_id, artifact_name, artifact_digest)
    receipt, report = strict_json(members[RECEIPT_FILE]), strict_json(members[REPORT_FILE])
    if (receipt.get('schemaVersion') != 2 or receipt.get('documentType') != 'batch_v2_artifact_receipt'
            or receipt.get('trialId') != config['trialId'] or receipt.get('request') != request
            or receipt.get('owner') != owner or receipt.get('artifactName') != artifact_name
            or receipt.get('reportSha256') != digest(members[REPORT_FILE])):
        raise TrialError('artifact_receipt_mismatch')
    expected = {'schemaVersion': 2, 'documentType': 'batch_v2_shadow_report',
                'repository': config['repository'], 'workflow': WORKFLOW, 'trialId': config['trialId'],
                'trialBranch': config['trialBranch'], 'requestId': request['requestId'],
                'runId': owner['runId'], 'runAttempt': owner['runAttempt'],
                'checkoutRevision': owner['checkoutRevision'], 'codeRevision': request['codeRevision'],
                'policyRevision': request['policyRevision'], 'dueAt': request['dueAt'], 'productionPublished': False}
    if any(report.get(key) != value for key, value in expected.items()):
        raise TrialError('artifact_report_identity_mismatch')
    decisions = report.get('decisions', [])
    if (not isinstance(decisions, list) or [item.get('batch') for item in decisions] != list(BATCHES)
            or any(item.get('coverage') != 'simulated_replay' for item in decisions)
            or report.get('summary', {}).get('productionWriteCalls') != 0):
        raise TrialError('artifact_report_coverage_mismatch')
    at = clock(now())
    ledger, _, states = journal.load()
    parent_state = states.get(request['requestId'])
    if parent_state is None or parent_state['owner'] != owner:
        raise TrialError('foreign_artifact_claim')
    artifact_proof = {'id': artifact_id, 'name': artifact_name, 'digest': artifact_digest,
                       'size': artifact['size_in_bytes'], 'runId': owner['runId'],
                       'runAttempt': owner['runAttempt'], 'headSha': owner['checkoutRevision']}
    child = receipt.get('captureRequest')
    child_verified = False
    if child is not None:
        core.validate_request(child, config)
        if child.get('parentRequestId') != request['requestId'] or child['dueAt'] != request['dueAt']:
            raise TrialError('foreign_capture_child')
        state = states.get(child['requestId'])
        if state and state['stage'] in ('collected', 'output_verified'):
            if CAPTURE_FILE not in members or digest(members[CAPTURE_FILE]) != receipt.get('captureSha256'):
                raise TrialError('artifact_capture_checksum_mismatch')
            data = validate_v2_capture(strict_json(members[CAPTURE_FILE]), config, child, owner)
            if state['collected']['payloadSha256'] != digest(members[CAPTURE_FILE]):
                raise TrialError('capture_collected_payload_mismatch')
            child_verified = True
            if state['stage'] == 'collected':
                proof = core.evidence_identity(child, owner)
                proof.update(payloadSha256=digest(members[CAPTURE_FILE]),
                             readbackSha256=digest(members[CAPTURE_FILE]), readbackAt=at.isoformat(),
                             allSourcesComplete=True, artifact=artifact_proof)
                journal.event(child, 'output_verified', at, owner=owner, evidence=proof)
    if parent_state['stage'] == 'collected':
        if parent_state['collected']['payloadSha256'] != digest(members[REPORT_FILE]):
            raise TrialError('report_collected_payload_mismatch')
        proof = core.evidence_identity(request, owner)
        proof.update(payloadSha256=digest(members[REPORT_FILE]),
                     readbackSha256=digest(members[REPORT_FILE]), readbackAt=at.isoformat(),
                     allSourcesComplete=True, artifact=artifact_proof, summary=report['summary'])
        journal.event(request, 'output_verified', at, owner=owner, evidence=proof)
    elif parent_state['stage'] != 'output_verified':
        raise TrialError('parent_output_not_collected')
    ledger, _, states = journal.load()
    prior_cycle = any(row['event']['type'] == 'cycle_verified' and row['event']['requestId'] == request['requestId']
                      for row in ledger['events'])
    if child_verified and report.get('summary', {}).get('inspectionComplete') is True and not prior_cycle:
        journal.event(request, 'cycle_verified', clock(now()), owner=owner,
                      evidence={'liveCaptureRequestId': child['requestId'], 'ledgerReadbackHead': ledger['head'],
                                'plannedBatches': list(BATCHES)})
    ledger, revision, _ = journal.load()
    return {'status': 'output_verified', 'requestId': request['requestId'],
            'liveCaptureVerified': child_verified, 'artifact': artifact_proof,
            'ledgerHead': ledger['head'], 'ledgerRevision': revision,
            'trial': core.trial_status(ledger, clock(now())), 'api': client.summary(),
            'productionWriteCalls': 0}


def finalize(config, request, store, owner, artifact_id, artifact_name, artifact_digest,
             client=None, now=utcnow):
    """Complete verified delivery using the reserved, still bounded REST budget."""
    critical = getattr(store, 'critical', None)
    if critical is not None:
        store.critical = True
    try:
        return _finalize(config, request, store, owner, artifact_id, artifact_name, artifact_digest,
                         client=client, now=now)
    except TrialError as exc:
        _safe_failure(Journal(config, store), request, owner, safe_reason(exc), now)
        raise
    finally:
        if critical is not None:
            store.critical = critical


def verify_code_manifest(config, root):
    import batch_v2_core as core
    manifest = config.get('codeManifest')
    required = {'scripts/batch_v2_core.py', 'scripts/batch_v2_trial.py', 'scripts/batch_v2_store.py',
                'scripts/batch_watchdog.py', 'scripts/batch_publication_evidence.py',
                'scripts/album_chart_capture.py', 'scripts/collect_album_domestic.py',
                'scripts/album_hourly.py', '.github/workflows/' + WORKFLOW}
    if (not isinstance(manifest, dict) or not required <= set(manifest)
            or config.get('codeRevision') != core.digest(manifest)):
        raise TrialError('code_manifest_required')
    root = Path(root).resolve()
    for relative, expected in manifest.items():
        file = root / relative
        if (not isinstance(relative, str) or not relative or Path(relative).is_absolute()
                or '..' in Path(relative).parts or not file.resolve().is_relative_to(root)
                or file.is_symlink() or not file.is_file() or not HEX.fullmatch(str(expected))
                or file.stat().st_size > 2_000_000 or digest(file.read_bytes()) != expected):
            raise TrialError('code_manifest_mismatch')


def runtime_owner(config):
    if (os.getenv('GITHUB_REPOSITORY') != config['repository']
            or os.getenv('GITHUB_REF') != 'refs/heads/' + config['trialBranch']
            or os.getenv('GITHUB_EVENT_NAME') != 'push'
            or not re.fullmatch(r'[1-9][0-9]*', os.getenv('GITHUB_RUN_ID', ''))
            or not re.fullmatch(r'[1-9][0-9]*', os.getenv('GITHUB_RUN_ATTEMPT', ''))
            or not re.fullmatch(r'[0-9a-f]{40}', os.getenv('GITHUB_SHA', ''))):
        raise TrialError('trial_branch_push_only')
    if any(os.getenv(key) for key in ('ISEGYE_SFTP_PASSWORD', 'SFTP_PASSWORD', 'ISEGYE_SFTP_PRIVATE_KEY')):
        raise TrialError('production_credentials_forbidden')
    return {'worker': 'github-actions-v2', 'runId': int(os.environ['GITHUB_RUN_ID']),
            'runAttempt': int(os.environ['GITHUB_RUN_ATTEMPT']),
            'codeRevision': config['codeRevision'], 'checkoutRevision': os.environ['GITHUB_SHA']}


def main(argv=None):
    import batch_v2_core as core
    from batch_v2_store import Budget, GitLedgerStore
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('execute', 'finalize'))
    parser.add_argument('--request-path', required=True)
    parser.add_argument('--config-path', required=True)
    parser.add_argument('--pause-path')
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--budget-path', required=True)
    parser.add_argument('--artifact-id', type=int)
    parser.add_argument('--artifact-name')
    parser.add_argument('--artifact-digest')
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parents[1]
    config = core.normalize_config(strict_json(Path(args.config_path).read_bytes()))
    verify_code_manifest(config, root)
    owner = runtime_owner(config)
    request_path = Path(args.request_path)
    request = core.validate_request(strict_json(request_path.read_bytes()), config)
    expected_path = root / 'trial' / 'requests' / config['trialId'] / (clock(request['dueAt']).strftime('%Y-%m-%dT%H') + '.json')
    if request_path.resolve() != expected_path.resolve() or request_path.is_symlink():
        raise TrialError('immutable_request_path_mismatch')
    budget_path = Path(args.budget_path)
    prior = strict_json(budget_path.read_bytes()) if budget_path.exists() else None
    if args.phase == 'finalize' and prior is None:
        raise TrialError('shared_budget_receipt_missing')
    budget = Budget(snapshot=prior)
    store = GitLedgerStore(repo=config['repository'], branch=config['ledgerBranch'],
                           trial_id=config['trialId'], token=os.environ.get('GH_TOKEN'), budget=budget)
    try:
        if args.phase == 'execute':
            if not args.pause_path:
                raise TrialError('pause_provenance_unknown')
            result = execute(config, request, strict_json(Path(args.pause_path).read_bytes()),
                             store, owner, args.output_dir)
        else:
            result = finalize(config, request, store, owner, args.artifact_id,
                              args.artifact_name, args.artifact_digest)
            Path(args.output_dir, 'batch-v2-verification.json').write_bytes(encoded(result))
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        return 0 if result['status'] in ('collected_awaiting_artifact_verification', 'output_verified') else 2
    finally:
        budget_path.parent.mkdir(parents=True, exist_ok=True)
        budget_path.write_bytes(encoded(budget.snapshot()))


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(json.dumps({'status': 'failed', 'reason': safe_reason(exc), 'productionWriteCalls': 0}))
        raise SystemExit(1)
