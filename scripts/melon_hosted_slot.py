"""Single release-bound trial. No database, chart publication, or automatic retries."""
import hashlib, http.client, json, os, re, secrets, stat, subprocess, time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from bs4 import BeautifulSoup
import inour_sftp as d
import production_lock as locks
from recover_production_lock import connection
from build_batch_monitor_host import patched
import auth_routing as routing

ROOT=Path(__file__).resolve().parents[1]; ROUTE='/ops/melon-trial/one-slot'; FOLDER='/.melon-capture-dec08-v1'; DIR=d.ROOT+FOLDER
KST=timezone(timedelta(hours=9)); OUT=Path('melon-slot-result.json'); CHARTS=('top','hot'); SHA=lambda b:hashlib.sha256(b).hexdigest()
def require(ok,why):
    if not ok:raise ValueError(why)
def stamp(t):return datetime.fromtimestamp(t,KST).isoformat()
def persist(report):OUT.write_text(json.dumps(report,indent=2)+'\n')
def request(method,path,key=None,act='capture',host='isegye-idol.kr'):
    c=http.client.HTTPSConnection(host,timeout=35);headers={'Cache-Control':'no-store','User-Agent':'Isegye-Hosted-Slot/1'}
    if method=='POST':headers.update({'Content-Length':'0','X-Melon-Action':act})
    if key:headers['Authorization']='Bearer '+key
    try:
        c.request(method,path,body=b'' if method=='POST' else None,headers=headers);rs=c.getresponse();return rs.status,rs.read(2049),rs.getheader('Content-Type','').split(';')[0]
    finally:c.close()
def denial(key=None):
    code,body,_=request('POST',ROUTE,key);require(code==404 and body==b'','unexpected_inactive_route')
def call(key,act):
    code,b,typ=request('POST',ROUTE,key,act);require(typ=='application/json' and len(b)<=2048,'unexpected_authenticated_reply');return code,json.loads(b)
def read_private(r,n):
    f=DIR+'/'+n;q=r.info(f);require(q is not None and stat.S_ISREG(q.st_mode) and stat.S_IMODE(q.st_mode)==0o600,'private_file_mode');return r.read(f),q.st_mtime

def verify(r,slot,reply,expect):
    require(set(reply)=={'slot','top','hot'} and reply['slot']==slot,'response_scope');fingerprint={}
    for chart in CHARTS:
        data={}
        for ext in ('attempt','raw','ranks','receipt'):
            b,t=read_private(r,chart+'.'+ext);data[ext]=b;fingerprint[chart+'.'+ext]=[SHA(b),len(b),t]
        raw,rb=data['raw'],data['ranks'];rs=json.loads(rb);soup=BeautifulSoup(raw,'html.parser');year=soup.select('.calendar_prid .year');hour=soup.select('.calendar_prid .hour');require(len(year)==len(hour)==1 and year[0].get_text(strip=True)+' '+hour[0].get_text(strip=True)==datetime.fromtimestamp(slot,KST).strftime('%Y.%m.%d %H:%M'),'source_clock')
        observed=[]
        for row in soup.select('tr[data-song-no]'):
            rank=row.select('span.rank');sid=row['data-song-no'];require(len(rank)==1 and re.fullmatch('[1-9][0-9]{0,15}',sid),'source_shape');observed.append([sid,int(rank[0].get_text(strip=True))])
        observed.sort(key=lambda v:v[1]);require(observed==rs and len(set(v[0] for v in rs))==100 and [v[1] for v in rs]==list(range(1,101)),'independent_rank_mismatch'); a,b=SHA(raw),SHA(rb)
        require(data['attempt']==f'{slot} {chart}\n'.encode() and data['receipt']==f'{a} {b}\n'.encode() and reply[chart]=={'state':expect,'rows':100,'sourceSha256':a,'ranksSha256':b},'receipt_mismatch')
    return fingerprint

