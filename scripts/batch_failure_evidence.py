"""Emit fixed, non-secret failure evidence; never retries or changes production.

Recovery can suppress a repeated deterministic failure only after the exact
run/attempt artifact and these relevant code/input digests have been checked.
Unrelated catalog commits cannot silently reopen the same deployment failure.
"""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import hashlib
import json
import os
import re

ROOT = Path(__file__).resolve().parents[1]
REPO = 'seirian/isegye-idol-fansite'
WORKFLOW = 'production.yml'
REASONS = {
    'production_directory_conflict': ('permanent', 'deploy'),
    'production_lock_busy': ('blocked', 'deploy'),
    'production_lock_recovery_busy': ('blocked', 'deploy'),
    'production_lock_owner_changed': ('permanent', 'deploy'),
    'production_lock_release_failed': ('permanent', 'deploy'),
    'production_recovery_required': ('permanent', 'deploy'),
    'production_lock_request_unknown': ('unknown', 'deploy'),
    'music_source_identity_changed': ('permanent', 'prepare'),
    'music_source_access_denied': ('permanent', 'prepare'),
    'required_music_source_unavailable': ('permanent', 'prepare'),
    'music_source_transport_failed': ('transient', 'prepare'),
    'music_source_inspection_unknown': ('unknown', 'prepare'),
    'production_validation_failed': ('permanent', 'prepare'),
    'production_prepare_unclassified': ('unknown', 'prepare'),
    'production_deploy_unclassified': ('unknown', 'deploy'),
    'production_monitor_unclassified': ('unknown', 'install-monitor'),
}
DEPLOY_CODE = ('scripts/inour_sftp.py', 'scripts/production_lock.py',
               'scripts/deploy_google_access.py', 'scripts/batch_failure_evidence.py', '.github/workflows/production.yml')
PREPARE_CODE = ('scripts/check_music_video_sources.py', 'scripts/music_source_availability.py',
                'scripts/music_video_sources.py', 'scripts/batch_failure_evidence.py', '.github/workflows/production.yml')
MUSIC_INPUT = ('catalog/video-sources.json', 'catalog/video-sources.tsv')
GENERIC_REASONS = {
    'prepare': 'production_prepare_unclassified',
    'deploy': 'production_deploy_unclassified',
    'install-monitor': 'production_monitor_unclassified',
}
MUTATION_UNKNOWN_REASONS = frozenset(('production_lock_request_unknown',
    'production_deploy_unclassified', 'production_monitor_unclassified'))
VALIDATION_BASE = ('.github/workflows/production.yml', 'package.json',
                   'auth/composer.json', 'auth/composer.lock')
VALIDATION_ROOTS = ('scripts', 'tests', 'auth', 'visuals', 'src', 'styles')
VALIDATION_SUFFIXES = {'.py', '.php', '.js', '.mjs', '.cjs', '.html', '.css', '.json', '.tsv', '.txt', '.lock'}
GENERATED_DIRECTORIES = {'vendor', 'node_modules', '__pycache__', 'dist', '.git'}


def validation_material(root):
    """Hash the validation contract, code and in-tree fixtures, not live catalog data.

    Generated vendors/caches/build outputs are not validation inputs and must not
    make producer and recovery identities disagree. No file contents are emitted.
    A data-only correction may require an explicitly reviewed preflight; it does
    not silently authorize another attempt of an unchanged validation failure.
    """
    paths = set(VALIDATION_BASE)
    for folder in VALIDATION_ROOTS:
        if (root/folder).is_symlink():
            raise ValueError('Unsafe failure identity directory')
        for directory, children, names in os.walk(root/folder):
            children[:] = [name for name in children if name not in GENERATED_DIRECTORIES]
            if any((Path(directory)/name).is_symlink() for name in children):
                raise ValueError('Unsafe failure identity directory')
            for name in names:
                path = Path(directory)/name
                if path.suffix in VALIDATION_SUFFIXES:
                    paths.add(path.relative_to(root).as_posix())
                    if len(paths) > 4096:
                        raise ValueError('Failure identity material budget exceeded')
    if (root/'package-lock.json').exists():
        paths.add('package-lock.json')
    if len(paths) > 4096:
        raise ValueError('Failure identity material budget exceeded')
    return tuple(sorted(paths))


