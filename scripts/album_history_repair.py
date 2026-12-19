#!/usr/bin/env python3
"""Finite, reviewed history-only repair for R-05 incident 49258105181.

No public-source collection, freshness override, account access or dispatch.
Normal album publishing is unchanged. Production entry requires a separate
manual workflow, exact immutable audit approval and the common writer queue.
"""
from copy import deepcopy
from datetime import timedelta
from io import BytesIO
from pathlib import Path
import argparse
import hashlib
import json
import os
import re
import stat
import time
import zipfile

from album_hourly import KINDS, ROOT, allowed, clock, now, night_deadline
from album_capture_recovery import capture_document, read_capture, SOURCES, WORKFLOW as CAPTURE_WORKFLOW
from album_observation_archive import API, request

REPO = 'seirian/isegye-idol-fansite'
WORKFLOW = '.github/workflows/album-history-repair.yml'
MANIFEST = ROOT/'catalog/album-history-repair-20261214.json'
WORK = ROOT/'album-history-repair-work'
REPORT = 'album-history-repair-report.json'
PROOF = 'source-proof.json'
MAX_BYTES = 8_000_000
MAX_AGE = timedelta(days=30)
MAX_AUDIT_AGE = timedelta(hours=24)


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, separators=(',', ':'), sort_keys=True)+'\n').encode()


def sha_or_none(raw):
    return None if raw is None else digest(raw)


def manifest():
    raw = MANIFEST.read_bytes()
    data = json.loads(raw)
    require(data.get('schemaVersion') == 1 and data.get('repository') == REPO
            and data.get('incidentRun') == 49258105181 and data.get('incidentAttempt') == 1
            and data.get('maxPoints') == 288 and len(data.get('captures', [])) == 6
            and len(data.get('trackBindings', {})) == 24, 'Unexpected repair scope')
    require(len({row['artifactId'] for row in data['captures']}) == 6
            and len({row['runId'] for row in data['captures']}) == 6
            and len({clock(row['sourceAt']) for row in data['captures']}) == 6
            and len({row[0] for row in data['trackBindings'].values()}) == 24,
            'Duplicate repair scope')
    return data, digest(raw)


def exact_run(run, run_id, attempt, commit, workflow, event):
    require(run.get('id') == run_id and type(run.get('run_attempt')) is int
            and run['run_attempt'] == attempt and run.get('head_sha') == commit
            and run.get('head_branch') == 'main' and run.get('path') == workflow
            and run.get('event') == event and run.get('status') == 'completed'
            and run.get('conclusion') == 'success'
            and run.get('repository', {}).get('full_name') == REPO
            and run.get('head_repository', {}).get('full_name') == REPO,
            'Original run or attempt differs')


def exact_artifact(getter, run_id, name, artifact_id, commit, expected_digest, size=None):
    result = getter(f'/actions/runs/{run_id}/artifacts?per_page=100')
    rows, total = result.get('artifacts'), result.get('total_count')
    require(isinstance(rows, list) and len(rows) <= 100 and type(total) is int
            and total == len(rows) and len({r['id'] for r in rows}) == len(rows),
            'Incomplete artifact inventory')
    matches = [r for r in rows if r.get('name') == name]
    require(len(matches) == 1, 'Artifact name absent or ambiguous')
    item = matches[0]
    provenance = item.get('workflow_run', {})
    require(item.get('id') == artifact_id and item.get('expired') is False
            and item.get('digest') == expected_digest
            and type(item.get('size_in_bytes')) is int and 0 < item['size_in_bytes'] <= MAX_BYTES
            and (size is None or item['size_in_bytes'] == size)
            and provenance.get('id') == run_id and provenance.get('head_sha') == commit
            and provenance.get('head_branch') == 'main', 'Artifact provenance differs')
    raw = getter(f'/actions/artifacts/{artifact_id}/zip', binary=True)
    require(isinstance(raw, bytes) and len(raw) == item['size_in_bytes']
            and 'sha256:'+digest(raw) == expected_digest, 'Artifact bytes differ')
    return raw


