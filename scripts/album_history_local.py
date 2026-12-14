#!/usr/bin/env python3
"""Operator-PC path for the finite R-05 repair. Never dispatch or change GitHub.

The normal history workflow reserves the existing common writer queue. This
entry verifies that live reservation and the reviewed main CI, reads all source
artifacts again, and uses the same #204 transaction. A separate owned remote
production fence survives an interrupted reservation. No environment identity
is fabricated; a local fence is intentionally not reclaimable as an Actions
run. Credentials are prompted locally. Reports contain no feed or secret bytes.
"""
from contextlib import contextmanager
from datetime import timedelta
from io import BytesIO
from pathlib import Path
import argparse
import getpass
import json
import os
import re
import stat
import subprocess
import time
import zipfile

import album_history_repair as repair
import album_runtime as runtime
import production_lock as locks
from album_hourly import allowed, clock, now, remaining
from recover_production_lock import list_active_runs

REPO = repair.REPO
WORKFLOW = repair.WORKFLOW
HOLD_JOB = 'Reserve local history writer queue'
HOLD_STEP = 'Hold local writer reservation'
PERMIT = 'album-history-local-permit.json'
REPORT = 'local-history-report.json'
HOLD_SECONDS = 900
START_MARGIN = 600
STOP_MARGIN = 60
MAX_REPORT = 100_000
PAUSES = ('PRODUCTION_PAUSED','ISEGYE_ALBUMS_PAUSED')


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def command_bytes(*args):
    result = subprocess.run(args, cwd=repair.ROOT, capture_output=True, timeout=20)
    require(result.returncode == 0 and len(result.stdout) <= 1_000_000, 'Local prerequisite unavailable')
    return result.stdout


def command(*args):
    return command_bytes(*args).decode('utf-8').strip()


def local_identity(commit):
    require(os.name == 'nt' and os.getenv('LOCALAPPDATA'), 'Windows operator PC required')
    require(not any(os.getenv(k) for k in ('GITHUB_ACTIONS','GITHUB_RUN_ID','GITHUB_REF',
                                          'GITHUB_WORKFLOW_REF','GITHUB_REPOSITORY')),
            'Local execution cannot impersonate Actions')
    require(re.fullmatch('[0-9a-f]{40}', commit)
            and command('git','rev-parse','HEAD') == commit
            and not command('git','status','--porcelain','--untracked-files=all'),
            'Fresh clean exact approved main checkout required')
    require(all(os.getenv(k) != 'true' for k in PAUSES), 'Local pause active')
    # On Windows a clean status can still hide CRLF conversion. Verify exact
    # raw Git blobs of local execution modules and the fixed manifest.
    import hashlib
    tree = command_bytes('git','ls-tree','-rz',commit,'--','scripts','catalog').split(b'\0')
    verified = set()
    for raw in tree:
        if not raw:
            continue
        meta,name = raw.decode('utf-8').split('\t',1)
        mode,kind,sha = meta.split()
        if not (name.endswith('.py') or name == 'catalog/album-history-repair-20261214.json'):
            continue
        path = repair.ROOT/name
        require(kind == 'blob' and mode in ('100644','100755') and path.is_file()
                and not path.is_symlink() and path.stat().st_size <= 2_000_000,
                'Unsafe local execution source')
        content = path.read_bytes()
        blob = hashlib.sha1(b'blob '+str(len(content)).encode()+b'\0'+content).hexdigest()
        require(blob == sha, 'Local execution bytes differ from the reviewed Git blob')
        verified.add(name)
    require({'scripts/album_history_local.py','scripts/album_history_repair.py',
             'scripts/album_runtime.py','scripts/production_lock.py',
             'catalog/album-history-repair-20261214.json'} <= verified,
            'Incomplete local execution source inventory')


class Reader:
    """Bounded authenticated GETs only; token is never passed to SFTP or printed."""
    def __init__(self, token, timeout=120):
        require(bool(token), 'Missing local gh authentication')
        self.token = token
        self.deadline = time.monotonic()+timeout
        self.calls = 0

    def __call__(self, path, binary=False):
        require(self.calls < 80 and path.startswith(('/actions/','/git/ref/heads/main',
                   '/environments/production/variables','/contents/.github/workflows/')),
                'Unexpected local verification endpoint or budget')
        self.calls += 1
        return repair.request(repair.API+path, self.token, binary=binary, deadline=self.deadline)

    def get(self, path):
        return self('/'+path)