def material_digest(root, paths):
    digest = hashlib.sha256()
    total = 0
    for name in sorted(paths):
        path = root/name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4_000_000:
            raise ValueError('Failure identity material unavailable')
        total += path.stat().st_size
        if total > 64_000_000:
            raise ValueError('Failure identity byte budget exceeded')
        raw = path.read_bytes()
        digest.update(name.encode()+b'\0'+len(raw).to_bytes(8, 'big')+raw)
    return digest.hexdigest()


def identities(reason, root=ROOT):
    _, stage = REASONS[reason]
    if reason == 'production_validation_failed' or reason in GENERIC_REASONS.values():
        return {'codeIdentity': material_digest(root, validation_material(root)),
                'inputIdentity': material_digest(root, ())}
    return {'codeIdentity': material_digest(root, DEPLOY_CODE if stage == 'deploy' else PREPARE_CODE),
            'inputIdentity': material_digest(root, () if stage == 'deploy' else MUSIC_INPUT)}


def read_document(root, name):
    path = root/name
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError('Unsafe failure source')
    value = json.loads(path.read_bytes())
    if not isinstance(value, dict):
        raise ValueError('Invalid failure source')
    return value


def classify(root, stage):
    if stage == 'install-monitor':
        return None
    if stage == 'deploy':
        report = read_document(root, 'auth-deployment.json')
        if not report:
            return None
        lock = report.get('productionLock') or {}
        if report.get('manualRecoveryRequired') is True:
            return 'production_recovery_required'
        if lock.get('state') == 'acquire_unknown':
            return 'production_lock_request_unknown'
        if lock.get('state') == 'cleanup_failed':
            return 'production_lock_release_failed'
        if report.get('status') == 'deployed_and_verified' and report.get('lockRemoved') is True:
            return None
        return {
            'Refusing existing directory': 'production_directory_conflict',
            'Production lock busy; existing owner preserved': 'production_lock_busy',
            'Production deployment in progress': 'production_lock_busy',
            'Production lock recovery in progress; writer stopped': 'production_lock_recovery_busy',
            'Production lock owner changed; cleanup refused': 'production_lock_owner_changed',
        }.get(report.get('reason'))
    report = read_document(root, 'test-results/music-sources/source-audit.json')
    if not report or report.get('deploymentAllowed') is True:
        return None
    failed = [r for r in report.get('results', []) if isinstance(r, dict) and r.get('ok') is False
              and r.get('availability') != 'unavailable']
    if not failed:
        return None
    codes = {r.get('reasonCode') for r in failed}
    if 'uploader_identity_changed' in codes:
        return 'music_source_identity_changed'
    if any(r.get('metadataStatus') in (401, 403) for r in failed):
        return 'music_source_access_denied'
    if all(r.get('stage') == 'metadata' and r.get('metadataStatus') == 404 for r in failed):
        return 'required_music_source_unavailable'
    if all(r.get('metadataStatus') in (429, 500, 502, 503, 504) for r in failed):
        return 'music_source_transport_failed'
    return 'music_source_inspection_unknown'


