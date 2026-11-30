#!/usr/bin/env python3
"""Pure V2 shadow-trial state machine. No network, subprocess, or production writes.

The storage adapter must CAS the returned journal and reread its exact head before
acting. A local successful transition is never a receipt from remote storage.
Normalized V1 observations inform comparison only; they are not V2 receipts.
"""
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re

REPOSITORY = 'seirian/isegye-idol-fansite'
UTC = timezone.utc
KST = timezone(timedelta(hours=9))
BATCHES = ('capture', 'albums', 'schedule', 'music', 'history', 'playground', 'catalog', 'production')
ALL_BATCHES = BATCHES + ('inspection',)
SOURCE_KINDS = {'trial_live', 'simulated_replay', 'v1_observation'}
STAGES = {'requested', 'received', 'executing', 'collected', 'output_verified',
          'failed', 'rejected', 'delivery_unknown'}
ACTIVE = {'queued', 'in_progress', 'waiting', 'pending', 'requested'}
GRACE = timedelta(minutes=5)
COOLDOWN = timedelta(minutes=15)
WINDOW = timedelta(hours=72)
MAX_EVENTS = 12000
MAX_JSON_BYTES = 12_000_000


class InvalidEvidence(ValueError):
    pass


class Conflict(InvalidEvidence):
    """A conflicting payload/owner/head is not a successful durable write."""


def require(condition, reason):
    if not condition:
        raise InvalidEvidence(reason)


def canonical(value):
    try:
        raw = json.dumps(value, sort_keys=True, separators=(',', ':'),
                         ensure_ascii=False, allow_nan=False).encode()
    except (TypeError, ValueError) as exc:
        raise InvalidEvidence('invalid_json') from exc
    require(len(raw) <= MAX_JSON_BYTES, 'json_budget_exceeded')
    return raw


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def clock(value):
    require(isinstance(value, str), 'clock_required')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise InvalidEvidence('invalid_clock') from exc
    require(result.tzinfo is not None, 'clock_timezone_required')
    return result.astimezone(UTC)


def stamp(value):
    if isinstance(value, str):
        return clock(value).isoformat()
    require(isinstance(value, datetime) and value.tzinfo is not None, 'clock_timezone_required')
    return value.astimezone(UTC).isoformat()


def sha(value, sizes=(64,)):
    return isinstance(value, str) and any(re.fullmatch(r'[0-9a-f]{' + str(n) + '}', value) for n in sizes)


def identifier(value):
    return isinstance(value, str) and bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}', value))


def _sources(batch):
    return (['melon_top100', 'melon_hot100'] if batch == 'capture' else
            ['normalized_decisions'] if batch == 'inspection' else ['verified_outcome'])


def _branch(value):
    return (isinstance(value, str) and bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./-]{1,120}', value))
            and value not in {'main', 'master', 'develop'} and '..' not in value and not value.endswith('/'))


def normalize_config(config):
    require(isinstance(config, dict), 'trial_config_required')
    result = copy.deepcopy(config)
    result.setdefault('repository', REPOSITORY)
    result.setdefault('epochId', 'initial')
    result.setdefault('windowHours', 72)
    result.setdefault('mode', 'shadow')
    require(result['repository'] == REPOSITORY and result['mode'] == 'shadow', 'trial_only_repository')
    require(identifier(result.get('trialId')) and identifier(result['epochId']), 'invalid_trial_identity')
    require(type(result['windowHours']) is int and result['windowHours'] == 72, 'fixed_trial_window')
    for key in ('trialBranch', 'ledgerBranch'):
        value = result.get(key)
        require(_branch(value), 'isolated_branch_required')
    require(result['trialBranch'] != result['ledgerBranch'], 'separate_ledger_branch_required')
    require(sha(result.get('codeRevision'), (40, 64)) and sha(result.get('policyRevision'), (40,)),
            'invalid_trial_revision')
    result['createdAt'] = stamp(result['createdAt'])
    source_map = result.setdefault('requiredSources', {})
    require(isinstance(source_map, dict) and set(source_map) <= set(ALL_BATCHES), 'invalid_sources')
    for batch, sources in source_map.items():
        require(isinstance(sources, list) and sources and len(sources) <= 64
                and all(identifier(x) for x in sources) and len(set(sources)) == len(sources), 'invalid_sources')
    if 'capture' in source_map:
        require(set(source_map['capture']) == {'melon_top100', 'melon_hot100'}, 'capture_sources_fixed')
    if 'inspection' in source_map:
        require(source_map['inspection'] == ['normalized_decisions'], 'inspection_sources_fixed')
    canonical(result)
    return result