def check_main(reader, commit):
    require(reader('/git/ref/heads/main').get('object',{}).get('sha') == commit, 'Main changed')


def check_ci(reader, run_id, commit):
    run = reader(f'/actions/runs/{run_id}')
    require(run.get('run_attempt') == 1, 'Main CI attempt differs')
    repair.exact_run(run, run_id, 1, commit, '.github/workflows/ci.yml', 'push')


def check_pauses(reader):
    for endpoint in ('/actions/variables?per_page=100','/environments/production/variables?per_page=100'):
        page = reader(endpoint)
        rows, count = page.get('variables'), page.get('total_count')
        require(isinstance(rows,list) and type(count) is int and count == len(rows) <= 100
                and len({x['name'] for x in rows}) == count, 'Incomplete pause variable inventory')
        require(not any(x['name'] in PAUSES and str(x.get('value','')).lower() == 'true' for x in rows),
                'Production or album pause active')


def reservation_run(reader, run_id, commit, completed=False):
    run = reader(f'/actions/runs/{run_id}')
    require(run.get('id') == run_id and run.get('run_attempt') == 1
            and run.get('head_sha') == commit and run.get('head_branch') == 'main'
            and run.get('path') == WORKFLOW and run.get('event') == 'workflow_dispatch'
            and run.get('repository',{}).get('full_name') == REPO
            and run.get('head_repository',{}).get('full_name') == REPO
            and run.get('status') == ('completed' if completed else 'in_progress')
            and (run.get('conclusion') == 'success' if completed else run.get('conclusion') is None),
            'Reservation run not exact or not active')
    rows = reader(f'/actions/runs/{run_id}/attempts/1/jobs?per_page=100')
    jobs = rows.get('jobs')
    require(isinstance(jobs,list) and rows.get('total_count') == len(jobs) <= 100,
            'Incomplete reservation job listing')
    matches = [j for j in jobs if j.get('name') == HOLD_JOB]
    require(len(matches) == 1, 'Unique reservation job required')
    job = matches[0]
    require(job.get('run_id') == run_id and job.get('status') == ('completed' if completed else 'in_progress')
            and (job.get('conclusion') == 'success' if completed else job.get('conclusion') is None),
            'Reservation does not hold the shared queue')
    others = [j for j in jobs if j is not job]
    require(all(j.get('status') == 'completed' and j.get('conclusion') == 'skipped' for j in others),
            'Unexpected job in reservation run')
    steps = job.get('steps',[])
    holds = [s for s in steps if s.get('name') == HOLD_STEP]
    require(len(holds) == 1, 'Missing reservation hold step')
    hold = holds[0]
    require(hold.get('status') == ('completed' if completed else 'in_progress')
            and (hold.get('conclusion') == 'success' if completed else hold.get('conclusion') is None),
            'Queue hold is not active or completed successfully')
    for name in ('Validate explicit local reservation without hosting credentials','Publish reservation evidence only'):
        matches = [s for s in steps if s.get('name') == name]
        require(len(matches) == 1 and matches[0].get('conclusion') == 'success', 'Reservation preparation failed')
    start = clock(hold['started_at'])
    end = start+timedelta(seconds=HOLD_SECONDS)
    if completed:
        require(clock(hold['completed_at']) >= end-timedelta(seconds=5), 'Reservation ended prematurely')
    else:
        require(start <= now() < end, 'Reservation is outside its hold window')
    return run,start,end


def read_permit(reader, run_id, commit, mode, approval, completed=False):
    run,start,end = reservation_run(reader,run_id,commit,completed)
    listing = reader(f'/actions/runs/{run_id}/artifacts?per_page=100')
    items = listing.get('artifacts')
    require(isinstance(items,list) and listing.get('total_count') == len(items) == 1,
            'Unique reservation artifact required')
    item = items[0]
    digest = item.get('digest','')
    require(re.fullmatch('sha256:[0-9a-f]{64}',digest) and type(item.get('id')) is int,
            'Invalid reservation artifact identity')
    raw = repair.exact_artifact(reader,run_id,f'album-history-local-permit-{run_id}-1',
                                item['id'],commit,digest)
    with zipfile.ZipFile(BytesIO(raw)) as z:
        entries = z.infolist()
        require(len(entries) == 1 and entries[0].filename == PERMIT
                and 0 < entries[0].file_size <= MAX_REPORT and not entries[0].is_dir()
                and not stat.S_ISLNK(entries[0].external_attr >> 16),'Unsafe reservation ZIP')
        doc = json.loads(z.read(PERMIT))
    require(doc.get('schemaVersion') == 1 and doc.get('kind') == 'local_history_reservation'
            and doc.get('mode') == mode and doc.get('runId') == run_id
            and doc.get('runAttempt') == 1 and doc.get('commit') == commit
            and doc.get('remoteWrites') is False and doc.get('holdSeconds') == HOLD_SECONDS
            and doc.get('approvedLocalAuditDigest') == approval
            and clock(run['run_started_at']) <= clock(doc['issuedAt']) <= start,
            'Reservation approval or identity differs')
    return {'runId':run_id,'artifactId':item['id'],'digest':digest,
            'startedAt':start.isoformat(),'expiresAt':end.isoformat()}


