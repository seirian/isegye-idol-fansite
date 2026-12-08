"""Separate fixed 72-hour trial; no database, feed publication, or automatic retries."""
import hashlib, http.client, json, os, re, secrets, stat, subprocess, time
from datetime import datetime,timezone,timedelta
from pathlib import Path
from bs4 import BeautifulSoup
import inour_sftp as d
import production_lock as locks
from recover_production_lock import connection
from build_batch_monitor_host import patched
import auth_routing as routing
from melon_72h_plan import plan, charts, START, END

ROOT=Path(__file__).resolve().parents[1]; ROUTE='/ops/melon-trial/72h'; BASE='/.melon-capture-72h-dec10-v1'
KST=timezone(timedelta(hours=9)); OUT=Path('melon-72h-result.json'); SHA=lambda b:hashlib.sha256(b).hexdigest()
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
def read_private(r,folder,n):
    f=folder+'/'+n;q=r.info(f);require(q is not None and stat.S_ISREG(q.st_mode) and stat.S_IMODE(q.st_mode)==0o600,'private_file_mode');return r.read(f),q.st_mtime

def verify(r,folder,slot,reply,expect):
    require(set(reply)=={'slot',*charts(slot)} and reply['slot']==slot,'response_scope');fingerprint={}
    for chart in charts(slot):
        data={}
        for ext in ('attempt','raw','ranks','receipt'):
            b,t=read_private(r,folder,chart+'.'+ext);data[ext]=b;fingerprint[chart+'.'+ext]=[SHA(b),len(b),t]
        raw,rb=data['raw'],data['ranks'];rs=json.loads(rb);soup=BeautifulSoup(raw,'html.parser');year=soup.select('.calendar_prid .year');hour=soup.select('.calendar_prid .hour');require(len(year)==len(hour)==1 and year[0].get_text(strip=True)+' '+hour[0].get_text(strip=True)==datetime.fromtimestamp(slot,KST).strftime('%Y.%m.%d %H:%M'),'source_clock')
        observed=[]
        for row in soup.select('tr[data-song-no]'):
            rank=row.select('span.rank');sid=row['data-song-no'];require(len(rank)==1 and re.fullmatch('[1-9][0-9]{0,15}',sid),'source_shape');observed.append([sid,int(rank[0].get_text(strip=True))])
        observed.sort(key=lambda v:v[1]);require(observed==rs and len(set(v[0] for v in rs))==100 and [v[1] for v in rs]==list(range(1,101)),'independent_rank_mismatch'); a,b=SHA(raw),SHA(rb)
        require(data['attempt']==f'{slot} {chart}\n'.encode() and data['receipt']==f'{a} {b}\n'.encode() and reply[chart]=={'state':expect,'rows':100,'sourceSha256':a,'ranksSha256':b},'receipt_mismatch')
    return fingerprint

def private_new(r,p,data):
    r.parents(p);require(r.info(p) is None,'prior_file_preserved')
    with r.s.open(p,'wx') as handle:
        r.s.chmod(p,0o600);handle.write(data);handle.flush()
    require(stat.S_IMODE(r.info(p).st_mode)==0o600 and r.read(p)==data,'private_write_readback')
def private_dir(r,p):
    r.parents(p);r.s.mkdir(p,0o700);r.directory(p)
    require(stat.S_IMODE(r.info(p).st_mode)==0o700,'private_dir_mode')
def exercise(r,slot,report):
    base=d.ROOT+BASE;folder=base+'/'+str(slot);marker=b'melon-72h-dec10-v1\n'
    if r.info(base) is None:
        private_dir(r,base);private_new(r,base+'/.owner',marker);private_new(r,base+'/.htaccess',b'Require all denied\n')
    r.directory(base);require(stat.S_IMODE(r.info(base).st_mode)==0o700 and read_private(r,base,'.owner')[0]==marker and read_private(r,base,'.htaccess')[0]==b'Require all denied\n','private_root_mismatch')
    require(r.info(folder) is None,'prior_or_uncertain_slot_preserved')
    denial();private_dir(r,folder);private_new(r,folder+'/.htaccess',b'Require all denied\n')
    canary=secrets.token_hex(24).encode();private_new(r,folder+'/canary',canary)
    path=BASE+'/'+str(slot)+'/canary'
    for host,suffix in [('isegye-idol.kr',path)]+[(h,p+path) for h in ('mir.yeop.net','yeop.net') for p in ('','/_isegye_idol')]:
        code,body,_=request('GET',suffix,host=host)
        require(canary not in body and (host!='isegye-idol.kr' or code in (403,404)),'directory_exposure')
        require(code<500,'privacy_probe_unavailable')
    report['webPrivacyVerified']=True
    key=secrets.token_hex(32);now=int(time.time())
    require(slot+720<=now<slot+3240,'missed_slot')
    grant=f'{slot} {min(slot+3540,now+300)} {SHA(key.encode())}\n'.encode();gp=folder+'/grant'
    try:
        private_new(r,gp,grant);denial(secrets.token_hex(32))
        code,obj=call(key,'writable')
        require(code==200 and obj=={'slot':slot,'writable':True} and read_private(r,folder,'php-proof')[0]==(SHA(('write-proof:'+key).encode())+'\n').encode(),'web_write_denied')
        report.update(phpWriteVerified=True,acceptedKst=stamp(time.time()));persist(report)
        for i,expected in enumerate(('saved','already_saved')):
            report['delivery']=i+1;report['sentKst'+str(i+1)]=stamp(time.time());persist(report)
            code,obj=call(key,'capture');report['http'+str(i+1)]=code
            report['receivedKst'+str(i+1)]=stamp(time.time())
            if code!=200:
                report['chartErrors']={c:(obj.get(c,{}) or {}).get('error','not_reported') for c in charts(slot)}
                report['partialResponseStates']={c:{k:obj[c][k] for k in ('state','rows','sourceSha256','ranksSha256') if k in obj[c]} for c in charts(slot) if isinstance(obj.get(c),dict)}
                persist(report)
                raise ValueError('capture_not_verified')
            fp=verify(r,folder,slot,obj,expected);report['charts'+str(i+1)]={c:obj[c] for c in charts(slot)}
            if i==0:before=fp;report['fileFingerprints']=fp
            else:
                require(before==fp,'replay_changed_disk');report['ranksIndependentlyMatched']=100*len(charts(slot));report['filesAndTimesUnchanged']=True
            persist(report)
    finally:
        current=r.read(gp)
        if current==grant:r.remove_own(gp,grant)
        else:require(current is None,'changed_grant_preserved')
        require(r.info(gp) is None,'grant_not_removed');denial(key);report['revoked']=True

