"""One protected production web capability probe. No credential for the DB or chart requests."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import stat
import time
from datetime import datetime, timezone
import inour_sftp as d
import auth_routing as routing
import production_lock as locks
from recover_production_lock import connection

ROUTE = '/ops/melon-trial/runtime_check.php'
GRANT = d.ROOT + '/.melon-preflight-grant'
KEYS = {'curl','dom','pdo_mysql'}

def post(token=None):
    headers={'Content-Length':'0','Cache-Control':'no-store','User-Agent':'Isegye-Hosted-Preflight/1'}
    if token: headers['Authorization']='Bearer '+token
    c=http.client.HTTPSConnection('isegye-idol.kr',443,timeout=10)
    try:
        c.request('POST',ROUTE,body=b'',headers=headers)
        response=c.getresponse(); data=response.read(513)
        d.require(len(data)<=512,'Unexpected origin body size')
        return response.status,response.getheader('Content-Type','').split(';')[0],data
    finally: c.close()

def denied(answer):
    return answer[0]==404 and answer[2]==b''

def measure(r,report,send=post):
    d.require(r.info(GRANT) is None,'Existing grant preserved')
    d.require(denied(send()),'Unexpected unarmed origin route')
    key=secrets.token_hex(32)
    raw=f'{int(time.time())+300} {hashlib.sha256(key.encode()).hexdigest()}\n'.encode()
    created=False
    try:
        # The exclusive file contains only a verifier, never the request key. Modes other than 0600 are inert.
        r.new(GRANT,raw); created=True; r.s.chmod(GRANT,0o600)
        d.require(stat.S_IMODE(r.info(GRANT).st_mode)==0o600 and r.read(GRANT)==raw,'Grant readback failed')
        d.require(denied(send(secrets.token_hex(32))),'Invalid key not denied')
        code,typ,body=send(key);report['originStatus']=code
        d.require(code in (200,503) and typ=='application/json','Origin did not return authenticated module result')
        result=json.loads(body)
        d.require(isinstance(result,dict) and set(result)==KEYS and all(type(x) is bool for x in result.values()) and (code==200)==all(result.values()),'Origin result inconsistent')
        report['modules']=result
    finally:
        # Includes lost upload acknowledgement. Never unlink unknown or pre-existing bytes.
        state=r.read(GRANT)
        if state==raw: r.remove_own(GRANT,raw)
        else: d.require(not created and state is None,'Grant changed; manual review required')
        report['grantAbsent']=r.info(GRANT) is None
        report['revokedKeyDenied']=denied(send(key)) if report['grantAbsent'] else False
        d.require(report['grantAbsent'] and report['revokedKeyDenied'],'Revocation unverified')
    d.require(all(report['modules'].values()),'Missing web module')

def run(report):
    env=os.environ; sha=env['GITHUB_SHA']; target=env['PUBLISHED_SHA']
    d.require(env.get('GITHUB_ACTIONS')=='true' and env.get('GITHUB_REPOSITORY')==locks.REPO and env.get('GITHUB_REF')=='refs/heads/main' and env.get('GITHUB_JOB')=='probe' and sha==target and re.fullmatch('[0-9a-f]{40}',sha),'Wrong probe identity')
    d.require(env.get('PRODUCTION_PAUSED')!='true' and env.get('ISEGYE_ALBUMS_PAUSED')!='true','Paused')
    password=env.pop('ISEGYE_SFTP_PASSWORD',''); d.require(bool(password),'SFTP secret unavailable')
    with connection(password) as r:
        password=None
        r.directory('/web');r.directory(d.ROOT)
        d.require(r.read(d.ROOT+'/.isegye-owner')==d.OWNER and r.info('/web/.yeop-migration-lock') is None and r.info(d.ROOT+'/.auth-stage-lock') is None,'Wrong owner or maintenance')
        lock=locks.acquire(r,purpose='melon_web_preflight',report=report,commit=sha)
        try:
            router=r.read(d.ROOT+'/.htaccess'); rid,gated=routing.release_of(router); d.require(gated,'Protected routing required')
            build=d.ROOT+'/_isegye_releases/'+rid+'/build-info.json';r.parents(build)
            meta=json.loads(r.read(build));d.require(meta.get('commit')==sha and meta.get('mode')=='production','Current published release differs')
            ep=d.ROOT+'/access.php'; entry=r.read(ep); m=re.search(rb"/\.auth-runtime/(g[0-9a-f]{12})'",entry or b'');d.require(m is not None,'Unrecognized runtime')
            runtime=m[1].decode(); base=d.ROOT+'/.auth-runtime/'+runtime+'/';r.parents(base+'Gateway.php')
            d.require(entry==routing.entry(r.read(base+'access.php.template'),runtime),'Unexpected entry')
            gw=r.read(base+'Gateway.php');manifest=json.loads(r.read(base+'manifest.json'));hook=(Path(__file__).resolve().parents[1]/'monitoring/melon_preflight_hook.php.inc').read_bytes()
            d.require(gw is not None and gw.count(hook)==1 and manifest['files']['Gateway.php']==d.digest(gw),'Reviewed handler not installed in active runtime')
            report.update(release=rid,runtime=runtime,publishedCommit=sha)
            protected=r.snapshot(); measure(r,report)
            d.require(r.read(ep)==entry and r.read(d.ROOT+'/.htaccess')==router and r.snapshot()==protected,'Protected state changed')
            report['protectedUnchanged']=True
        finally:
            locks.release(r,lock);report['lockReleased']=lock.released

if __name__=='__main__':
    out={'status':'failed','run':os.getenv('GITHUB_RUN_ID'),'attempt':os.getenv('GITHUB_RUN_ATTEMPT'),'dbAccessed':False,'chartsRequested':False}
    try: run(out);out['status']='verified'
    except Exception as exc:
        out['errorType']=type(exc).__name__
        if isinstance(exc,d.Stop):out['reason']=str(exc)
    finally:
        out['checkedAt']=datetime.now(timezone.utc).isoformat();Path('melon-web-origin.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out))
    raise SystemExit(out['status']!='verified')