class Gate:
    def __init__(self, reader_factory, commit, permit, *, now_fn=now):
        self.reader_factory, self.commit, self.permit = reader_factory,commit,permit
        self.now_fn = now_fn
        self.end = clock(permit['expiresAt'])
        self.monotonic_end = time.monotonic()+max(0,(self.end-now_fn()).total_seconds())

    def time_ok(self, margin=STOP_MARGIN):
        require(allowed(self.now_fn()) and remaining(self.now_fn()) > margin
                and (self.end-self.now_fn()).total_seconds() > margin
                and self.monotonic_end-time.monotonic() > margin,
                'Reservation or allowed time exhausted')

    def check(self, commit=None, margin=STOP_MARGIN):
        self.time_ok(margin)
        require(commit is None or commit == self.commit,'Unexpected commit')
        reader = self.reader_factory()
        check_main(reader,self.commit)
        check_pauses(reader)
        _,start,end = reservation_run(reader,self.permit['runId'],self.commit)
        require(start == clock(self.permit['startedAt']) and end == self.end,
                'Reservation window changed')
        active = list_active_runs(reader)
        # Deliberately conservative: even a nonwriter or a queued job means
        # stop, not an assumption that its workflow is harmless.
        require(set(active) == {self.permit['runId']}
                and active[self.permit['runId']]['status'] == 'in_progress',
                'Another workflow exists or reservation listing incomplete')
        self.time_ok(margin)


class ReadOnlyRemote:
    """An audit gets only the read surface; it cannot reach the SFTP writer."""
    def __init__(self, remote, gate):
        self._remote,self._gate = remote,gate

    def info(self,path):
        self._gate.time_ok()
        return self._remote.info(path)

    def directory(self,path):
        self._gate.time_ok()
        return self._remote.directory(path)

    def read(self,path):
        self._gate.time_ok()
        return self._remote.read(path)

    def snapshot(self):
        self._gate.time_ok()
        return self._remote.snapshot()


class TimedClient:
    """Expose only the low-level operations used by the existing transaction."""
    def __init__(self, client, gate):
        self._client,self._gate = client,gate

    def __getattr__(self,name):
        require(name in ('mkdir','chmod','posix_rename','rename','rmdir'),
                'Unexpected local SFTP mutation')
        def call(*args,**kwargs):
            self._gate.time_ok()
            return getattr(self._client,name)(*args,**kwargs)
        return call


class TimedRemote(ReadOnlyRemote):
    def __init__(self,remote,gate):
        super().__init__(remote,gate)
        self.s = TimedClient(remote.s,gate)

    def parents(self,path):
        self._gate.time_ok()
        return self._remote.parents(path)

    def new(self,path,data):
        self._gate.time_ok()
        return self._remote.new(path,data)

    def remove_own(self,path,expected):
        self._gate.time_ok()
        return self._remote.remove_own(path,expected)


