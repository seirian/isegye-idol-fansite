#!/usr/bin/env python3
"""Finite R-05 operator-PC runner; no Actions reservation or remote-control agent.

GitHub is read ONLY for source import and existing safety policy. A GitHub
outage is a safe stop, not permission to ignore pause/environment protection.
No scheduler, dispatch, auto-retry, automatic lock recovery or credential file.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import getpass
import hashlib
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import uuid
import warnings

ROOT = Path(__file__).resolve().parents[1]
REPO = 'seirian/isegye-idol-fansite'
REPORT = 'local-history-report.json'
SCHEMA = 4  # incompatible with the retired reservation-bound schema 3
MAX_REPORT = 100_000
MAX_SOURCE_BLOB = 128_000_000  # Git-verified source files, NOT reports or remote feeds
SOURCE_CHUNK = 1_048_576
MAX_AUDIT_AGE = timedelta(hours=24)
PAUSES = ('PRODUCTION_PAUSED', 'ISEGYE_ALBUMS_PAUSED')
PINNED = {'beautifulsoup4':'4.14.3', 'pillow':'11.3.0', 'paramiko':'5.0.0', 'PyYAML':'6.0.3',
          'bcrypt':'5.1.0', 'cffi':'2.1.1', 'cryptography':'51.0.1', 'invoke':'3.0.3',
          'PyNaCl':'1.6.2', 'pycparser':'3.12', 'soupsieve':'4.1.5', 'typing_extensions':'4.16.0'}
ACTIVE = ('in_progress', 'queued', 'waiting', 'pending', 'requested')
SHA = r'[0-9a-f]{40}'
DIGEST = r'sha256:[0-9a-f]{64}'
KST = timezone(timedelta(hours=9))


class Stop(ValueError):
    """Fixed safe diagnostic code; never include a server response or secret."""


def require(ok, code):
    if not ok:
        raise Stop(code)


def now():
    return datetime.now(timezone.utc)


def clock(value):
    result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    require(result.tzinfo is not None, 'TIMEZONE_REQUIRED')
    return result


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))+'\n').encode('utf-8')


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def backend():
    # Deferred imports let doctor/status and isolated control tests work without
    # opening a connection or importing any SFTP credential source.
    return tuple(importlib.import_module(name) for name in
                 ('album_history_repair', 'album_runtime', 'production_lock'))


def command_bytes(*args):
    result = subprocess.run(args, cwd=ROOT, capture_output=True, timeout=30, check=False)
    require(result.returncode == 0 and len(result.stdout) <= 4_000_000, 'LOCAL_COMMAND_FAILED')
    return result.stdout


def command(*args):
    return command_bytes(*args).decode('utf-8').strip()


def no_links(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        require(not part.is_symlink() and not (hasattr(part, 'is_junction') and part.is_junction()),
                'LOCAL_LINK_REFUSED')
    return path


def read_bytes(path, limit=MAX_REPORT, *, allow_empty=False):
    path = no_links(path)
    minimum = 0 if allow_empty else 1
    require(path.is_file() and minimum <= path.stat().st_size <= limit, 'LOCAL_FILE_INVALID')
    value = path.read_bytes()
    require(minimum <= len(value) <= limit, 'LOCAL_FILE_CHANGED')
    return value


def write_new(path, value):
    no_links(path)
    with Path(path).open('xb') as out:
        out.write(value)
        out.flush()
        os.fsync(out.fileno())


def diagnostic_fields(exc):
    """Expose only known local stop codes, never arbitrary exception messages."""
    safe = {
        'PYTHON_311_OR_LATER_REQUIRED', 'WINDOWS_REQUIRED', 'USE_PYTHON_X_UTF8_B',
        'ACTIONS_IDENTITY_REFUSED', 'EXACT_CHECKOUT_REQUIRED', 'CLEAN_CHECKOUT_REQUIRED',
        'LOCAL_PAUSE_ACTIVE', 'LOCAL_COMMAND_FAILED', 'LOCAL_LINK_REFUSED',
        'LOCAL_FILE_INVALID', 'LOCAL_FILE_CHANGED', 'UNSAFE_GIT_ENTRY',
        'LOCAL_SOURCE_BYTES_DIFFER', 'SOURCE_INVENTORY_INCOMPLETE',
        'SOURCE_METADATA_INVALID', 'SOURCE_SIZE_DIFFERS', 'SOURCE_FILE_CHANGED',
        'WINDOWS_LOCAL_APPDATA_REQUIRED', 'STATE_MUST_BE_OUTSIDE_CHECKOUT',
        'REQUIREMENT_PINS_DIFFER', 'WHEEL_INVENTORY_INVALID', 'OFFLINE_CACHE_DIFFERS',
        'SETUP_COMMAND_FAILED',
    }
    code = exc.args[0] if type(exc) is Stop and len(exc.args) == 1 else None
    return {'errorType': type(exc).__name__,
            'errorCode': code if isinstance(code, str) and code in safe else 'UNEXPECTED_LOCAL_ERROR'}


def verify_source_blob(path, expected_sha, expected_size):
    """Compare exact Git blob size/hash with bounded memory, including large catalogs.

    Reports and remote feed budgets remain unchanged. No checkout file is
    normalized, rewritten or excluded to make verification pass.
    """
    require(isinstance(expected_sha, str) and re.fullmatch(SHA, expected_sha)
            and type(expected_size) is int and 0 <= expected_size <= MAX_SOURCE_BLOB,
            'SOURCE_METADATA_INVALID')
    path = no_links(path)
    before = path.stat()
    require(stat.S_ISREG(before.st_mode) and before.st_size == expected_size,
            'SOURCE_SIZE_DIFFERS')
    identity = lambda value: (value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns)
    hashed = hashlib.sha1(b'blob '+str(expected_size).encode('ascii')+b'\0')
    with path.open('rb') as source:
        require(identity(os.fstat(source.fileno())) == identity(before), 'SOURCE_FILE_CHANGED')
        left = expected_size
        while left:
            chunk = source.read(min(SOURCE_CHUNK, left))
            require(bool(chunk), 'SOURCE_FILE_CHANGED')
            hashed.update(chunk)
            left -= len(chunk)
        require(source.read(1) == b''
                and identity(os.fstat(source.fileno())) == identity(before), 'SOURCE_FILE_CHANGED')
    require(identity(no_links(path).stat()) == identity(before), 'SOURCE_FILE_CHANGED')
    require(hashed.hexdigest() == expected_sha, 'LOCAL_SOURCE_BYTES_DIFFER')


def state_root():
    require(os.name == 'nt' and bool(os.getenv('LOCALAPPDATA')), 'WINDOWS_LOCAL_APPDATA_REQUIRED')
    parent = no_links(Path(os.environ['LOCALAPPDATA'])/'IsegyeHistoryRepairLocal')
    require(not parent.is_relative_to(ROOT), 'STATE_MUST_BE_OUTSIDE_CHECKOUT')
    parent.mkdir(exist_ok=True)
    return parent


def local_identity(commit):
    require(os.name == 'nt', 'WINDOWS_REQUIRED')
    require(sys.flags.utf8_mode == 1, 'USE_PYTHON_X_UTF8_B')
    require(not any(os.getenv(k) for k in
                    ('GITHUB_ACTIONS','GITHUB_RUN_ID','GITHUB_REF','GITHUB_WORKFLOW_REF','GITHUB_REPOSITORY')),
            'ACTIONS_IDENTITY_REFUSED')
    require(re.fullmatch(SHA, commit or '') and command('git','rev-parse','HEAD') == commit,
            'EXACT_CHECKOUT_REQUIRED')
    require(not command('git','status','--porcelain','--untracked-files=all'), 'CLEAN_CHECKOUT_REQUIRED')
    require(all(os.getenv(k, '').lower() != 'true' for k in PAUSES), 'LOCAL_PAUSE_ACTIVE')
    # Raw bytes, not git status alone: also catches CRLF and skip-worktree flags.
    tree = command_bytes('git','ls-tree','-rlz',commit,'--','scripts','catalog','tools/local-history',
                         'tests/test_album_history_local.py','tests/test_album_history_local_fence.py',
                         'tests/test_history_local_setup.py').split(b'\0')
    verified = set()
    for row in filter(None, tree):
        meta, name = row.decode('utf-8').split('\t', 1)
        mode, kind, sha, size = meta.split()
        if not (name.endswith('.py') or name.startswith(('catalog/', 'tools/local-history/'))):
            continue
        require(kind == 'blob' and mode in ('100644','100755'), 'UNSAFE_GIT_ENTRY')
        require(re.fullmatch(r'[0-9]+', size), 'SOURCE_METADATA_INVALID')
        verify_source_blob(ROOT/name, sha, int(size))
        verified.add(name)
    require({'scripts/album_history_local.py', 'scripts/album_history_repair.py',
             'scripts/album_runtime.py', 'scripts/production_lock.py',
             'catalog/album-history-repair-20261214.json'} <= verified, 'SOURCE_INVENTORY_INCOMPLETE')


class Reader:
    """Fixed-repository authenticated GET only. Never dispatch or change policy."""
    def __init__(self, token, *, timeout=120, maximum=100):
        require(bool(token), 'GH_LOGIN_REQUIRED')
        self.token, self.deadline, self.calls, self.maximum = token, time.monotonic()+timeout, 0, maximum

    def __call__(self, path, binary=False):
        permitted = (r'/git/ref/heads/main', r'/branches/main',
            r'/actions/variables\?per_page=100',
            r'/environments/production(?:/variables\?per_page=100|/deployment-branch-policies\?per_page=100)?',
            r'/actions/runs\?status=(?:in_progress|queued|waiting|pending|requested)&per_page=100',
            r'/actions/runs/[1-9][0-9]*/attempts/[1-9][0-9]*',
            r'/actions/runs/[1-9][0-9]*/artifacts\?per_page=100',
            r'/actions/artifacts/[1-9][0-9]*/zip')
        require(self.calls < self.maximum and any(re.fullmatch(p, path) for p in permitted), 'API_SCOPE_OR_BUDGET')
        require(not binary or re.fullmatch(r'/actions/artifacts/[1-9][0-9]*/zip', path), 'BINARY_SCOPE')
        self.calls += 1
        repair, _, _ = backend()
        return repair.request(repair.API+path, self.token, binary=binary, deadline=self.deadline)


def check_controls(reader, commit):
    require(reader('/git/ref/heads/main').get('object', {}).get('sha') == commit, 'MAIN_CHANGED')
    for endpoint in ('/actions/variables?per_page=100', '/environments/production/variables?per_page=100'):
        doc = reader(endpoint)
        rows, count = doc.get('variables'), doc.get('total_count')
        require(isinstance(rows, list) and type(count) is int and count == len(rows) <= 100
                and len({r['name'] for r in rows}) == count, 'PAUSE_LIST_INCOMPLETE')
        require(not any(r['name'] in PAUSES and str(r.get('value','')).lower() == 'true' for r in rows),
                'PRODUCTION_PAUSED')
    # Local use must not silently bypass environment reviewer/wait/custom rules.
    env = reader('/environments/production')
    rules = env.get('protection_rules')
    require(env.get('name') == 'production' and isinstance(rules, list)
            and len(rules) <= 1 and all(isinstance(r, dict) and r.get('type') == 'branch_policy' for r in rules),
            'ENVIRONMENT_APPROVAL_REQUIRES_SEPARATE_DESIGN')
    policy = env.get('deployment_branch_policy')
    require(not rules or policy is not None, 'ENVIRONMENT_BRANCH_POLICY_UNKNOWN')
    if policy is not None:
        require(isinstance(policy, dict), 'ENVIRONMENT_BRANCH_POLICY_UNKNOWN')
        if policy.get('protected_branches') is True and policy.get('custom_branch_policies') is False:
            branch = reader('/branches/main')
            require(branch.get('name') == 'main' and branch.get('protected') is True, 'MAIN_NOT_ENVIRONMENT_ALLOWED')
        elif policy.get('protected_branches') is False and policy.get('custom_branch_policies') is True:
            doc = reader('/environments/production/deployment-branch-policies?per_page=100')
            rows = doc.get('branch_policies')
            require(isinstance(rows, list) and type(doc.get('total_count')) is int
                    and doc['total_count'] == len(rows) <= 100, 'ENVIRONMENT_BRANCH_LIST_INCOMPLETE')
            require(any(r.get('name') == 'main' and r.get('type') == 'branch' for r in rows),
                    'MAIN_NOT_ENVIRONMENT_ALLOWED')
        else:
            raise Stop('ENVIRONMENT_BRANCH_POLICY_UNKNOWN')
    for status in ACTIVE:
        doc = reader(f'/actions/runs?status={status}&per_page=100')
        require(type(doc.get('total_count')) is int and doc['total_count'] == 0
                and doc.get('workflow_runs') == [], 'ACTIVE_OR_QUEUED_WORKFLOW_STOP')
    return {'main':commit, 'pauseChecked':True, 'environmentChecked':True, 'activeAndQueuedRuns':0}


def allowed_time(at):
    return not 1 <= at.astimezone(KST).hour < 7


def remaining(at):
    local = at.astimezone(KST)
    if not allowed_time(at):
        return 0
    end = (local if local.hour == 0 else local+timedelta(days=1)).replace(hour=1, minute=0, second=0, microsecond=0)
    return (end-local).total_seconds()


class Gate:
    """Local bounded session, not a cloud lease. Server locks arbitrate writers."""
    def __init__(self, reader_factory, commit, *, now_fn=now, monotonic=time.monotonic):
        self.factory, self.commit, self.now_fn, self.monotonic = reader_factory, commit, now_fn, monotonic
        self.started, self.start_tick, self.checks = now_fn(), monotonic(), 0
        self.deadline = self.start_tick+900

    def time_ok(self, margin=60):
        at, elapsed = self.now_fn(), self.monotonic()-self.start_tick
        require(allowed_time(at) and remaining(at) > margin and self.deadline-self.monotonic() > margin,
                'LOCAL_TIME_BUDGET_EXHAUSTED')
        require(abs((at-self.started).total_seconds()-elapsed) <= 30, 'SYSTEM_CLOCK_CHANGED')

    def check(self, commit=None, margin=60):
        self.time_ok(margin)
        require(commit is None or commit == self.commit, 'COMMIT_CHANGED')
        require(self.checks < 16, 'CONTROL_CHECK_BUDGET')
        self.checks += 1
        result = check_controls(self.factory(), self.commit)
        self.time_ok(margin)
        return result


class Journal(dict):
    """Durable append-only states. A missing final report is NOT success."""
    def __init__(self, root, mode, commit):
        super().__init__()
        self.folder = no_links(Path(root)/'operations'/uuid.uuid4().hex)
        self.folder.parent.mkdir(exist_ok=True)
        self.folder.mkdir(exist_ok=False)
        self.events = self.folder/'events.jsonl'
        self.update(schemaVersion=SCHEMA, transport='operator_pc_direct', mode=mode, commit=commit,
                    operationId=self.folder.name, status='started', stage='verification', checkedAt=now().isoformat(),
                    remoteWrites=False, accountStoreAccessed=False, actionsRunCreated=False)

    def update(self, *args, **kwargs):
        values = dict(*args, **kwargs)
        if self.get('remoteWrites') is True:
            values['remoteWrites'] = True  # backend cannot downgrade a root-fence write
        super().update(values)
        self.persist()

    def __setitem__(self, key, value):
        if key == 'remoteWrites' and self.get(key) is True:
            value = True
        super().__setitem__(key, value)
        self.persist()

    def persist(self):
        value = encoded({'recordedAt':now().isoformat(), 'state':dict(self)})
        require(len(value) <= MAX_REPORT, 'REPORT_TOO_LARGE')
        with self.events.open('ab') as out:
            out.write(value)
            out.flush()
            os.fsync(out.fileno())

    def finish(self):
        self['finishedAt'] = now().isoformat()
        value = encoded(dict(self))
        write_new(self.folder/REPORT, value)
        write_new(self.folder/(REPORT+'.sha256'), ('sha256:'+digest(value)+'\n').encode('ascii'))
        return self.folder/REPORT, 'sha256:'+digest(value)


class ReadOnlyRemote:
    """Program-level read surface, not a claim that the SFTP account is read-only."""
    def __init__(self, remote, gate):
        self._remote, self._gate = remote, gate

    def info(self, path):
        self._gate.time_ok()
        return self._remote.info(path)

    def directory(self, path):
        self._gate.time_ok()
        return self._remote.directory(path)

    def read(self, path):
        self._gate.time_ok()
        return self._remote.read(path)

    def snapshot(self):
        self._gate.time_ok()
        return self._remote.snapshot()


class TimedClient:
    def __init__(self, client, gate, report):
        self._client, self._gate, self._report = client, gate, report

    def __getattr__(self, name):
        require(name in ('mkdir', 'chmod', 'posix_rename', 'rename', 'rmdir'), 'UNEXPECTED_SFTP_MUTATION')
        def call(*args, **kwargs):
            self._gate.time_ok()
            self._report.update(remoteWrites=True, lastMutation=name, lastMutationReceipt=False)
            value = getattr(self._client, name)(*args, **kwargs)
            self._report['lastMutationReceipt'] = True
            return value
        return call


class TimedRemote(ReadOnlyRemote):
    def __init__(self, remote, gate, report):
        super().__init__(remote, gate)
        self.report = report
        self.s = TimedClient(remote.s, gate, report)

    def parents(self, path):
        self._gate.time_ok()
        return self._remote.parents(path)

    def new(self, path, data):
        self._gate.time_ok()
        self.report.update(remoteWrites=True, lastMutation='new', lastMutationReceipt=False)
        result = self._remote.new(path, data)
        self.report['lastMutationReceipt'] = True
        return result

    def remove_own(self, path, expected):
        self._gate.time_ok()
        self.report.update(remoteWrites=True, lastMutation='remove_own', lastMutationReceipt=False)
        result = self._remote.remove_own(path, expected)
        self.report['lastMutationReceipt'] = True
        return result


def source_bundle(scope, folder, at):
    """Cached original ZIPs only; revalidate every byte and original clock each use."""
    repair, _, _ = backend()
    folder = no_links(folder)
    files = {repair.PROOF:digest(read_bytes(folder/repair.PROOF))}
    for spec in scope['captures']:
        name = f"capture-{spec['runId']}.zip"
        raw = read_bytes(folder/name, repair.MAX_BYTES)
        require(len(raw) == spec['size'] and 'sha256:'+digest(raw) == spec['digest'], 'SOURCE_BYTES_DIFFER')
        files[name] = digest(raw)
    captures = repair.read_sources(scope, folder, at)
    return captures, 'sha256:'+digest(encoded(files))


def review_local_audit(raw, expected, commit, at):
    require(len(raw) <= MAX_REPORT and re.fullmatch(DIGEST, expected or '')
            and 'sha256:'+digest(raw) == expected, 'AUDIT_DIGEST_DIFFERS')
    doc = json.loads(raw)
    require(doc.get('schemaVersion') == SCHEMA and doc.get('transport') == 'operator_pc_direct'
            and doc.get('mode') == 'audit' and doc.get('status') == 'audit_ready'
            and doc.get('commit') == commit and doc.get('remoteWrites') is False
            and doc.get('lockCreated') is False and doc.get('accountStoreAccessed') is False
            and re.fullmatch('[0-9a-f]{32}', doc.get('operationId', ''))
            and re.fullmatch(DIGEST, doc.get('sourceBundleDigest', '')), 'AUDIT_NOT_READY')
    require(clock(doc['checkedAt']) <= clock(doc['finishedAt']) <= at
            and timedelta(0) <= at-clock(doc['checkedAt']) <= MAX_AUDIT_AGE, 'AUDIT_EXPIRED_OR_FUTURE')
    evidence = doc['evidence']
    stats = evidence['stats']
    require(evidence.get('commit') == commit and stats['conflicts'] == 0
            and 0 < stats['addedPoints']+stats['replacedErrorPoints'] <= 288
            and all(re.fullmatch('[0-9a-f]{64}', str(evidence.get(k,''))) for k in
                    ('beforeSha256', 'candidateSha256', 'manifestSha256'))
            and evidence['beforeSha256'] != evidence['candidateSha256'], 'AUDIT_EVIDENCE_INVALID')
    return doc


def claim_audit(root, audit_digest, operation_id):
    require(re.fullmatch(DIGEST, audit_digest or ''), 'AUDIT_DIGEST_INVALID')
    path = no_links(Path(root)/'claims')
    path.mkdir(exist_ok=True)
    # Never remove a claim automatically, even when SSH authentication fails.
    write_new(path/(audit_digest[7:]+'.json'), encoded({'operationId':operation_id, 'auditDigest':audit_digest,
                                                      'claimedAt':now().isoformat()}))


def local_apply(remote, scope, scope_sha, captures, commit, approved, gate, report):
    repair, runtime, locks = backend()
    gate.check(commit, margin=600)
    evidence, before, after = repair.plan(remote, scope, scope_sha, captures, commit)
    require(approved['evidence'] == evidence and before != after and evidence['stats']['conflicts'] == 0,
            'NEW_AUDIT_REQUIRED')
    require(timedelta(0) <= now()-clock(approved['checkedAt']) <= MAX_AUDIT_AGE, 'AUDIT_EXPIRED')
    approval = report['approvedLocalAuditDigest']
    require(re.fullmatch(DIGEST, approval), 'AUDIT_DIGEST_INVALID')
    # Bound to the approved audit, not a new invocation ID: copying the report
    # to another PC cannot consume the same authorization a second time.
    marker = runtime.DIR+'/.history-repair-local-audit-'+approval[7:]+'-consumed.json'
    require(remote.info(marker) is None, 'AUDIT_ALREADY_CONSUMED')
    gate.check(commit)
    report.update(stage='production_fence', remoteWrites=True, productionFenceAttempted=True,
                  productionFenceReleased=False, auditConsumed=False)
    fence = None
    try:
        fence = locks.acquire(remote, purpose='local_album_history_repair', commit=commit, report=report)
        gate.check(commit)
        locked, old, new = repair.plan(remote, scope, scope_sha, captures, commit, production_fence=fence)
        require(locked == evidence and old == before and new == after and remote.info(marker) is None,
                'EVIDENCE_CHANGED_UNDER_FENCE')
        gate.check(commit)
        runtime.active(remote, production_fence=fence)
        marker_bytes = encoded({'schemaVersion':1, 'operationId':report['operationId'],
                                'commit':commit, 'approval':approval})
        remote.new(marker, marker_bytes)
        remote.s.chmod(marker, 0o600)
        repair.private_bytes(remote, marker, marker_bytes)
        report['auditConsumed'] = True
        def activation_check(value):
            gate.check(value)
            require(timedelta(0) <= now()-clock(approved['checkedAt']) <= MAX_AUDIT_AGE, 'AUDIT_EXPIRED')
        repair.apply(remote, scope, scope_sha, captures, commit, approved, report,
                     check_main=activation_check, production_fence=fence)
        require(report['status'] == 'history_published_and_verified', 'ALBUM_TRANSACTION_INCOMPLETE')
        # Do not claim completion until both the album lock and root lock return.
        report.update(status='verifying_root_return', stage='post_album_readback')
        gate.check(commit)
        final, _, protected = repair.observe(remote, production_fence=fence)
        require(digest(final) == evidence['candidateSha256'] and protected == evidence['protected'],
                'FINAL_READBACK_DIFFERS')
        repair.private_bytes(remote, marker, marker_bytes)
        report['stage'] = 'production_fence_return'
        locks.release(remote, fence)
        require(report.get('productionLock', {}).get('state') == 'released'
                and remote.info(locks.LOCK) is None and remote.info(locks.RECOVERY_LOCK) is None
                and remote.info(runtime.path('.lock')) is None, 'ROOT_RETURN_UNVERIFIED')
        report.update(productionFenceReleased=True, status='history_published_and_verified', stage='complete')
    except BaseException:
        report.update(status='failed', productionFenceRetainedOrUnknown=not report.get('productionFenceReleased',False))
        raise
    finally:
        report['remoteWrites'] = True
        if fence is not None:
            fence.restore_handlers()


def inspect_remote(remote, approved):
    """Read-only reconciliation; never unlock, retry or call it a completed apply."""
    _, runtime, locks = backend()
    remote.directory('/web')
    remote.directory(runtime.d.ROOT)
    require(remote.read(runtime.d.ROOT+'/.isegye-owner') == runtime.d.OWNER, 'SITE_OWNER_DIFFERS')
    runtime.owned(remote)
    current_path = runtime.path('current.json')
    current = remote.read(current_path)
    require(isinstance(current, bytes) and 0 < len(current) <= 8_000_000, 'CURRENT_UNREADABLE')
    result = {'status':'read_only_reconciliation', 'remoteWrites':False, 'authorizesRecovery':False,
              'currentSha256':digest(current), 'locks':{}}
    for label, path in (('production',locks.LOCK), ('recovery',locks.RECOVERY_LOCK), ('album',runtime.path('.lock'))):
        info = remote.info(path)
        result['locks'][label] = {'present':info is not None}
        if info is not None:
            require((stat.S_ISREG(info.st_mode) if label == 'album' else stat.S_ISDIR(info.st_mode)),
                    'LOCK_TYPE_UNKNOWN')
            raw = remote.read(path if label == 'album' else path+'/'+locks.OWNER_NAME)
            result['locks'][label]['ownerSha256'] = None if raw is None else digest(raw)
    evidence = approved['evidence']
    result['matchesApprovedBefore'] = result['currentSha256'] == evidence['beforeSha256']
    result['matchesApprovedCandidate'] = result['currentSha256'] == evidence['candidateSha256']
    result['previousSha256'] = None
    previous = remote.read(runtime.path('previous.json'))
    if previous is not None:
        result['previousSha256'] = digest(previous)
    result['previousUnchanged'] = result['previousSha256'] == evidence['protected']['previous']
    require(remote.read(current_path) == current, 'CURRENT_CHANGED_DURING_INSPECTION')
    result['nextAction'] = 'STOP_NO_UNLOCK_OR_RETRY; review hashes, locks and protected state separately'
    return result


def doctor():
    versions = {}
    for name in PINNED:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = None
    result = {'python':sys.version.split()[0], 'utf8Mode':sys.flags.utf8_mode,
              'dependencies':versions, 'dependenciesMatch':versions == PINNED,
              'hostingConnection':False, 'remoteWrites':False, 'actionsRunRequired':False,
              'desktopCommanderRequired':False}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if versions == PINNED and sys.flags.utf8_mode == 1 else 2


def local_status(root):
    rows = []
    folder = Path(root)/'operations'
    paths = [no_links(p) for p in folder.glob('*') if p.is_dir()]
    for path in sorted(paths, key=lambda p:p.stat().st_mtime, reverse=True)[:20]:
        report_path = path/REPORT
        if report_path.is_file():
            raw = read_bytes(report_path)
            doc = json.loads(raw)
            rows.append({'operationId':path.name, 'mode':doc.get('mode'), 'status':doc.get('status'),
                         'stage':doc.get('stage'), 'remoteWrites':doc.get('remoteWrites'),
                         'reportDigest':'sha256:'+digest(raw), 'report':str(report_path)})
        else:
            rows.append({'operationId':path.name, 'status':'INCOMPLETE_UNKNOWN_DO_NOT_RETRY',
                         'events':str(path/'events.jsonl')})
    print(json.dumps({'operations':rows, 'remoteQuery':False, 'autoRetry':False}, ensure_ascii=False, indent=2))
    return 0


def run_local_tests(commit):
    raw = command_bytes(sys.executable, '-X', 'utf8', '-B',
                        str(ROOT/'scripts/test_history_local_offline.py'), '--expected-head', commit)
    result = json.loads(raw)
    require(result.get('status') == 'passed' and result.get('commit') == commit
            and result.get('networkDenied') is True and result.get('sourceIdentityVerified') is True
            and result.get('testsRun',0) >= 48
            and result.get('failures') == result.get('errors') == result.get('skipped') == 0,
            'LOCAL_REGRESSION_FAILED')
    return result


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('doctor','status','prepare','audit','apply','inspect'))
    p.add_argument('--expected-main')
    p.add_argument('--sources', type=Path)
    p.add_argument('--audit-report', type=Path)
    p.add_argument('--audit-digest', default='')
    p.add_argument('--approve-publish', action='store_true')
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    if args.mode == 'doctor':
        return doctor()
    root = state_root()
    if args.mode == 'status':
        return local_status(root)
    local_identity(args.expected_main)
    require(importlib.metadata.version('paramiko') == PINNED['paramiko']
            and all(importlib.metadata.version(k) == v for k,v in PINNED.items()), 'DEPENDENCIES_DIFFER')
    require(args.mode != 'apply' or args.approve_publish, 'SEPARATE_PUBLISH_APPROVAL_REQUIRED')
    require(args.mode == 'apply' or not args.approve_publish, 'APPROVAL_ON_NON_APPLY_REFUSED')
    if args.mode in ('apply','inspect'):
        require(args.audit_report is not None and re.fullmatch(DIGEST, args.audit_digest), 'EXACT_AUDIT_REQUIRED')
    else:
        require(args.audit_report is None and not args.audit_digest, 'UNEXPECTED_AUDIT_ARGUMENT')
    require(args.mode not in ('audit','apply') or args.sources is not None, 'LOCAL_SOURCES_REQUIRED')
    require(args.mode != 'prepare' or args.sources is None, 'PREPARE_USES_NEW_DIRECTORY')
    report = Journal(root, args.mode, args.expected_main)
    password = None
    try:
        repair, runtime, _ = backend()
        report['localValidation'] = run_local_tests(args.expected_main)
        token = command('gh','auth','token','--hostname','github.com')
        factory = lambda: Reader(token, timeout=25, maximum=12)
        if args.mode == 'prepare':
            # One bounded import of the six existing archives. No provider fetch,
            # no SFTP credentials, no new Actions run, no ambient retry loop.
            controls = check_controls(factory(), args.expected_main)
            scope, scope_sha = repair.manifest()
            folder = report.folder/'sources'
            repair.retrieve_sources(scope, Reader(token), now(), folder)
            _, bundle_digest = source_bundle(scope, folder, now())
            report.update(status='sources_prepared', stage='complete', controls=controls,
                          manifestSha256=scope_sha, sourceBundleDigest=bundle_digest, sources=str(folder))
        else:
            require(remaining(now()) >= 1200, 'KST_NIGHT_OR_START_MARGIN')
            gate = Gate(factory, args.expected_main)
            report['controls'] = gate.check(margin=600)
            approved = None
            if args.mode in ('apply','inspect'):
                raw = read_bytes(args.audit_report)
                # Inspection can use an expired audit solely as historical evidence.
                if args.mode == 'inspect':
                    require('sha256:'+digest(raw) == args.audit_digest, 'AUDIT_DIGEST_DIFFERS')
                    approved = json.loads(raw)
                    require(approved.get('schemaVersion') == SCHEMA and approved.get('mode') == 'audit'
                            and approved.get('status') == 'audit_ready' and approved.get('remoteWrites') is False,
                            'AUDIT_NOT_READY')
                else:
                    approved = review_local_audit(raw, args.audit_digest, args.expected_main, now())
                report['approvedLocalAuditDigest'] = args.audit_digest
            if args.mode in ('audit','apply'):
                scope, scope_sha = repair.manifest()
                captures, bundle_digest = source_bundle(scope, args.sources, now())
                report['sourceBundleDigest'] = bundle_digest
                if args.mode == 'apply':
                    require(bundle_digest == approved['sourceBundleDigest'], 'SOURCE_BUNDLE_DIFFERS')
                    require(sys.stdin.isatty(), 'INTERACTIVE_LOCAL_CONSOLE_REQUIRED')
                    expected = 'APPLY '+args.audit_digest
                    require(input('Separate approval required. Type '+expected+': ').strip() == expected,
                            'PUBLISH_NOT_CONFIRMED')
                    claim_audit(root, args.audit_digest, report['operationId'])
                    report['localApprovalClaimed'] = True
            gate.check(margin=600)
            require(sys.stdin.isatty(), 'INTERACTIVE_LOCAL_CONSOLE_REQUIRED')
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                password = getpass.getpass('Inournet SFTP password (local only): ')
            gate.check(margin=600)
            report['stage'] = 'connect'
            with runtime._pinned_connection(password, {}) as raw_remote:
                password = None
                raw_remote.s.get_channel().settimeout(20)
                gate.check(margin=600)
                report['stage'] = args.mode
                if args.mode == 'audit':
                    outcome, _, _ = repair.audit(ReadOnlyRemote(raw_remote,gate), scope, scope_sha, captures, args.expected_main)
                    gate.check()
                    report.update(outcome, stage='complete')
                elif args.mode == 'inspect':
                    report.update(inspect_remote(ReadOnlyRemote(raw_remote,gate), approved), stage='complete')
                else:
                    local_apply(TimedRemote(raw_remote,gate,report), scope, scope_sha, captures,
                                args.expected_main, approved, gate, report)
    except (Exception, KeyboardInterrupt) as exc:
        report.update(status='failed', errorType=type(exc).__name__,
                      errorCode=str(exc) if isinstance(exc, Stop) else 'INSPECT_STAGE_NO_AUTO_RETRY')
    finally:
        password = None
        path, sha = report.finish()
        print(json.dumps({'status':report['status'], 'stage':report['stage'], 'report':str(path),
                          'reportDigest':sha, 'remoteWrites':report['remoteWrites'], 'autoRetry':False},
                         ensure_ascii=False, indent=2))
    return 0 if report['status'] in ('sources_prepared','audit_ready','already_present',
                                     'read_only_reconciliation','history_published_and_verified') else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (Exception, KeyboardInterrupt) as exc:
        print(json.dumps({'status':'stopped', 'errorType':type(exc).__name__,
                          'errorCode':str(exc) if isinstance(exc, Stop) else 'LOCAL_PREREQUISITE_FAILED',
                          'autoRetry':False}, ensure_ascii=False))
        raise SystemExit(2)