def verified_capture(raw, spec, proof, at):
    """Use original check clock for original validation; separately enforce age."""
    require(len(raw) == spec['size'] and 'sha256:'+digest(raw) == spec['digest'],
            'Reviewed capture bytes differ')
    document = capture_document(raw, spec['digest'])
    checked = clock(document['checkedAt'])
    stamp = clock(spec['sourceAt'])
    require(timedelta(0) <= at-checked <= MAX_AGE
            and timedelta(0) <= at-stamp <= MAX_AGE and allowed(stamp)
            and clock(proof['startedAt'])-timedelta(minutes=2) <= checked <= clock(proof['endedAt']),
            'Capture outside reviewed clock or retention window')
    result = read_capture(raw, spec['digest'], spec['runId'], spec['runAttempt'], at=checked)
    require(result['status'] == 'complete' and set(result['charts']) == set(KINDS)
            and all(clock(chart['sourceAt']) == stamp for chart in result['charts'].values()),
            'Reviewed capture is not the exact complete hour')
    return result


def retrieve_sources(scope, getter, at, folder):
    folder.mkdir(parents=True, exist_ok=False)
    proof = []
    for spec in scope['captures']:
        run = getter(f"/actions/runs/{spec['runId']}/attempts/{spec['runAttempt']}")
        exact_run(run, spec['runId'], spec['runAttempt'], spec['commit'], CAPTURE_WORKFLOW, spec['event'])
        item = {'runId': spec['runId'], 'startedAt': run['run_started_at'], 'endedAt': run['updated_at']}
        raw = exact_artifact(getter, spec['runId'],
            f"melon-chart-capture-{spec['runId']}-{spec['runAttempt']}",
            spec['artifactId'], spec['commit'], spec['digest'], spec['size'])
        verified_capture(raw, spec, item, at)
        (folder/f"capture-{spec['runId']}.zip").write_bytes(raw)
        proof.append(item)
    (folder/PROOF).write_bytes(encoded(proof))


def read_sources(scope, folder, at):
    proofs = json.loads((folder/PROOF).read_bytes())
    require(isinstance(proofs, list) and len(proofs) == len(scope['captures']),
            'Source proof count differs')
    result = []
    for spec, proof in zip(scope['captures'], proofs):
        require(proof['runId'] == spec['runId'], 'Source proof order differs')
        result.append(verified_capture((folder/f"capture-{spec['runId']}.zip").read_bytes(),
                                      spec, proof, at))
    return result


def valid_observation(point, track_id):
    rank = point.get('rank')
    return (point.get('trackId') == track_id and
        ((point.get('status') == 'ranked' and type(rank) is int and 1 <= rank <= 100)
         or (point.get('status') == 'out' and rank is None)))


def history_index(rows):
    require(isinstance(rows, list) and len(rows) <= 1440, 'Unexpected history size')
    index = {}
    for row in rows:
        require(isinstance(row, dict), 'Unexpected observation')
        stamp = clock(row['at'])
        require(stamp not in index, 'Ambiguous duplicate source time')
        index[stamp] = row
    return index