def build(root, stage, env, at=None):
    if (env.get('GITHUB_REPOSITORY') != REPO or env.get('GITHUB_REF') != 'refs/heads/main'
            or not re.fullmatch(r'[0-9a-f]{40}', env.get('GITHUB_SHA', ''))
            or not re.fullmatch(r'[1-9][0-9]*', env.get('GITHUB_RUN_ID', ''))
            or not re.fullmatch(r'[1-9][0-9]*', env.get('GITHUB_RUN_ATTEMPT', ''))):
        raise ValueError('Verified failure context required')
    if stage not in GENERIC_REASONS:
        raise ValueError('Unrecognized failure stage')
    outcome = env.get('BATCH_STAGE_OUTCOME', '')
    validation = env.get('BATCH_VALIDATION_OUTCOME', '')
    if outcome not in ('', 'success', 'failure', 'cancelled'):
        raise ValueError('Invalid stage outcome')
    if validation not in ('', 'success', 'failure', 'cancelled', 'skipped'):
        raise ValueError('Invalid validation outcome')
    failed = outcome in ('failure', 'cancelled')
    classification = 'classified'
    if stage == 'prepare' and failed and validation == 'failure':
        reason = 'production_validation_failed'
    else:
        try:
            reason = classify(root, stage)
        except (ValueError, OSError, TypeError, KeyError, AttributeError):
            if not failed:
                raise
            reason = None
            classification = 'source_invalid'
    if reason is None and failed:
        reason = GENERIC_REASONS[stage]
        if classification != 'source_invalid':
            classification = 'unclassified'
    if reason is None:
        return None
    retry, expected_stage = REASONS[reason]
    if stage != expected_stage:
        raise ValueError('Failure stage mismatch')
    result = {'schemaVersion': 1, 'kind': 'batch_failure', 'repository': REPO,
            'workflow': WORKFLOW, 'stage': stage, 'commit': env['GITHUB_SHA'],
            'runId': int(env['GITHUB_RUN_ID']), 'runAttempt': int(env['GITHUB_RUN_ATTEMPT']),
            'checkedAt': (at or datetime.now(timezone.utc)).isoformat(),
            'reasonCode': reason, 'retryClass': retry, **identities(reason, root)}
    if outcome:
        result.update(stageOutcome=outcome, classification=classification)
    if reason == 'production_validation_failed':
        result['validationOutcome'] = validation
    return result


def trusted_failure(value, run, at, root=ROOT):
    from batch_publication_evidence import clock
    reason = value.get('reasonCode')
    if (value.get('schemaVersion') != 1 or value.get('kind') != 'batch_failure'
            or value.get('repository') != REPO or value.get('workflow') != WORKFLOW
            or value.get('commit') != run.get('head_sha') or value.get('runId') != run['id']
            or type(value.get('runId')) is not int or type(value.get('runAttempt')) is not int
            or value.get('runAttempt') != run['run_attempt'] or reason not in REASONS
            or (value.get('retryClass'), value.get('stage')) != REASONS[reason]):
        raise ValueError('Untrusted failure report')
    if reason in GENERIC_REASONS.values() or reason == 'production_validation_failed':
        if (value.get('stageOutcome') not in ('failure', 'cancelled')
                or (reason == 'production_validation_failed' and value.get('validationOutcome') != 'failure')):
            raise ValueError('Missing failed stage outcome')
    checked = clock(value['checkedAt'])
    started = clock(run.get('run_started_at') or run['created_at'])
    if not started <= checked <= at:
        raise ValueError('Failure evidence clock mismatch')
    if any(not isinstance(value.get(key), str) or not re.fullmatch(r'[0-9a-f]{64}', value[key])
           for key in ('codeIdentity', 'inputIdentity')):
        raise ValueError('Invalid failure identity')
    current = identities(reason, root)
    material_changed = any(value.get(key) != digest for key, digest in current.items())
    if material_changed and reason not in MUTATION_UNKNOWN_REASONS:
        return None  # Related code or reviewed inputs changed; old block is not current.
    result = {key: value[key] for key in ('reasonCode', 'retryClass', 'stage',
                                         'codeIdentity', 'inputIdentity', 'runId', 'runAttempt', 'checkedAt')}
    if material_changed:
        # A code change cannot establish the result of an earlier remote write.
        result['currentMaterialMatches'] = False
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workflow', choices=[WORKFLOW], required=True)
    parser.add_argument('--stage', choices=list(GENERIC_REASONS), required=True)
    args = parser.parse_args(argv)
    report = build(ROOT, args.stage, os.environ)
    if report:
        (ROOT/'batch-failure.json').write_text(json.dumps(report, sort_keys=True, indent=2)+'\n')
        print(json.dumps(report, sort_keys=True))
    else:
        print(json.dumps({'state': 'no_classified_failure', 'stage': args.stage}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