def protected(r):
    names=('.albums-feed/current.json','.batch-monitoring/active.json','.schedule-feed/current.json','.music-feed/current.json','.history-feed/current.json',
           '.playground-bank/current.json','.review-1st/active.json','.review-2nd/active.json',
           '.review-albums/active.json','.review-fanmade/active.json','.review-playground/active.json')
    result={'sharedHashes':r.snapshot(),'sharedMtimes':{p:(r.info(p).st_mtime if r.info(p) is not None else None) for p in d.PROTECTED}}
    for name in names:
        p=d.ROOT+'/'+name;info=r.info(p)
        result[p]=None if info is None else (SHA(r.read(p)),info.st_mtime)
    # The previous approved single-slot evidence must not be adopted or modified.
    previous=d.ROOT+'/.melon-capture-dec08-v1'
    r.directory(previous)
    require(r.info(previous+'/grant') is None,'prior_trial_grant_present')
    rows={}
    for c in ('top','hot'):
        for ext in ('attempt','raw','ranks','receipt'):
            name=c+'.'+ext
            raw,mtime=read_private(r,previous,name)
            rows[name]=(SHA(raw),len(raw),mtime)
    result['previousTrial']=rows
    return result

def main(report):
    env=os.environ;sha=env['GITHUB_SHA'];p=plan();slot=p['slot']
    require(env.get('GITHUB_JOB')=='capture' and str(slot)==env.get('TARGET_SLOT'),'wrong_slot')
    report['planRegisteredKst']=env['PLAN_REGISTERED_KST']
    report.update({k:v for k,v in p.items() if k not in ('status','expected')});report['executingKst']=stamp(time.time());persist(report)
    pw=env.pop('ISEGYE_SFTP_PASSWORD');require(pw,'no_transport')
    with connection(pw) as r:
        r.directory('/web');r.directory(d.ROOT);require(r.read(d.ROOT+'/.isegye-owner')==d.OWNER and all(r.info(p) is None for p in ('/web/.yeop-migration-lock',d.ROOT+'/.auth-stage-lock')),'maintenance_or_owner');lock=locks.acquire(r,purpose='melon_private_72h',report=report,commit=sha)
        try:
            router=r.read(d.ROOT+'/.htaccess');rid,gated=routing.release_of(router);require(gated,'unprotected');meta=json.loads(r.read(d.ROOT+'/_isegye_releases/'+rid+'/build-info.json'));require(meta.get('mode')=='production' and meta.get('commit')==sha,'release_changed');ep=d.ROOT+'/access.php';ent=r.read(ep);m=re.search(rb"/\.auth-runtime/(g[0-9a-f]{12})'",ent);require(m,'unexpected_entry');rt=m[1].decode();dr=d.ROOT+'/.auth-runtime/'+rt+'/';r.parents(dr+'Gateway.php');require(ent==routing.entry(r.read(dr+'access.php.template'),rt) and r.read(dr+'Gateway.php')==patched((ROOT/'auth/Gateway.php').read_text()).encode() and r.read(dr+'Melon72h.php')==(ROOT/'monitoring/Melon72h.php').read_bytes(),'runtime_mismatch');before=protected(r)
            try:exercise(r,slot,report)
            finally:report['protectedUnchanged']=(before==protected(r) and r.read(ep)==ent and r.read(d.ROOT+'/.htaccess')==router);require(report['protectedUnchanged'],'protected_state_changed')
        finally:
            locks.release(r,lock);report['lockReleased']=lock.released
    require(report.get('lockReleased') and report.get('revoked') and report.get('protectedUnchanged'),'cleanup_incomplete')

if __name__=='__main__':
    report={'status':'failed','run':os.getenv('GITHUB_RUN_ID'),'dbAccessed':False,'published':False,'recurring':True}
    try:main(report);report['status']='verified';report['completedKst']=stamp(time.time())
    except Exception as err:
        report['errorType']=type(err).__name__;report['reason']=str(err) if type(err) is ValueError and re.fullmatch('[a-z_]{1,64}',str(err)) else 'inspect_stage';raise
    finally:persist(report)