def make_candidate(data, scope, captures):
    """Only append/replace explicit error placeholders at reviewed source times.

    Existing ranked/out evidence wins; conflicting evidence blocks apply.
    No metadata, asset, source clock, publication or health stamp is changed.
    """
    require(data.get('feed') == 'daily-albums', 'Existing album feed required')
    bindings = scope['trackBindings']
    require(len(captures) == len(scope['captures']), 'Missing reviewed captures')
    live = {sid: [row['melon']['trackId'], row['melon'].get('albumId')]
            for sid, row in data['tracks'].items() if row.get('melon', {}).get('trackId')}
    require(live == bindings and all(data['tracks'][sid]['melon'].get('state') == 'ok'
            for sid in bindings), 'Live Melon identities differ from reviewed scope')
    candidate = deepcopy(data)
    stats = {'addedPoints': 0, 'replacedErrorPoints': 0, 'alreadyPresent': 0, 'conflicts': 0,
             'rankedPoints': 0, 'outPoints': 0, 'sourceHours': []}
    for spec, captured in zip(scope['captures'], captures):
        stamp = clock(spec['sourceAt'])
        require(allowed(stamp) and stamp == stamp.replace(minute=0,second=0,microsecond=0),
                'Unapproved source hour')
        require(captured.get('status') == 'complete' and set(captured['charts']) == set(KINDS)
                and captured.get('runId') == spec['runId'] and
                captured.get('runAttempt') == spec['runAttempt'], 'Capture identity differs')
        stats['sourceHours'].append(stamp.isoformat())
        for kind in KINDS:
            chart = captured['charts'][kind]
            require(clock(chart['sourceAt']) == stamp and chart.get('source') == SOURCES[kind]
                    and len(chart['rows']) == 100, 'Unexpected source chart')
            ranks = dict(chart['rows'])
            require(len(ranks) == 100 and all(type(v) is int for v in ranks.values())
                    and set(ranks.values()) == set(range(1,101))
                    and all(isinstance(k, str) and re.fullmatch(r'[0-9]{1,12}', k) for k in ranks),
                    'Incomplete source chart')
            alias = kind.removeprefix('melon_')+'History'
            for sid, (track_id, _) in bindings.items():
                item = candidate['tracks'][sid]
                charts = item.setdefault('charts', {})
                rows = charts.get(kind, [])
                melon = item['melon']
                require(melon.get(alias, []) == rows, 'History aliases differ')
                index = history_index(rows)
                rank = ranks.get(track_id)
                point = {'at': stamp.isoformat(), 'trackId': track_id, 'rank': rank,
                         'status': 'ranked' if rank is not None else 'out'}
                stats['rankedPoints' if rank is not None else 'outPoints'] += 1
                old = index.get(stamp)
                if old is not None and valid_observation(old, track_id):
                    if old['rank'] != rank or old['status'] != point['status']:
                        stats['conflicts'] += 1
                    else:
                        stats['alreadyPresent'] += 1
                    continue
                if old is not None:
                    require(old.get('trackId') == track_id and old.get('status') == 'error'
                            and old.get('rank') is None, 'Unexpected existing source point')
                    stats['replacedErrorPoints'] += 1
                else:
                    stats['addedPoints'] += 1
                index[stamp] = point
                require(len(index) <= 1440, 'Repair would evict prior observations')
                merged = [index[t] for t in sorted(index)]
                charts[kind] = merged
                melon[alias] = deepcopy(merged)
    total = sum(stats[key] for key in ('addedPoints','replacedErrorPoints','alreadyPresent','conflicts'))
    require(total == scope['maxPoints'] == len(bindings)*len(captures)*len(KINDS),
            'Repair point budget differs')
    require(stats['rankedPoints']+stats['outPoints'] == total, 'Incomplete point ledger')
    # Prove all non-history fields are byte-semantically identical.
    def strip(doc):
        result = deepcopy(doc)
        for sid in bindings:
            item = result['tracks'][sid]
            for kind in KINDS:
                item.get('charts', {}).pop(kind, None)
                item['melon'].pop(kind.removeprefix('melon_')+'History', None)
        return result
    require(strip(candidate) == strip(data), 'Non-history data changed')
    return candidate, stats


def active_release(remote, production_fence=None):
    import album_runtime as runtime
    return (runtime.active(remote) if production_fence is None else
            runtime.active(remote, production_fence=production_fence))


def observe(remote, own_lock=None, *, production_fence=None):
    import album_runtime as runtime
    from daily_albums import asset_entries, validate
    router, release, release_path = active_release(remote, production_fence)
    runtime.owned(remote)
    directory = remote.info(runtime.DIR)
    require(directory is not None and stat.S_IMODE(directory.st_mode) == 0o700,
            'Album directory is not private')
    lock_path = runtime.path('.lock')
    if own_lock is None:
        require(remote.info(lock_path) is None, 'Album lock already present')
    else:
        require(remote.read(lock_path) == own_lock, 'Repair lock ownership changed')
    modes = {}
    for name in ('.owner', 'current.json', 'previous.json'):
        info = remote.info(runtime.path(name))
        require(info is not None or name == 'previous.json', 'Existing feed file missing')
        modes[name] = None if info is None else stat.S_IMODE(info.st_mode)
        require(info is None or modes[name] == 0o600, 'Existing feed file is not private')
    raw = remote.read(runtime.path('current.json'))
    require(isinstance(raw, bytes) and 0 < len(raw) <= MAX_BYTES, 'Existing feed missing')
    data = validate(runtime.decode(raw), exact=True)
    require(data.get('feed') == 'daily-albums', 'Wrong feed')
    assets = {}
    entries = asset_entries(data)
    if entries:
        remote.directory(runtime.path('assets'))
    for sha in sorted(entries):
        path = runtime.path('assets/'+sha+'.webp')
        info = remote.info(path)
        require(info is not None and stat.S_IMODE(info.st_mode) == 0o600,
                'Existing album asset is not private')
        assets[sha] = digest(runtime.image_bytes(remote.read(path), sha))
    protected = {'router': digest(router), 'release': release,
        'buildInfo': sha_or_none(remote.read(release_path+'/build-info.json')),
        'owner': sha_or_none(remote.read(runtime.path('.owner'))),
        'siteOwner': sha_or_none(remote.read(runtime.d.ROOT+'/.isegye-owner')),
        'previous': sha_or_none(remote.read(runtime.path('previous.json'))),
        'assets': assets, 'fileModes': modes, 'directoryMode': 0o700,
        'sharedProtected': remote.snapshot()}
    require(active_release(remote, production_fence)[0] == router and remote.read(runtime.path('current.json')) == raw,
            'Live snapshot changed during inspection')
    if own_lock is None:
        require(remote.info(lock_path) is None, 'Album lock appeared during inspection')
    else:
        require(remote.read(lock_path) == own_lock, 'Repair lock changed during inspection')
    return raw, data, protected