def exercise(r,slot,report):
    require(r.info(DIR) is None,'prior_trial_preserved');denial();r.mkdir(DIR);r.s.chmod(DIR,0o700);require(stat.S_IMODE(r.info(DIR).st_mode)==0o700,'private_dir_mode');r.new(DIR+'/.htaccess',b'Require all denied\n');marker=secrets.token_hex(24).encode();r.new(DIR+'/canary',marker);r.s.chmod(DIR+'/canary',0o600)
    for host,path in [('isegye-idol.kr',FOLDER+'/canary')]+[(h,p+FOLDER+'/canary') for h in ('mir.yeop.net','yeop.net') for p in ('','/_isegye_idol')]:
        code,body,_=request('GET',path,host=host);require(marker not in body and (host!='isegye-idol.kr' or code in (403,404)),'directory_exposure');require(code<500,'privacy_probe_unavailable')
    report['webPrivacyVerified']=True;key=secrets.token_hex(32);now=int(time.time()); require(slot<=now<slot+3240,'missed_slot');grant=f'{slot} {min(slot+3540,now+300)} {SHA(key.encode())}\n'.encode();gp=DIR+'/grant'
    try:
        r.new(gp,grant);r.s.chmod(gp,0o600);require(read_private(r,'grant')[0]==grant,'grant_readback');denial(secrets.token_hex(32));code,obj=call(key,'writable');require(code==200 and obj=={'slot':slot,'writable':True} and read_private(r,'php-proof')[0]==(SHA(('write-proof:'+key).encode())+'\n').encode(),'web_write_denied');report['phpWriteVerified']=True
        for i,expected in enumerate(('saved','already_saved')):
            report['delivery']=i+1;report['sentKst']=stamp(time.time());persist(report);code,obj=call(key,'capture');report['http'+str(i+1)]=code
            if code!=200:
                report['chartErrors']={c:(obj.get(c,{}) or {}).get('error','not_reported') for c in CHARTS};raise ValueError('capture_not_verified')
            fp=verify(r,slot,obj,expected);report['charts'+str(i+1)]={c:obj[c] for c in CHARTS}
            if i==0:before=fp
            else:require(before==fp,'replay_changed_disk');report['ranksIndependentlyMatched']=200;report['filesAndTimesUnchanged']=True
    finally:
        current=r.read(gp)
        if current==grant:r.remove_own(gp,grant)
        else:require(current is None,'changed_grant_preserved')
        require(r.info(gp) is None,'grant_not_removed');denial(key);report['revoked']=True

def main(report):
    env=os.environ;sha=env['GITHUB_SHA'];slot=int(env['TARGET_SLOT']);require(env.get('GITHUB_ACTIONS')=='true' and env.get('GITHUB_REPOSITORY')==locks.REPO and env.get('GITHUB_REF')=='refs/heads/main' and env.get('GITHUB_JOB')=='capture' and env.get('GITHUB_RUN_ATTEMPT')=='1' and env.get('GITHUB_EVENT_NAME')=='workflow_run' and sha==env.get('RELEASE_SHA') and re.fullmatch('[a-f0-9]{40}',sha),'wrong_identity');require(all(env.get(k)!='true' for k in ('PRODUCTION_PAUSED','ISEGYE_ALBUMS_PAUSED')),'paused');require(slot%3600==0 and slot<=time.time()<slot+3240 and datetime.fromtimestamp(slot,KST).hour not in range(1,7),'outside_planned_window');report.update(slotKst=stamp(slot),commit=sha);persist(report)
    require(subprocess.check_output(['gh','api','repos/'+locks.REPO+'/git/ref/heads/main','--jq','.object.sha'],text=True).strip()==sha,'main_moved');pw=env.pop('ISEGYE_SFTP_PASSWORD');require(pw,'no_transport')
    with connection(pw) as r:
        r.directory('/web');r.directory(d.ROOT);require(r.read(d.ROOT+'/.isegye-owner')==d.OWNER and all(r.info(p) is None for p in ('/web/.yeop-migration-lock',d.ROOT+'/.auth-stage-lock')),'maintenance_or_owner');lock=locks.acquire(r,purpose='melon_private_single_slot',report=report,commit=sha)
        try:
            router=r.read(d.ROOT+'/.htaccess');rid,gated=routing.release_of(router);require(gated,'unprotected');meta=json.loads(r.read(d.ROOT+'/_isegye_releases/'+rid+'/build-info.json'));require(meta.get('mode')=='production' and meta.get('commit')==sha,'release_changed');ep=d.ROOT+'/access.php';ent=r.read(ep);m=re.search(rb"/\.auth-runtime/(g[0-9a-f]{12})'",ent);require(m,'unexpected_entry');rt=m[1].decode();dr=d.ROOT+'/.auth-runtime/'+rt+'/';r.parents(dr+'Gateway.php');require(ent==routing.entry(r.read(dr+'access.php.template'),rt) and r.read(dr+'Gateway.php')==patched((ROOT/'auth/Gateway.php').read_text()).encode() and r.read(dr+'MelonOneSlot.php')==(ROOT/'monitoring/MelonOneSlot.php').read_bytes(),'runtime_mismatch');before=r.snapshot()
            try:exercise(r,slot,report)
            finally:report['protectedUnchanged']=(before==r.snapshot() and r.read(ep)==ent and r.read(d.ROOT+'/.htaccess')==router);require(report['protectedUnchanged'],'protected_state_changed')
        finally:locks.release(r,lock);report['lockReleased']=lock.released

if __name__=='__main__':
    report={'status':'failed','run':os.getenv('GITHUB_RUN_ID'),'dbAccessed':False,'published':False,'recurring':False}
    try:main(report);report['status']='verified'
    except Exception as err:
        report['errorType']=type(err).__name__;report['reason']=str(err) if type(err) is ValueError and re.fullmatch('[a-z_]{1,64}',str(err)) else 'inspect_stage';raise
    finally:persist(report)