def due_slot(batch, at):
    require(batch in ALL_BATCHES, 'unknown_batch')
    at = clock(at) if isinstance(at, str) else at.astimezone(UTC)
    local = at.astimezone(KST)
    if batch in {'inspection', 'capture', 'albums'}:
        if batch != 'inspection' and 1 <= local.hour < 7:
            return None
        return local.replace(minute=0, second=0, microsecond=0).astimezone(UTC)
    if batch == 'schedule':
        due = local.replace(hour=local.hour - local.hour % 2, minute=5, second=0, microsecond=0)
        return (due if due <= local else due - timedelta(hours=2)).astimezone(UTC)
    if batch in {'music', 'catalog', 'playground'}:
        hour, minute = {'music': (6, 0), 'catalog': (7, 15), 'playground': (8, 0)}[batch]
        due = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return (due if due <= local else due - timedelta(days=1)).astimezone(UTC)
    if batch == 'history':
        return (local - timedelta(days=(local.weekday() + 1) % 7)).replace(
            hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
    return None  # Production is a revision event, never an invented hourly slot.


def operation_id(trial_id, batch, due_at, target_revision=None):
    require(identifier(trial_id) and batch in ALL_BATCHES, 'invalid_operation_identity')
    require(target_revision is None or sha(target_revision, (40,)), 'invalid_target_revision')
    if batch == 'production':
        require(target_revision is not None, 'production_revision_required')
    return 'op_' + digest({'trialId': trial_id, 'batch': batch, 'dueAt': stamp(due_at),
                           'targetRevision': target_revision if batch == 'production' else None})


def make_request(config, batch, due_at, created_at, policy_revision=None, code_revision=None,
                 source_kind='trial_live', target_revision=None, parent_request_id=None,
                 epoch_id=None):
    config = normalize_config(config)
    op = operation_id(config['trialId'], batch, due_at, target_revision)
    sources = config['requiredSources'].get(batch, _sources(batch))
    result = {'schemaVersion': 2, 'kind': 'batch_v2_request', 'repository': REPOSITORY,
              'trialId': config['trialId'], 'trialBranch': config['trialBranch'],
              'epochId': epoch_id or config['epochId'], 'batch': batch, 'operationId': op,
              'requestId': 'req_' + op[3:], 'dueAt': stamp(due_at), 'createdAt': stamp(created_at),
              'policyRevision': policy_revision or config['policyRevision'],
              'codeRevision': code_revision or config['codeRevision'], 'sourceKind': source_kind,
              'targetRevision': target_revision, 'parentRequestId': parent_request_id,
              'requiredSources': list(sources), 'scope': 'trial_artifact'}
    result['payloadSha256'] = digest(result)
    return validate_request(result, config)


def validate_request(request, config=None):
    config = normalize_config(config) if config is not None else None
    require(isinstance(request, dict), 'request_required')
    r = copy.deepcopy(request)
    require(r.get('schemaVersion') == 2 and r.get('kind') == 'batch_v2_request'
            and r.get('repository') == REPOSITORY and identifier(r.get('trialId'))
            and _branch(r.get('trialBranch')) and r.get('scope') == 'trial_artifact',
            'foreign_request')
    if config is not None:
        require(r['trialId'] == config['trialId'] and r['trialBranch'] == config['trialBranch'], 'foreign_request')
    require(identifier(r.get('epochId')) and r.get('sourceKind') in SOURCE_KINDS
            and sha(r.get('policyRevision'), (40,)) and sha(r.get('codeRevision'), (40, 64)),
            'invalid_request_provenance')
    require(clock(r['dueAt']) <= clock(r['createdAt']) and
            (config is None or clock(config['createdAt']) <= clock(r['createdAt'])), 'request_clock_invalid')
    op = operation_id(r['trialId'], r['batch'], r['dueAt'], r.get('targetRevision'))
    require(r.get('operationId') == op and r.get('requestId') == 'req_' + op[3:], 'request_key_mismatch')
    if r['batch'] != 'production':
        require(r.get('targetRevision') is None and due_slot(r['batch'], r['dueAt']) == clock(r['dueAt']),
                'invalid_request_slot')
    sources = r.get('requiredSources')
    require(isinstance(sources, list) and sources and len(sources) <= 64
            and all(identifier(item) for item in sources) and len(set(sources)) == len(sources), 'invalid_sources')
    if config is not None:
        require(sources == config['requiredSources'].get(r['batch'], _sources(r['batch'])), 'required_sources_changed')
    elif r['batch'] in {'capture', 'inspection'}:
        require(set(sources) == set(_sources(r['batch'])), 'required_sources_changed')
    parent = r.get('parentRequestId')
    require(parent is None or isinstance(parent, str) and re.fullmatch(r'req_[0-9a-f]{64}', parent), 'invalid_parent')
    require(r.get('payloadSha256') == digest({k: v for k, v in r.items() if k != 'payloadSha256'}),
            'request_payload_conflict')
    return r


def make_plan_request(config, batch, at, target_revision=None):
    """A comparison descriptor, never a durable request, receipt, or dispatch.

    Production's 24-hour lower bound matches the existing evidence policy. It is
    explicitly a lookback boundary, not a claim about when a revision arrived.
    """
    config = normalize_config(config)
    at = clock(stamp(at))
    require(batch in ALL_BATCHES, 'unknown_batch')
    require(target_revision is None or sha(target_revision, (40,)), 'invalid_target_revision')
    due = at - timedelta(days=1) if batch == 'production' else due_slot(batch, at)
    result = {'schemaVersion': 2, 'kind': 'batch_v2_plan', 'scope': 'comparison_only',
              'repository': REPOSITORY, 'trialId': config['trialId'], 'trialBranch': config['trialBranch'],
              'epochId': config['epochId'], 'batch': batch, 'observedAt': stamp(at),
              'dueAt': stamp(due) if due is not None else None,
              'eventSource': 'main_revision' if batch == 'production' else 'inspection_tick',
              'clockRole': 'evidence_window_start' if batch == 'production' else 'due_slot',
              'targetRevision': target_revision if batch == 'production' else None,
              'policyRevision': config['policyRevision'], 'codeRevision': config['codeRevision']}
    result['payloadSha256'] = digest(result)
    return result


def _validate_plan_request(request):
    if request.get('kind') != 'batch_v2_plan':
        return validate_request(request)
    require(request.get('schemaVersion') == 2 and request.get('scope') == 'comparison_only'
            and request.get('repository') == REPOSITORY and identifier(request.get('trialId'))
            and identifier(request.get('epochId')) and _branch(request.get('trialBranch'))
            and request.get('batch') in ALL_BATCHES and sha(request.get('policyRevision'), (40,))
            and sha(request.get('codeRevision'), (40, 64))
            and 'requestId' not in request and 'operationId' not in request, 'invalid_plan_descriptor')
    at = clock(request['observedAt'])
    production = request['batch'] == 'production'
    require(request.get('targetRevision') is None or production and sha(request['targetRevision'], (40,)),
            'invalid_target_revision')
    due = at - timedelta(days=1) if production else due_slot(request['batch'], at)
    require(request.get('dueAt') == (stamp(due) if due is not None else None)
            and request.get('clockRole') == ('evidence_window_start' if production else 'due_slot')
            and request.get('eventSource') == ('main_revision' if production else 'inspection_tick'),
            'invalid_plan_clock')
    require(request.get('payloadSha256') == digest({k: v for k, v in request.items() if k != 'payloadSha256'}),
            'request_payload_conflict')
    return request


def new_ledger(config):
    trial = normalize_config(config)
    return {'schemaVersion': 2, 'kind': 'batch_v2_journal', 'trial': trial, 'events': [],
            'head': digest({'schemaVersion': 2, 'trial': trial})}


def make_event(request, stage, at, owner=None, attempt=1, evidence=None, reason=None):
    require(stage in STAGES | {'cycle_verified'}, 'invalid_event_stage')
    body = {'type': stage, 'requestId': request['requestId'], 'operationId': request['operationId'],
            'trialId': request['trialId'], 'epochId': request['epochId'], 'at': stamp(at),
            'attempt': attempt, 'owner': copy.deepcopy(owner), 'evidence': copy.deepcopy(evidence or {})}
    if stage == 'requested':
        body['request'] = copy.deepcopy(request)
    if reason is not None:
        body['reason'] = reason
    identity = {'requestId': body['requestId'], 'type': stage, 'attempt': attempt, 'owner': owner}
    if stage == 'delivery_unknown':
        identity['phase'] = body['evidence'].get('phase')
    body['eventId'] = 'ev_' + digest(identity)
    return body


def make_epoch_event(config, epoch_id, code_revision, policy_revision, at):
    require(identifier(epoch_id) and sha(code_revision, (40, 64)) and sha(policy_revision, (40,)), 'invalid_epoch')
    return {'type': 'epoch_started', 'eventId': 'epoch_' + epoch_id, 'trialId': config['trialId'],
            'epochId': epoch_id, 'codeRevision': code_revision, 'policyRevision': policy_revision, 'at': stamp(at)}


def _owner(value, request):
    require(isinstance(value, dict) and identifier(value.get('worker'))
            and type(value.get('runId')) is int and value['runId'] > 0
            and type(value.get('runAttempt')) is int and value['runAttempt'] > 0
            and value.get('codeRevision') == request['codeRevision'], 'invalid_claim_owner')
    canonical(value)


def _proof_identity(proof, request, owner):
    require(isinstance(proof, dict) and proof.get('scope') == 'trial_artifact'
            and proof.get('kind') == request['sourceKind'] and proof.get('requestId') == request['requestId']
            and proof.get('dueAt') == request['dueAt'] and proof.get('runId') == owner['runId']
            and proof.get('runAttempt') == owner['runAttempt']
            and proof.get('codeRevision') == request['codeRevision']
            and proof.get('policyRevision') == request['policyRevision']
            and proof.get('productionPublished') is False, 'foreign_or_production_evidence')


def evidence_identity(request, owner):
    """Small common envelope; source/output facts must still be supplied explicitly."""
    _owner(owner, request)
    return {'scope': 'trial_artifact', 'kind': request['sourceKind'], 'requestId': request['requestId'],
            'runId': owner['runId'], 'runAttempt': owner['runAttempt'], 'codeRevision': request['codeRevision'],
            'policyRevision': request['policyRevision'], 'dueAt': request['dueAt'], 'productionPublished': False}


def execution_guard(request, facts, now):
    """Guard only isolated worker effects, never V1 actions. Full V1 reads occur later."""
    at = clock(now) if isinstance(now, str) else now.astimezone(UTC)
    require(isinstance(facts, dict) and facts.get('guardScope') == 'trial_ledger'
            and sha(facts.get('ledgerHead')) and facts.get('historyComplete') is True
            and facts.get('provenanceVerified') is True, 'trial_ledger_guard_required')
    require(type(facts.get('globalPaused')) is bool and type(facts.get('batchPaused')) is bool,
            'pause_state_unknown')
    require(not facts['globalPaused'] and not facts['batchPaused'], 'paused')
    require(facts.get('policyRevision') == request['policyRevision']
            and facts.get('codeRevision') == request['codeRevision'], 'policy_changed')
    observed = clock(facts.get('checkedAt', facts.get('observedAt')))
    require(at - timedelta(minutes=2) <= observed <= at, 'stale_trial_guard')
    require(at >= clock(request['dueAt']) + GRACE, 'grace')
    if request['batch'] != 'production':
        require(due_slot(request['batch'], at) == clock(request['dueAt']), 'slot_changed_or_night_pause')
    return dict(copy.deepcopy(facts), checkedAt=stamp(observed))


def _inspection_summary(summary):
    require(isinstance(summary, dict) and type(summary.get('inspectionComplete')) is bool,
            'inspection_summary_required')
    for field in ('inspectedBatches', 'inspectionErrors', 'decisionMatches', 'decisionMismatches'):
        require(type(summary.get(field)) is int and 0 <= summary[field] <= len(BATCHES),
                'invalid_inspection_summary')
    require(summary['decisionMatches'] + summary['decisionMismatches'] <= summary['inspectedBatches'],
            'invalid_inspection_summary')
    if summary['inspectionComplete']:
        require(summary['inspectedBatches'] == len(BATCHES) and summary['inspectionErrors'] == 0
                and summary['decisionMatches'] + summary['decisionMismatches'] == len(BATCHES),
                'incomplete_inspection_summary')
    for field in ('productionWriteCalls', 'apiCalls'):
        require(type(summary.get(field)) is int and summary[field] >= 0, 'invalid_inspection_summary')
    agreement = summary.get('dataAgreement')
    require(isinstance(agreement, dict) and agreement.get('state') in
            {'match', 'mismatch', 'unavailable', 'incomplete', 'not_applicable'}, 'invalid_data_agreement')
    require(type(agreement.get('chartsCompared')) is int and 0 <= agreement['chartsCompared'] <= 2
            and type(agreement.get('rowsCompared')) is int and 0 <= agreement['rowsCompared'] <= 200,
            'invalid_data_agreement')
    if agreement['state'] == 'match':
        require(agreement['chartsCompared'] == 2 and agreement['rowsCompared'] == 200,
                'incomplete_data_agreement')
    return summary


def _apply(meta, states, event, record_hash, previous_head, config):
    require(isinstance(event, dict) and identifier(event.get('eventId'))
            and event.get('trialId') == config['trialId'], 'foreign_event')
    at = clock(event['at'])
    require(at >= clock(config['createdAt']), 'event_before_trial')
    kind = event.get('type')
    if kind == 'epoch_started':
        require(event['eventId'] == 'epoch_' + str(event.get('epochId')), 'event_key_mismatch')
        require(identifier(event.get('epochId')) and event['epochId'] not in meta['epochs']
                and sha(event.get('codeRevision'), (40, 64)) and sha(event.get('policyRevision'), (40,)), 'invalid_epoch')
        old = meta['epochs'][meta['currentEpoch']]
        require((event['codeRevision'], event['policyRevision']) != (old['codeRevision'], old['policyRevision'])
                and at >= clock(old['startedAt']), 'epoch_not_material')
        meta['epochs'][event['epochId']] = {'codeRevision': event['codeRevision'],
            'policyRevision': event['policyRevision'], 'startedAt': event['at']}
        meta['currentEpoch'] = event['epochId']
        if meta['firstVerifiedCycleAt'] is not None:
            meta['materialChangeAfterStart'] = True
        return
    require(kind in STAGES | {'cycle_verified'} and type(event.get('attempt')) is int
            and event['attempt'] > 0, 'invalid_event_stage')
    rid = event.get('requestId')
    identity = {'requestId': rid, 'type': kind, 'attempt': event['attempt'], 'owner': event.get('owner')}
    if kind == 'delivery_unknown':
        require(isinstance(event.get('evidence'), dict), 'evidence_required')
        identity['phase'] = event['evidence'].get('phase')
    require(event['eventId'] == 'ev_' + digest(identity), 'event_key_mismatch')
    if kind == 'requested':
        require(rid not in states, 'request_already_exists')
        request = validate_request(event.get('request'), config)
        epoch = meta['epochs'][meta['currentEpoch']]
        require(request['epochId'] == meta['currentEpoch']
                and request['codeRevision'] == epoch['codeRevision']
                and request['policyRevision'] == epoch['policyRevision'], 'request_epoch_changed')
        require(request['requestId'] == rid and event['operationId'] == request['operationId']
                and event['epochId'] == request['epochId'] and event['attempt'] == 1
                and event.get('owner') is None and at >= clock(request['createdAt']), 'invalid_requested_event')
        parent = request.get('parentRequestId')
        if parent:
            require(parent in states and states[parent]['request']['batch'] == 'inspection'
                    and states[parent]['request']['epochId'] == request['epochId'], 'foreign_parent')
        states[rid] = {'stage': 'requested', 'request': request, 'attempt': 0, 'owner': None,
                       'claimHead': None, 'lastEventHash': record_hash, 'firstFailure': None,
                       'history': [], 'collected': None, 'output': None, 'requestedAt': event['at'],
                       'unknownEvents': [], 'resolvedUnknownEvents': []}
    else:
        require(rid in states, 'receipt_without_request')
        state = states[rid]
        request = state['request']
        require(event.get('operationId') == request['operationId']
                and event.get('epochId') == request['epochId']
                and at >= clock(state['history'][-1]['at']), 'out_of_order_or_foreign_event')
        proof = event.get('evidence')
        require(isinstance(proof, dict), 'evidence_required')
        stage = state['stage']
        resume = state.get('unknownFrom') if stage == 'delivery_unknown' else stage
        resolving = stage == 'delivery_unknown' and proof.get('resolvesUnknownEventId') == state['unknownEvents'][-1]
        if kind == 'received':
            require(stage in {'requested', 'failed', 'rejected'} or resolving and resume == 'requested',
                    'claim_already_owned_or_unknown')
            require(event['attempt'] == state['attempt'] + 1, 'attempt_out_of_order')
            _owner(event.get('owner'), request)
            if state.get('receivedAt'):
                require(at - clock(state['receivedAt']) >= COOLDOWN, 'claim_cooldown')
            recent_claims = [item for value in states.values() if value['request']['batch'] == request['batch']
                             for item in value['history'] if item['type'] == 'received'
                             and at - timedelta(hours=1) < clock(item['at']) <= at]
            require(len(recent_claims) < 2, 'claim_retry_budget')
            state.update(stage='received', owner=copy.deepcopy(event['owner']), attempt=event['attempt'],
                         claimHead=record_hash, receivedAt=event['at'], collected=None, output=None)
        elif kind == 'delivery_unknown':
            require(stage in {'requested', 'received', 'executing', 'collected'}, 'invalid_unknown_phase')
            require(proof.get('phase') == {'requested': 'request', 'received': 'claim',
                                          'executing': 'execution', 'collected': 'output'}[stage],
                    'unknown_phase_required')
            if state['owner'] is not None:
                require(event.get('owner') == state['owner'] and event['attempt'] == state['attempt'], 'foreign_claim')
            else:
                require(event.get('owner') is None and event['attempt'] == 1, 'foreign_claim')
            state.update(stage='delivery_unknown', unknownFrom=stage)
            state['unknownEvents'].append(event['eventId'])
        elif kind == 'rejected' and stage == 'requested':
            require(event.get('owner') is None and event['attempt'] == 1
                    and identifier(event.get('reason')) and proof.get('definitive') is True, 'invalid_rejection')
            state['stage'] = 'rejected'
        else:
            require(event.get('owner') == state['owner'] and state['owner'] is not None
                    and event['attempt'] == state['attempt'], 'foreign_claim')
            _owner(event['owner'], request)
            if kind == 'executing':
                require((stage == 'received' or resolving and resume == 'received')
                        and proof.get('claimHead') == state['claimHead'], 'unpersisted_claim')
                require(request['epochId'] == meta['currentEpoch'], 'epoch_changed_before_execution')
                guard = execution_guard(request, proof.get('guard'), at)
                require(guard['ledgerHead'] == previous_head, 'stale_claim_readback')
                state.update(stage=kind, executingAt=event['at'])
            elif kind == 'collected':
                require(stage == 'executing' or resolving and resume == 'executing', 'collection_before_execution')
                _proof_identity(proof, request, state['owner'])
                require(sha(proof.get('payloadSha256')) and proof.get('requiredSources') == request['requiredSources']
                        and isinstance(proof.get('sources'), dict)
                        and set(proof['sources']) == set(request['requiredSources']), 'incomplete_sources')
                observed = clock(proof['observedAt'])
                require(clock(state['executingAt']) <= observed <= at, 'invalid_collection_clock')
                for source in proof['sources'].values():
                    require(isinstance(source, dict) and source.get('state') == 'complete'
                            and sha(source.get('sha256')), 'incomplete_sources')
                    source_at = clock(source['sourceAt'])
                    require(source_at <= observed, 'future_source')
                    if request['batch'] == 'capture':
                        require(source_at == clock(request['dueAt']) and type(source.get('count')) is int
                                and source['count'] == 100, 'capture_slot_or_rows_incomplete')
                if request['batch'] == 'inspection':
                    _inspection_summary(proof.get('summary'))
                state.update(stage=kind, collected=copy.deepcopy(proof), collectedAt=event['at'])
            elif kind == 'output_verified':
                require(stage == 'collected' or resolving and resume == 'collected', 'output_before_collection')
                _proof_identity(proof, request, state['owner'])
                require(proof.get('allSourcesComplete') is True and sha(proof.get('payloadSha256'))
                        and proof['payloadSha256'] == state['collected']['payloadSha256']
                        and proof.get('readbackSha256') == proof['payloadSha256'], 'output_readback_mismatch')
                require(clock(state['collectedAt']) <= clock(proof['readbackAt']) <= at, 'invalid_readback_clock')
                if request['batch'] == 'inspection' and 'summary' in proof:
                    require(proof['summary'] == state['collected']['summary'], 'inspection_summary_changed')
                state.update(stage=kind, output=copy.deepcopy(proof), outputVerifiedAt=event['at'])
            elif kind in {'failed', 'rejected'}:
                require(stage in {'received', 'executing', 'collected'} and proof.get('definitive') is True
                        and identifier(event.get('reason')), 'failure_not_definitive')
                state['stage'] = kind
            elif kind == 'cycle_verified':
                require(stage == 'output_verified' and request['batch'] == 'inspection'
                        and request['sourceKind'] == 'trial_live'
                        and proof.get('ledgerReadbackHead') == previous_head
                        and set(proof.get('plannedBatches', [])) == set(BATCHES)
                        and len(proof.get('plannedBatches', [])) == len(BATCHES), 'unverified_cycle')
                summary = _inspection_summary(state['collected']['summary'])
                require(summary['inspectionComplete'] and summary['productionWriteCalls'] == 0,
                        'incomplete_cycle_inspection')
                live = states.get(proof.get('liveCaptureRequestId'))
                require(live is not None and live['request']['batch'] == 'capture'
                        and live['request']['parentRequestId'] == rid and live['stage'] == 'output_verified'
                        and live['request']['sourceKind'] == 'trial_live'
                        and live['request']['dueAt'] == request['dueAt']
                        and live['request']['epochId'] == request['epochId'], 'live_capture_cycle_required')
                require(request['epochId'] == meta['currentEpoch'], 'epoch_changed_before_cycle')
                if meta['firstVerifiedCycleAt'] is None:
                    meta['firstVerifiedCycleAt'] = event['at']
                    meta['windowEndsAt'] = stamp(at + WINDOW)
                meta['cycles'].append({'at': event['at'], 'epochId': request['epochId'],
                                       'requestId': rid, 'liveCaptureRequestId': live['request']['requestId']})
            else:
                raise InvalidEvidence('invalid_transition')
        if resolving and kind != 'delivery_unknown':
            state['resolvedUnknownEvents'].append(state['unknownEvents'][-1])
        if kind in {'failed', 'rejected'} and state['firstFailure'] is None:
            state['firstFailure'] = {'eventId': event['eventId'], 'type': kind, 'at': event['at'],
                                     'reason': event['reason']}
    state = states[rid]
    state['lastEventHash'] = record_hash
    state['history'].append({'eventId': event['eventId'], 'type': kind, 'at': event['at'],
                             'hash': record_hash, 'attempt': event['attempt'],
                             **({'reason': event['reason']} if kind in {'failed', 'rejected'} else {})})


def _replay(ledger):
    require(isinstance(ledger, dict) and ledger.get('schemaVersion') == 2
            and ledger.get('kind') == 'batch_v2_journal', 'invalid_journal')
    config = normalize_config(ledger['trial'])
    require(config == ledger['trial'], 'noncanonical_trial_config')
    require(isinstance(ledger.get('events'), list) and len(ledger['events']) <= MAX_EVENTS, 'journal_budget_exceeded')
    canonical(ledger)
    head = digest({'schemaVersion': 2, 'trial': config})
    states, seen = {}, {}
    meta = {'currentEpoch': config['epochId'], 'epochs': {config['epochId']: {
        'codeRevision': config['codeRevision'], 'policyRevision': config['policyRevision'],
        'startedAt': config['createdAt']}}, 'firstVerifiedCycleAt': None, 'windowEndsAt': None,
        'materialChangeAfterStart': False, 'cycles': []}
    for index, record in enumerate(ledger['events'], 1):
        require(isinstance(record, dict) and set(record) == {'seq', 'prevHash', 'event', 'hash'}
                and type(record['seq']) is int and record['seq'] == index and record['prevHash'] == head
                and record['hash'] == digest({k: v for k, v in record.items() if k != 'hash'}), 'journal_chain_corrupt')
        event = record['event']
        require(isinstance(event, dict) and event.get('eventId') not in seen, 'journal_duplicate_event')
        if index > 1:
            require(clock(event['at']) >= clock(ledger['events'][index - 2]['event']['at']),
                    'journal_event_clock_backwards')
        _apply(meta, states, event, record['hash'], head, config)
        seen[event['eventId']] = event
        head = record['hash']
    require(head == ledger.get('head'), 'journal_head_mismatch')
    return states, meta, seen


def materialize(ledger):
    return _replay(ledger)[0]


def append_event(ledger, event, expected_head):
    """Pure CAS proposal. Commit + reread externally before any worker side effect."""
    states, meta, seen = _replay(ledger)
    require(isinstance(event, dict), 'event_required')
    if event.get('eventId') in seen:
        if seen[event['eventId']] == event:
            return copy.deepcopy(ledger)
        raise Conflict('event_id_payload_conflict')
    if expected_head != ledger['head']:
        raise Conflict('stale_journal_head')
    if ledger['events']:
        require(clock(event['at']) >= clock(ledger['events'][-1]['event']['at']), 'journal_event_clock_backwards')
    require(len(ledger['events']) < MAX_EVENTS, 'journal_budget_exceeded')
    record = {'seq': len(ledger['events']) + 1, 'prevHash': ledger['head'], 'event': copy.deepcopy(event)}
    record['hash'] = digest(record)
    _apply(meta, states, event, record['hash'], ledger['head'], ledger['trial'])
    result = copy.deepcopy(ledger)
    result['events'].append(record)
    result['head'] = record['hash']
    canonical(result)
    return result


def plan(request, facts, now, ledger=None):
    """Independent comparison from normalized, preverified original evidence.

    Pause/night/grace may safely withhold an action without claiming a full V1
    inspection. A would-dispatch result requires the complete history and every
    provenance check. This function never authorizes any external action.
    """
    result = {'decision': 'blocked', 'reason': 'inspection_failed', 'authorizesProduction': False,
              'authorizesTrial': False, 'publicationVerified': False, 'currentHealthVerified': False}
    try:
        at = clock(stamp(now))
        require(isinstance(request, dict), 'invalid_request')
        _validate_plan_request(request)
        require(isinstance(facts, dict) and facts.get('repository') == REPOSITORY
                and facts.get('trialId') == request['trialId'], 'untrusted_facts')
        require(facts.get('policyRevision') == request['policyRevision']
                and facts.get('codeRevision') == request['codeRevision'], 'policy_changed')
        require(at - timedelta(minutes=5) <= clock(facts['observedAt']) <= at, 'stale_facts')
        require(facts.get('pauseProvenanceVerified') is True
                and type(facts.get('globalPaused')) is bool and type(facts.get('batchPaused')) is bool,
                'pause_state_unknown')
        if facts['globalPaused'] or facts['batchPaused']:
            return dict(result, reason='paused')
        batch = request['batch']
        if batch != 'production':
            current = due_slot(batch, at)
            if current is None:
                return dict(result, decision='no_op', reason='night_pause_or_not_due')
            require(request.get('dueAt') is not None and current == clock(request['dueAt']), 'slot_changed')
        due = clock(request['dueAt'])
        if at < due + GRACE:
            return dict(result, reason='grace')
        require(facts.get('provenanceVerified') is True, 'untrusted_facts')
        require(facts.get('historyComplete') is True, 'incomplete_history')
        require(sha(facts.get('mainRevision'), (40,)), 'main_revision_unknown')
        if batch == 'production':
            require(request.get('targetRevision') == facts['mainRevision'], 'production_revision_changed')
        request_id = request.get('requestId')
        if request_id is None:
            request_id = 'req_' + operation_id(request['trialId'], batch, due,
                                               request.get('targetRevision'))[3:]
        if ledger is not None:
            states, meta, _ = _replay(ledger)
            if request['kind'] == 'batch_v2_request':
                validate_request(request, ledger['trial'])
            require(request['trialId'] == ledger['trial']['trialId']
                    and request['trialBranch'] == ledger['trial']['trialBranch'], 'foreign_request')
            require(meta['currentEpoch'] == request['epochId'], 'epoch_changed')
            own = states.get(request_id)
            if own and own['stage'] == 'delivery_unknown':
                return dict(result, reason='delivery_unknown')
            if own and own['stage'] in {'received', 'executing', 'collected'}:
                return dict(result, reason='active_trial_claim')
            if own and own['stage'] == 'output_verified':
                return dict(result, decision='no_op', reason='trial_output_verified',
                            outcomeScope='trial_artifact', outcomeSourceKind=own['request']['sourceKind'])
        runs = facts.get('runs')
        require(isinstance(runs, list) and len(runs) <= 4000, 'incomplete_history')
        relevant, seen = [], set()
        for run in runs:
            require(isinstance(run, dict) and run.get('batch') in ALL_BATCHES
                    and run.get('sourceKind') in SOURCE_KINDS and type(run.get('runId')) is int and run['runId'] > 0
                    and type(run.get('runAttempt')) is int and run['runAttempt'] > 0
                    and run.get('status') in ACTIVE | {'completed', 'delivery_unknown'}
                    and identifier(run.get('event')), 'invalid_run_provenance')
            identity = (run['sourceKind'], run['batch'], run['runId'], run['runAttempt'])
            require(identity not in seen, 'duplicate_run_provenance')
            seen.add(identity)
            started = clock(run['startedAt'])
            require(started <= at + timedelta(minutes=2), 'future_run')
            if run['batch'] == batch:
                relevant.append((run, started))
        if any(run['status'] in ACTIVE for run, _ in relevant):
            return dict(result, reason='active')
        if any(run['status'] == 'delivery_unknown' and
               (run.get('requestId') == request_id or run.get('dueAt') is not None
                and clock(run['dueAt']) == due) for run, _ in relevant):
            return dict(result, reason='delivery_unknown')
        outcome = facts.get('outcome')
        if outcome is not None:
            require(isinstance(outcome, dict) and outcome.get('scope') in {'v1_artifact', 'v1_production', 'trial_artifact'}
                    and outcome.get('sourceKind') in SOURCE_KINDS and outcome.get('provenanceVerified') is True,
                    'untrusted_outcome')
            require((outcome['scope'].startswith('v1_')) == (outcome['sourceKind'] == 'v1_observation'),
                    'outcome_scope_conflict')
            require(outcome['sourceKind'] != 'simulated_replay', 'simulated_outcome_not_observation')
            if batch == 'production':
                require(outcome['scope'] == 'v1_production', 'production_publication_evidence_required')
            if (outcome.get('allSourcesComplete') is True and outcome.get('readbackVerified') is True
                    and clock(outcome['dueAt']) == due and due <= clock(outcome['readbackAt']) <= at
                    and (batch != 'production' or outcome.get('commit') == facts['mainRevision'])):
                return dict(result, decision='no_op', reason='verified_outcome',
                            outcomeScope=outcome['scope'], outcomeSourceKind=outcome['sourceKind'])
        if any(-timedelta(minutes=2) <= at - started < COOLDOWN for _, started in relevant):
            return dict(result, reason='cooldown')
        if sum(run['event'] == 'workflow_dispatch' and at - timedelta(hours=1) < started
               <= at + timedelta(minutes=2) for run, started in relevant) >= 2:
            return dict(result, reason='retry_budget')
        block = facts.get('recoveryBlock')
        if block is not None:
            require(isinstance(block, dict) and block.get('provenanceVerified') is True
                    and block.get('state') in {'blocked_permanent', 'blocked_dependency',
                                               'request_unknown', 'inspection_failed'}
                    and identifier(block.get('reasonCode')), 'untrusted_recovery_block')
            return dict(result, reason=block['state'], reasonCode=block['reasonCode'])
        return dict(result, decision='would_dispatch', reason='due_unverified')
    except (InvalidEvidence, KeyError, TypeError, ValueError, AttributeError) as exc:
        return dict(result, reason=str(exc) if isinstance(exc, InvalidEvidence) else 'malformed_facts')


def trial_status(ledger, now):
    states, meta, _ = _replay(ledger)
    at = clock(stamp(now))
    require(not ledger['events'] or at >= clock(ledger['events'][-1]['event']['at']),
            'status_clock_before_journal')
    first_failures = [value['firstFailure'] for value in states.values() if value['firstFailure']]
    failures = [dict(item, requestId=key) for key, value in states.items() for item in value['history']
                if item['type'] in {'failed', 'rejected'}]
    unknowns = [key for key, value in states.items() if value['stage'] == 'delivery_unknown']
    unresolved = [key for key, value in states.items()
                  if value['stage'] in {'requested', 'received', 'executing', 'collected', 'delivery_unknown'}]
    actual = [value for value in states.values() if value['stage'] == 'output_verified'
              and value['request']['batch'] == 'capture' and value['request']['sourceKind'] == 'trial_live']
    inspections = [value for value in states.values() if value['stage'] == 'output_verified'
                   and value['request']['batch'] == 'inspection' and value['request']['sourceKind'] == 'trial_live']
    start = clock(meta['firstVerifiedCycleAt']) if meta['firstVerifiedCycleAt'] else None
    end = clock(meta['windowEndsAt']) if meta['windowEndsAt'] else None
    expected, expected_inspections = [], []
    if start:
        cursor = start.replace(minute=0, second=0, microsecond=0)
        while cursor + GRACE <= min(at, end):
            expected_inspections.append(stamp(cursor))
            if due_slot('capture', cursor) is not None:
                expected.append(stamp(cursor))
            cursor += timedelta(hours=1)
    observed = {value['request']['dueAt'] for value in actual}
    missing = [slot for slot in expected if slot not in observed]
    inspected = {value['request']['dueAt'] for value in inspections}
    missing_inspections = [slot for slot in expected_inspections if slot not in inspected]
    cycle_slots = {states[cycle['requestId']]['request']['dueAt'] for cycle in meta['cycles']}
    missing_cycles = [slot for slot in expected if slot not in cycle_slots]
    summaries = []
    problems = []
    for key, value in states.items():
        if value['request']['batch'] != 'inspection' or value['collected'] is None:
            continue
        summary = copy.deepcopy(value['collected']['summary'])
        summaries.append({'requestId': key, 'dueAt': value['request']['dueAt'], 'stage': value['stage'],
                          'sourceKind': value['request']['sourceKind'], 'summary': summary})
        reasons = []
        if not summary['inspectionComplete']:
            reasons.append('inspection_incomplete')
        if summary['decisionMismatches']:
            reasons.append('decision_mismatch')
        agreement = summary['dataAgreement']['state']
        active_hour = due_slot('capture', value['request']['dueAt']) is not None
        if active_hour and agreement != 'match' or not active_hour and agreement in {'mismatch', 'incomplete'}:
            reasons.append('data_' + agreement)
        if summary['productionWriteCalls']:
            reasons.append('production_write_reported')
        if reasons:
            problems.append({'requestId': key, 'dueAt': value['request']['dueAt'], 'reasons': reasons})
    coverage_complete = bool(start and at >= end and not missing and not missing_inspections
                             and not missing_cycles and not unresolved)
    # A successful 72-hour observation is a review input, never an automatic cutover.
    complete = bool(coverage_complete and not failures and not problems and not meta['materialChangeAfterStart'])
    return {'schemaVersion': 2, 'trialId': ledger['trial']['trialId'],
            'firstVerifiedCycleAt': meta['firstVerifiedCycleAt'], 'windowEndsAt': meta['windowEndsAt'],
            'currentEpoch': meta['currentEpoch'], 'epochs': copy.deepcopy(meta['epochs']),
            'materialChangeAfterStart': meta['materialChangeAfterStart'], 'failureCount': len(failures),
            'firstFailures': first_failures, 'failureEvents': failures, 'unresolvedRequests': unresolved,
            'unresolvedStages': {key: states[key]['stage'] for key in unresolved}, 'deliveryUnknownRequests': unknowns,
            'missingCaptureSlots': missing, 'missingInspectionSlots': missing_inspections,
            'missingCycleSlots': missing_cycles, 'expectedInspectionSlots': len(expected_inspections),
            'expectedCaptureSlots': len(expected), 'liveCaptureOutputs': len(actual),
            'verifiedInspectionOutputs': len(inspections), 'inspectionSummaries': summaries,
            'comparisonProblems': problems, 'verifiedCycles': len(meta['cycles']),
            'observationWindowElapsed': bool(end and at >= end),
            'observationCoverageComplete': coverage_complete, 'observationWindowComplete': complete,
            'readyForCutover': False, 'requiresReview': True, 'productionActionsAuthorized': 0,
            'reportedProductionWriteCalls': sum(row['summary']['productionWriteCalls'] for row in summaries),
            'productionWritesExternallyVerified': False,
            'existingSevenDayEvaluationChanged': False}