def plan(remote, scope, scope_sha, captures, commit, own_lock=None, *, production_fence=None):
    from daily_albums import validate
    options = {} if production_fence is None else {'production_fence': production_fence}
    before, data, protected = observe(remote, own_lock, **options)
    candidate, stats = make_candidate(data, scope, captures)
    # No fresh=True here: this route cannot change any collection/health clocks.
    # Normal runtime.publish() still requires fresh=True and complete health.
    validate(candidate, exact=True)
    changed = stats['addedPoints']+stats['replacedErrorPoints']
    after = encoded(candidate) if changed else before
    require(len(after) <= MAX_BYTES, 'History candidate exceeds feed budget')
    evidence = {'commit': commit, 'manifestSha256': scope_sha, 'beforeSha256': digest(before),
                'candidateSha256': digest(after), 'protected': protected, 'stats': stats,
                'collectionGeneratedAt': clock(data['generatedAt']).isoformat(),
                'existingPublicationSha256': digest(encoded(data.get('publication')))}
    return evidence, before, after


def audit(remote, scope, scope_sha, captures, commit):
    evidence, before, after = plan(remote, scope, scope_sha, captures, commit)
    stats = evidence['stats']
    status = ('conflict_review_required' if stats['conflicts'] else
              'audit_ready' if before != after else 'already_present')
    return {'status': status, 'mode': 'audit', 'remoteWrites': False, 'lockCreated': False,
            'accountStoreAccessed': False, 'evidence': evidence}, before, after


def private_bytes(remote, path, expected):
    """Read and verify an existing private regular file through the owned transport."""
    info = remote.info(path)
    require(info is not None and stat.S_ISREG(info.st_mode)
            and stat.S_IMODE(info.st_mode) == 0o600 and remote.read(path) == expected,
            'Private file verification failed')


def store_backup(remote, before, report):
    """Retain exact rollback bytes in the private feed; never overwrite a backup."""
    import album_runtime as runtime
    name = '.history-repair-49258105181-before-'+digest(before)+'.json'
    path = runtime.DIR+'/'+name
    report.update(backupAttempted=True, backupVerified=False,
                  backupName=name, backupSha256=digest(before))
    if remote.info(path) is None:
        remote.new(path, before)
        remote.s.chmod(path, 0o600)
    private_bytes(remote, path, before)
    report['backupVerified'] = True
    return path


def replace_private(remote, data, expected, report, *, before_rename=None):
    """Stage private bytes before atomic rename; never expose a 0644 live feed.

    The parent is the verified 0700 owned album directory. The existing
    transport creates an exclusive file and verifies bytes. Keep ambiguous
    staging results for audit rather than guessing or deleting foreign files.
    """
    import album_runtime as runtime
    path = runtime.path('current.json')
    require(remote.read(path) == expected, 'Concurrent feed change')
    temporary = path+'.tmp-history-'+os.urandom(16).hex()
    report.update(stagingOutstanding=True, stagedName=temporary.rsplit('/',1)[1])
    remote.new(temporary, data)
    remote.s.chmod(temporary, 0o600)
    private_bytes(remote, temporary, data)
    if before_rename is not None:
        before_rename()
    require(remote.read(path) == expected, 'Concurrent feed change')
    remote.s.posix_rename(temporary, path)
    require(remote.info(temporary) is None, 'Staged file still present')
    report['stagingOutstanding'] = False
    private_bytes(remote, path, data)