def review_local_audit(raw, expected, commit, reader, at):
    require(len(raw) <= MAX_REPORT and 'sha256:'+repair.digest(raw) == expected,
            'Local audit report digest differs')
    doc = json.loads(raw)
    require(doc.get('schemaVersion') == 3 and doc.get('transport') == 'operator_pc'
            and doc.get('mode') == 'audit' and doc.get('status') == 'audit_ready'
            and doc.get('commit') == commit and doc.get('remoteWrites') is False
            and doc.get('lockCreated') is False and doc.get('accountStoreAccessed') is False,
            'Not a successful local read-only audit')
    prior = doc['reservation']
    permit = read_permit(reader,prior['runId'],commit,'local-audit','',completed=True)
    require(prior == permit and clock(permit['startedAt']) <= clock(doc['checkedAt'])
            <= clock(doc['finishedAt']) <= clock(permit['expiresAt'])
            and timedelta(0) <= at-clock(doc['checkedAt']) <= repair.MAX_AUDIT_AGE,
            'Local audit outside approved window')
    ev = doc['evidence']
    require(ev.get('commit') == commit and ev['stats']['conflicts'] == 0
            and 0 < ev['stats']['addedPoints']+ev['stats']['replacedErrorPoints'] <= 288
            and all(re.fullmatch('[0-9a-f]{64}',str(ev.get(k,''))) for k in
                    ('beforeSha256','candidateSha256','manifestSha256'))
            and ev['beforeSha256'] != ev['candidateSha256'],'Invalid local candidate evidence')
    return doc


def local_apply(remote,scope,scope_sha,captures,commit,approved,gate,report):
    """Use #204's exact candidate and per-feed lock under a durable root fence."""
    gate.check(commit,margin=START_MARGIN)
    evidence,before,after = repair.plan(remote,scope,scope_sha,captures,commit)
    require(approved['evidence'] == evidence and before != after and evidence['stats']['conflicts'] == 0,
            'Live base or candidate differs; new audit required')
    require(timedelta(0) <= now()-clock(approved['checkedAt']) <= repair.MAX_AUDIT_AGE,
            'Local audit expired')
    permit_id = gate.permit['runId']
    marker = runtime.DIR+f'/.history-repair-local-{permit_id}-consumed.json'
    require(remote.info(marker) is None, 'Reservation already consumed')
    gate.check(commit)
    report.update(stage='production_fence',remoteWrites=True,productionFenceAttempted=True,
                  productionFenceReleased=False, reservationConsumed=False)
    fence = None
    # In any failure after acquire, retain the attributable fence for manual
    # review. This includes lost API/lease, interruption or unknown mutation.
    try:
        fence = locks.acquire(remote,purpose='local_album_history_repair',commit=commit,report=report)
        gate.check(commit)
        locked,old,new = repair.plan(remote,scope,scope_sha,captures,commit,production_fence=fence)
        require(locked == evidence and old == before and new == after and remote.info(marker) is None,
                'Evidence or reservation changed under fence')
        gate.check(commit)
        runtime.active(remote,production_fence=fence)
        marker_bytes = repair.encoded({'schemaVersion':1,'reservationRunId':permit_id,
                     'commit':commit,'approval':report['approvedLocalAuditDigest']})
        remote.new(marker,marker_bytes)
        remote.s.chmod(marker,0o600)
        repair.private_bytes(remote,marker,marker_bytes)
        report['reservationConsumed'] = True
        def activation_check(value):
            gate.check(value)
            require(timedelta(0) <= now()-clock(approved['checkedAt']) <= repair.MAX_AUDIT_AGE,
                    'Local audit expired before activation')
        repair.apply(remote,scope,scope_sha,captures,commit,approved,report,
                     check_main=activation_check,production_fence=fence)
        require(report['status'] == 'history_published_and_verified','Album transaction incomplete')
        # Verify after the album lock was returned, while still holding root fence.
        gate.check(commit)
        final,_,protected = repair.observe(remote,production_fence=fence)
        require(repair.digest(final) == evidence['candidateSha256'] and protected == evidence['protected'],
                'Post-album-lock readback differs')
        repair.private_bytes(remote,marker,marker_bytes)
        report['stage'] = 'production_fence_return'
        locks.release(remote,fence)
        require(report.get('productionLock',{}).get('state') == 'released'
                and remote.info(locks.LOCK) is None and remote.info(locks.RECOVERY_LOCK) is None
                and remote.info(runtime.path('.lock')) is None,'Production fence return unverified')
        report.update(productionFenceReleased=True,status='history_published_and_verified',stage='complete')
    except BaseException:
        report.update(status='failed',productionFenceRetainedOrUnknown=not report.get('productionFenceReleased',False))
        raise
    finally:
        # The reused album transaction has its own write flag; the root fence
        # and consumed marker are additional remote writes even if it stops.
        report['remoteWrites'] = True
        if fence is not None:
            fence.restore_handlers()


