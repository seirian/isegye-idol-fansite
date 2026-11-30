#!/usr/bin/env python3
"""Create/identify immutable trial requests; no network and no production writes."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

import batch_v2_core as core
from batch_v2_store import parse

VARIABLES = {'capture': 'ISEGYE_ALBUMS_PAUSED', 'albums': 'ISEGYE_ALBUMS_PAUSED',
    'schedule': 'ISEGYE_SCHEDULE_PAUSED', 'music': 'ISEGYE_MUSIC_PAUSED',
    'history': 'ISEGYE_HISTORY_PAUSED', 'playground': 'ISEGYE_PLAYGROUND_PAUSED',
    'catalog': 'ISEGYE_VIDEO_CATALOG_PAUSED', 'production': 'PRODUCTION_PAUSED'}
ROOT = Path(__file__).resolve().parents[1]


def validate_manifest(config, root=ROOT):
    manifest = config.get('codeManifest')
    core.require(isinstance(manifest, dict) and manifest and core.digest(manifest) == config['codeRevision'],
                 'code_manifest_mismatch')
    for name, expected in manifest.items():
        core.require(isinstance(name, str) and not name.startswith('/') and '..' not in name.split('/')
                     and re.fullmatch(r'[A-Za-z0-9_./-]+', name) and core.sha(expected), 'unsafe_manifest_path')
        path = root / name
        core.require(path.is_file() and not path.is_symlink()
                     and root.resolve() in path.resolve().parents, 'manifest_file_missing')
        core.require(hashlib.sha256(path.read_bytes()).hexdigest() == expected, 'code_file_changed')


def combine_pauses(snapshot, environ):
    # V1's independent capture reads repository variables; production workers
    # additionally use environment overrides. The trial honors either stop.
    core.require(isinstance(snapshot, dict) and snapshot.get('schemaVersion') == 1, 'invalid_pause_snapshot')
    snapshot = json.loads(json.dumps(snapshot))
    def flag(name):
        return {'true': True, 'false': False, '': False}.get(environ.get(name))
    def union(left, right):
        return True if left is True or right is True else False if left is False and right is False else None
    repository = {batch: flag(name) for batch, name in VARIABLES.items()}
    for batch in VARIABLES:
        snapshot['pauses']['batches'][batch] = union(snapshot['pauses']['batches'].get(batch), repository[batch])
    snapshot['pauses']['global'] = union(snapshot['pauses'].get('global'), flag('PRODUCTION_PAUSED'))
    snapshot['provenance']['repositoryScopeChecked'] = True
    snapshot['provenance']['repositoryPauses'] = repository
    return snapshot


def select(config, environ=os.environ, git=None):
    validate_manifest(config)
    core.require(environ.get('GITHUB_REPOSITORY') == core.REPOSITORY
                 and environ.get('GITHUB_REF') == 'refs/heads/' + config['trialBranch']
                 and environ.get('GITHUB_EVENT_NAME') == 'push', 'trial_push_only')
    revision = environ.get('GITHUB_SHA')
    core.require(core.sha(revision, (40,)), 'invalid_checkout_sha')
    if git is None:
        def git(args):
            return subprocess.check_output(['git', *args], cwd=ROOT, text=True, timeout=15).strip()
    core.require(git(['rev-parse', 'HEAD']) == revision, 'checkout_mismatch')
    changed = git(['diff-tree', '--no-commit-id', '--name-status', '-r', revision]).splitlines()
    prefix = 'trial/requests/' + config['trialId'] + '/'
    core.require(len(changed) == 1 and changed[0].startswith('A\t' + prefix), 'single_immutable_request_required')
    path = changed[0].split('\t', 1)[1]
    core.require(bool(re.fullmatch(re.escape(prefix) + r'\d{4}-\d{2}-\d{2}T\d{2}\.json', path)),
                 'invalid_request_path')
    file = ROOT / path
    core.require(file.is_file() and not file.is_symlink(), 'request_file_required')
    request = core.validate_request(parse(file.read_bytes()), config)
    expected = prefix + core.clock(request['dueAt']).strftime('%Y-%m-%dT%H.json')
    core.require(path == expected and request['batch'] == 'inspection'
                 and request['sourceKind'] == 'trial_live', 'request_slot_mismatch')
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    make = sub.add_parser('make')
    make.add_argument('--config-path', required=True)
    make.add_argument('--at')
    make.add_argument('--output')
    choose = sub.add_parser('select')
    choose.add_argument('--config-path', required=True)
    choose.add_argument('--pause-output', required=True)
    summary = sub.add_parser('summarize')
    summary.add_argument('--output-dir', required=True)
    summary.add_argument('--budget-path', required=True)
    args = parser.parse_args()
    if args.command == 'summarize':
        report = Path(args.output_dir) / 'batch-v2-verification.json'
        if not report.exists():
            report = Path(args.output_dir) / 'batch-v2-report.json'
        data = parse(report.read_bytes()) if report.exists() else {'status': 'no_verified_output'}
        safe = {key: data[key] for key in ('status', 'trialId', 'requestId', 'checkedAt', 'captureStatus') if key in data}
        safe['mode'] = 'isolated_trial_no_production_publish'
        if Path(args.budget_path).exists():
            budget = parse(Path(args.budget_path).read_bytes())
            safe['githubRestBudget'] = {key: budget[key] for key in ('calls', 'maxCalls', 'reserve', 'scope') if key in budget}
        text = '## Isolated V2 trial\n\n```json\n' + json.dumps(safe, indent=2) + '\n```\n'
        if os.environ.get('GITHUB_STEP_SUMMARY'):
            with open(os.environ['GITHUB_STEP_SUMMARY'], 'a') as output:
                output.write(text)
        print(json.dumps(safe))
        return
    config = core.normalize_config(parse(Path(args.config_path).read_bytes()))
    if args.command == 'make':
        validate_manifest(config)
        now = core.clock(args.at) if args.at else datetime.now(timezone.utc)
        request = core.make_request(config, 'inspection', now.replace(minute=0, second=0, microsecond=0).isoformat(),
                                    now.isoformat(), source_kind='trial_live')
        text = core.canonical(request).decode() + '\n'
        if args.output:
            Path(args.output).write_text(text)
        else:
            print(text, end='')
    else:
        path = select(config)
        snapshot = combine_pauses(parse(os.environ['POLICY_JSON'].encode()), os.environ)
        Path(args.pause_output).write_bytes(core.canonical(snapshot) + b'\n')
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('request_path=' + path + '\n')


if __name__ == '__main__':
    main()