def assert_current_main(commit):
    # Public fixed-repository API: no Actions token in the SFTP stage and no
    # SFTP credential forwarded. An unavailable check stops before publication.
    result = request(API+'/git/ref/heads/main', deadline=time.monotonic()+10)
    require(result.get('object', {}).get('sha') == commit, 'Current main differs')


def apply(remote, scope, scope_sha, captures, commit, approved, report, check_main=assert_current_main,
          *, production_fence=None):
    """Apply only the exact reviewed read-only plan. No retry or foreign unlock."""
    import album_runtime as runtime
    options = {} if production_fence is None else {'production_fence': production_fence}
    lock_path, current_path = runtime.path('.lock'), runtime.path('current.json')
    report['stage'] = 'apply_preflight'
    evidence, before, after = plan(remote, scope, scope_sha, captures, commit, **options)
    require(approved.get('status') == 'audit_ready' and approved.get('mode') == 'audit'
            and approved.get('remoteWrites') is False and approved.get('evidence') == evidence
            and evidence['stats']['conflicts'] == 0 and before != after,
            'Reviewed candidate or live base differs; new audit required')
    report.update(evidence=evidence, remoteWrites=False, publicationAttempted=False,
                  verifiedReadback=False, protectedFilesUnchanged=False,
                  rollbackVerified=False, lockAcquired=False, lockReleased=False,
                  lockRetainedOrUnknown=False, backupAttempted=False,
                  backupVerified=False, stagingOutstanding=False)
    token = os.urandom(32)
    safe_release = False

    def owned_activation_guard():
        require(remote.read(lock_path) == token, 'Repair lock ownership changed')
        router, release, _ = active_release(remote, production_fence)
        protected = evidence['protected']
        require(digest(router) == protected['router'] and release == protected['release']
                and sha_or_none(remote.read(runtime.path('previous.json'))) == protected['previous'],
                'Router, release or prior backup changed')
        private_bytes(remote, runtime.DIR+'/'+report['backupName'], before)

    def publication_guard():
        check_main(commit)
        require(allowed(), 'Repair no longer allowed')
        owned_activation_guard()

    try:
        report['stage'] = 'lock'
        if production_fence is not None:
            check_main(commit)
            active_release(remote, production_fence)
        require(allowed() and remote.info(lock_path) is None, 'Repair no longer allowed or lock present')
        report['remoteWrites'] = True  # attempted; may be uncertain after disconnect
        remote.new(lock_path, token)
        remote.s.chmod(lock_path, 0o600)
        require(remote.read(lock_path) == token, 'Repair lock not verified')
        report['lockAcquired'] = True
        report['stage'] = 'locked_preflight'
        locked, old, new = plan(remote, scope, scope_sha, captures, commit, token, **options)
        require(locked == evidence and old == before and new == after and allowed(),
                'Live evidence changed after lock acquisition')
        report['stage'] = 'main_and_backup_preflight'
        check_main(commit)
        require(allowed() and remote.read(lock_path) == token, 'Repair no longer allowed or owned')
        report['stage'] = 'private_backup'
        backup = store_backup(remote, before, report)
        report['stage'] = 'publish'
        report['publicationAttempted'] = True
        replace_private(remote, after, before, report, before_rename=publication_guard)
        report['stage'] = 'readback'
        current, _, protected = observe(remote, token, **options)
        require(current == after and protected == evidence['protected'], 'Readback or protected files differ')
        private_bytes(remote, backup, before)
        report.update(verifiedReadback=True, protectedFilesUnchanged=True)
        safe_release = True
    except Exception:
        # Never reapply an uncertain remote write. Roll back only the exact own
        # candidate while owner, routing, protected files and existing backup agree.
        try:
            if (remote.read(lock_path) == token
                    and not report['stagingOutstanding']
                    and (not report['backupAttempted'] or report['backupVerified'])):
                if report['backupVerified']:
                    private_bytes(remote, runtime.DIR+'/'+report['backupName'], before)
                current, _, protected = observe(remote, token, **options)
                if current == before and protected == evidence['protected']:
                    safe_release = True
                elif (report['publicationAttempted'] and current == after
                        and report['backupVerified'] and protected == evidence['protected']):
                    replace_private(remote, before, after, report, before_rename=owned_activation_guard)
                    old, _, original = observe(remote, token, **options)
                    require(old == before and original == evidence['protected'], 'Rollback readback differs')
                    report['rollbackVerified'] = True
                    safe_release = True
        except Exception:
            safe_release = False
        raise
    finally:
        try:
            if safe_release and remote.read(lock_path) == token:
                remote.remove_own(lock_path, token)
                report['lockReleased'] = remote.info(lock_path) is None
            if report['remoteWrites'] and not report['lockReleased']:
                # Even a failed return request followed by absence is not a
                # successful release receipt; record the remaining uncertainty.
                report['lockRetainedOrUnknown'] = True
        except Exception:
            report['lockRetainedOrUnknown'] = True
    report['stage'] = 'lock_return'
    require(report['verifiedReadback'] and report['protectedFilesUnchanged']
            and report['backupVerified'] and not report['stagingOutstanding'] and report['lockReleased'],
            'Repair or lock return not fully verified')
    report.update(status='history_published_and_verified', stage='complete')
    return report