def journal_dir(reservation):
    parent = Path(os.environ['LOCALAPPDATA'])/'IsegyeHistoryRepair'
    parent.mkdir(exist_ok=True)
    require(not parent.is_symlink() and parent.is_dir(),'Unsafe journal directory')
    folder = parent/str(reservation)
    folder.mkdir(exist_ok=False)
    return folder


def main():
    p = argparse.ArgumentParser()
    p.add_argument('mode',choices=('audit','apply'))
    p.add_argument('--expected-main',required=True)
    p.add_argument('--ci-run',type=int,required=True)
    p.add_argument('--reservation',type=int,required=True)
    p.add_argument('--audit-report',type=Path)
    p.add_argument('--audit-digest',default='')
    args = p.parse_args()
    commit = args.expected_main
    local_identity(commit)
    require(args.reservation > 0 and args.ci_run > 0,'Invalid run identity')
    require((args.mode == 'audit' and args.audit_report is None and not args.audit_digest)
            or (args.mode == 'apply' and args.audit_report is not None
                and re.fullmatch('sha256:[0-9a-f]{64}',args.audit_digest)),
            'Apply requires separately approved local audit report and digest')
    require(remaining() >= 1200,'Not enough permitted time to begin local operation')
    folder = journal_dir(args.reservation)
    report = {'schemaVersion':3,'transport':'operator_pc','mode':args.mode,'status':'failed',
              'commit':commit,'checkedAt':now().isoformat(),'remoteWrites':False,
              'accountStoreAccessed':False,'stage':'verification'}
    try:
        # gh returns the existing local credential into process memory, not stdout
        # of this tool. Only the fixed GitHub API receives it; no auth forwarding.
        token = command('gh','auth','token','--hostname','github.com')
        factory = lambda: Reader(token)
        reader = factory()
        check_main(reader,commit)
        check_ci(reader,args.ci_run,commit)
        permit = read_permit(reader,args.reservation,commit,'local-'+args.mode,args.audit_digest)
        report['reservation'] = permit
        gate = Gate(factory,commit,permit)
        gate.check(commit,margin=START_MARGIN)
        approved = None
        if args.mode == 'apply':
            require(args.audit_report.is_file() and not args.audit_report.is_symlink()
                    and 0 < args.audit_report.stat().st_size <= MAX_REPORT,'Unsafe local audit report')
            raw = args.audit_report.read_bytes()
            approved = review_local_audit(raw,args.audit_digest,commit,factory(),now())
            require(approved['reservation']['runId'] != args.reservation,'Distinct apply reservation required')
            report['approvedLocalAuditDigest'] = args.audit_digest
        scope,scope_sha = repair.manifest()
        repair.retrieve_sources(scope,factory(),now(),folder/'sources')
        captures = repair.read_sources(scope,folder/'sources',now())
        gate.check(commit,margin=START_MARGIN)
        # No password in argv, environment, file, GitHub API or output.
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter('error',getpass.GetPassWarning)
            password = getpass.getpass('Inournet SFTP password (local only): ')
        gate.check(commit,margin=START_MARGIN)
        report['stage'] = 'connect'
        progress = {}
        try:
            with runtime._pinned_connection(password,progress) as raw_remote:
                password = None
                raw_remote.s.get_channel().settimeout(20)
                gate.check(commit,margin=START_MARGIN)
                report['stage'] = 'read_only_audit' if args.mode == 'audit' else 'local_apply'
                if args.mode == 'audit':
                    outcome,_,_ = repair.audit(ReadOnlyRemote(raw_remote,gate),
                                               scope,scope_sha,captures,commit)
                    gate.check(commit)
                    report.update(outcome,stage='complete')
                else:
                    local_apply(TimedRemote(raw_remote,gate),scope,scope_sha,captures,
                                commit,approved,gate,report)
        finally:
            password = None
            if report['stage'] == 'connect':
                report['connectionStage'] = progress.get('stage','connect')
    except (Exception,KeyboardInterrupt) as exc:
        report.update(status='failed',errorType=type(exc).__name__)
    finally:
        report['finishedAt'] = now().isoformat()
        path = folder/REPORT
        raw = repair.encoded(report)
        with path.open('xb') as out:
            out.write(raw)
            out.flush()
            os.fsync(out.fileno())
        print(json.dumps(report,ensure_ascii=False))
        print('Report SHA-256: sha256:'+repair.digest(raw))
        print('Report: '+str(path))
    return int(report['status'] not in ('audit_ready','already_present','history_published_and_verified'))


if __name__ == '__main__':
    raise SystemExit(main())