def workflow_identity():
    require(os.getenv('GITHUB_REPOSITORY') == REPO and os.getenv('GITHUB_REF') == 'refs/heads/main'
            and os.getenv('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and os.getenv('GITHUB_WORKFLOW_REF') == REPO+'/'+WORKFLOW+'@refs/heads/main'
            and os.getenv('GITHUB_RUN_ATTEMPT') == '1'
            and os.getenv('PRODUCTION_PAUSED') != 'true' and os.getenv('ISEGYE_ALBUMS_PAUSED') != 'true'
            and allowed(), 'Main-only new manual repair within allowed time')
    sha, run = os.getenv('GITHUB_SHA', ''), os.getenv('GITHUB_RUN_ID', '')
    require(re.fullmatch('[0-9a-f]{40}', sha) and re.fullmatch('[1-9][0-9]*', run),
            'Invalid repair execution identity')
    return int(run), sha


def read_audit_zip(raw, expected_digest, commit, run_id, at):
    require(isinstance(raw, bytes) and 0 < len(raw) <= MAX_BYTES
            and 'sha256:'+digest(raw) == expected_digest, 'Audit ZIP digest differs')
    with zipfile.ZipFile(BytesIO(raw)) as z:
        entries = z.infolist()
        require(len(entries) == 1 and entries[0].filename == REPORT
                and 0 < entries[0].file_size <= 100_000 and not entries[0].is_dir()
                and not stat.S_ISLNK(entries[0].external_attr >> 16), 'Unexpected audit ZIP')
        reviewed = json.loads(z.read(REPORT))
    require(reviewed.get('schemaVersion') == 2 and reviewed.get('runId') == run_id
            and reviewed.get('runAttempt') == 1 and reviewed.get('commit') == commit
            and reviewed.get('status') == 'audit_ready' and reviewed.get('mode') == 'audit'
            and reviewed.get('remoteWrites') is False and reviewed.get('accountStoreAccessed') is False
            and reviewed.get('lockCreated') is False, 'Audit was not a ready read-only run')
    require(timedelta(0) <= at-clock(reviewed['checkedAt']) <= MAX_AUDIT_AGE,
            'Reviewed audit expired or future dated')
    ev = reviewed['evidence']
    require(ev.get('commit') == commit
            and all(re.fullmatch('[0-9a-f]{64}', str(ev.get(k,'')))
                    for k in ('beforeSha256','candidateSha256','manifestSha256'))
            and ev['beforeSha256'] != ev['candidateSha256']
            and ev['stats']['conflicts'] == 0
            and 0 < ev['stats']['addedPoints']+ev['stats']['replacedErrorPoints'] <= 288,
            'Reviewed audit candidate differs')
    return reviewed


def prepare(mode, scope, commit, current_run, artifact_id, approved_digest):
    token = os.environ.pop('GH_TOKEN', '')
    require(bool(token), 'Missing read-only Actions token')
    deadline = time.monotonic()+120
    def getter(path, binary=False):
        return request(API+path, token, binary=binary, deadline=deadline)
    if mode == 'apply':
        require(type(artifact_id) is int and artifact_id > 0
                and re.fullmatch('sha256:[0-9a-f]{64}', approved_digest), 'Explicit audit artifact and digest required')
    else:
        require(artifact_id == 0 and not approved_digest, 'Audit cannot carry apply inputs')
    require(getter('/git/ref/heads/main').get('object', {}).get('sha') == commit, 'Main moved')
    retrieve_sources(scope, getter, now(), WORK)
    if mode == 'apply':
        metadata = getter(f'/actions/artifacts/{artifact_id}')
        audit_id = metadata.get('workflow_run', {}).get('id')
        require(type(audit_id) is int and audit_id > 0 and audit_id != current_run, 'Distinct audit run required')
        run = getter(f'/actions/runs/{audit_id}/attempts/1')
        exact_run(run, audit_id, 1, commit, WORKFLOW, 'workflow_dispatch')
        raw = exact_artifact(getter, audit_id, f'album-history-repair-{audit_id}-1',
                             artifact_id, commit, approved_digest)
        reviewed = read_audit_zip(raw, approved_digest, commit, audit_id, now())
        require(clock(run['run_started_at']) <= clock(reviewed['checkedAt']) <= clock(run['updated_at']),
                'Audit report clock outside original execution')
        (WORK/'approved-audit.zip').write_bytes(raw)
        (WORK/'approved-audit-id.json').write_bytes(encoded({'runId': audit_id, 'artifactId': artifact_id}))
    require(getter('/git/ref/heads/main').get('object', {}).get('sha') == commit, 'Main moved during preparation')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=('prepare','execute'))
    parser.add_argument('--mode', required=True, choices=('audit','apply'))
    parser.add_argument('--audit-id', type=int, default=0)
    parser.add_argument('--audit-digest', default='')
    args = parser.parse_args()
    run_id, commit = workflow_identity()
    scope, scope_sha = manifest()
    report = {'schemaVersion': 2, 'status': 'failed', 'mode': args.mode, 'runId': run_id,
              'runAttempt': 1, 'commit': commit, 'checkedAt': now().isoformat(),
              'remoteWrites': False, 'accountStoreAccessed': False,
              'stage': 'source_preparation' if args.phase == 'prepare' else 'source_validation'}
    try:
        if args.phase == 'prepare':
            prepare(args.mode, scope, commit, run_id, args.audit_id, args.audit_digest)
            return 0
        captures = read_sources(scope, WORK, now())
        approved = None
        if args.mode == 'apply':
            identity = json.loads((WORK/'approved-audit-id.json').read_bytes())
            require(identity['artifactId'] == args.audit_id and identity['runId'] != run_id,
                    'Approved audit identity differs')
            approved = read_audit_zip((WORK/'approved-audit.zip').read_bytes(), args.audit_digest,
                                      commit, identity['runId'], now())
            report.update(approvedAuditArtifactId=args.audit_id, approvedAuditDigest=args.audit_digest)
        report['stage'] = 'current_main_check'
        assert_current_main(commit)
        report['stage'] = 'connect'
        from album_runtime import connection
        password = os.environ.pop('ISEGYE_SFTP_PASSWORD', '')
        with night_deadline(), connection(password) as remote:
            if args.mode == 'audit':
                report['stage'] = 'read_only_audit'
                outcome, _, _ = audit(remote, scope, scope_sha, captures, commit)
                report.update(outcome)
                # Public repository artifact contains only bounded evidence;
                # never export the gated live feed or candidate bytes here.
                report['stage'] = 'complete'
            else:
                apply(remote, scope, scope_sha, captures, commit, approved, report)
    except Exception as exc:
        # Do not expose credentials, raw response bodies or lock tokens.
        report.update(status='failed', errorType=type(exc).__name__)
    report['finishedAt'] = now().isoformat()
    (ROOT/REPORT).write_bytes(encoded(report))
    print(json.dumps(report, ensure_ascii=False))
    return int(report['status'] not in ('audit_ready','already_present','history_published_and_verified'))


if __name__ == '__main__':
    raise SystemExit(main())
