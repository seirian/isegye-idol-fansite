"""Frozen, read-only incident replay. Observation evidence never authorizes publication."""
import collections
import concurrent.futures
import datetime as dt
import hashlib
import io
import json
import re
import subprocess
import zipfile
from pathlib import Path

REPO='seirian/isegye-idol-fansite'
ROOT='repos/'+REPO+'/actions/'
INDEX='66f92a67ae9e51886dcca680f03674ab2c41cf7cc29ee3eae107eca3b89c7787'
INDEX_ID=16074359654
END=dt.datetime.fromisoformat('2026-12-08T00:10:00+09:00')
KST=END.tzinfo
SOURCES={'melon_top100':'https://www.melon.com/chart/index.htm','melon_hot100':'https://www.melon.com/chart/hot100/index.htm?chartType=D100'}

def api(path):
    return subprocess.run(['gh','api','--method','GET',ROOT+path],capture_output=True,check=True,timeout=35).stdout

def digest(raw):return hashlib.sha256(raw).hexdigest()

def member(raw, name, limit):
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if z.namelist().count(name)!=1 or z.getinfo(name).file_size>limit:raise ValueError('archive member invalid')
        return z.read(name)

def instant(text):
    t=dt.datetime.fromisoformat(text.replace('Z','+00:00'))
    if t.tzinfo is None:raise ValueError('missing offset')
    return t.astimezone(KST)

def observe(data,r):
    if (data['repository'],data['workflow'],data['runId'],data['runAttempt'])!=(REPO,'melon-chart-capture.yml',r['id'],r['run_attempt']):raise ValueError('wrong provenance')
    checked=instant(data['checkedAt'])
    if checked>END or checked<instant(r['created_at']):raise ValueError('out of cutoff')
    charts=data['charts']; good={}
    if not isinstance(charts,dict) or not set(charts)<=set(SOURCES):raise ValueError('unexpected chart set')
    for key,c in charts.items():
        if not c or not c.get('rows'):continue
        t=instant(c['sourceAt']); rows=c['rows']
        if t.minute or t.second or t.microsecond or not (t<=checked<t+dt.timedelta(hours=1)):raise ValueError('source hour mismatch')
        if c['source']!=SOURCES[key] or not re.fullmatch('[a-f0-9]{64}',c['responseSha256']):raise ValueError('invalid origin or digest')
        if len(rows)!=100 or any(not isinstance(x,list) or len(x)!=2 or not isinstance(x[0],str) or not re.fullmatch('[0-9]+',x[0]) or type(x[1]) is not int for x in rows):raise ValueError('invalid row shape')
        if len({x[0] for x in rows})!=100 or sorted(x[1] for x in rows)!=list(range(1,101)):raise ValueError('not 100 unique IDs/ranks')
        canonical=json.dumps(sorted(rows,key=lambda x:x[1]),separators=(',',':')).encode()
        good[key]={'slot':t.isoformat(),'row_sha256':digest(canonical),'response_sha256':c['responseSha256']}
    return {'reported_status':data.get('status'),'checked':checked.isoformat(),'charts':good}

def examine(r):
    out={'run_id':r['id'],'attempt':r['run_attempt'],'charts':{}}
    try:
        if r['cutoff_conclusion'] in ('unknown_updated_after_cutoff','not_terminal'):raise ValueError('not final at cutoff')
        ajson=json.loads(api(f"runs/{r['id']}/artifacts?per_page=100")); items=ajson['artifacts']; name=f"melon-chart-capture-{r['id']}-{r['run_attempt']}"
        matches=[a for a in items if a['name']==name];
        if len(items)!=ajson['total_count'] or len(matches)!=1:raise ValueError('absent or ambiguous archive')
        a=matches[0]; w=a['workflow_run']; out['artifact_id']=a['id']
        if w['id']!=r['id'] or w['repository_id']!=1420003647 or w['head_repository_id']!=1420003647 or w['head_sha']!=r['head_sha'] or w['head_branch']!='main':raise ValueError('wrong archive origin')
        if a['expired'] or not 0<a['size_in_bytes']<=150000:raise ValueError('expired or oversized archive')
        raw=api(f"artifacts/{a['id']}/zip"); h=digest(raw)
        if len(raw)!=a['size_in_bytes'] or 'sha256:'+h!=a['digest']:raise ValueError('archive digest mismatch')
        out['archive_sha256']=h;out.update(observe(json.loads(member(raw,'melon-chart-capture.json',150000)),r));out['review']='read'
    except (KeyError,ValueError,TypeError,OSError,zipfile.BadZipFile,subprocess.SubprocessError,AttributeError) as e:
        out['review']='unverified';out['reason']=str(e)[:160] if isinstance(e,ValueError) else type(e).__name__
    return out

def main():
    raw=api(f'artifacts/{INDEX_ID}/zip');
    if digest(raw)!=INDEX:raise ValueError('wrong incident index')
    records=[json.loads(l) for l in member(raw,'run-index.jsonl',4000000).splitlines()]; selected=[r for r in records if r['path']=='.github/workflows/melon-chart-capture.yml' and r['head_branch']=='main']
    if len(selected)!=139:raise ValueError('frozen index coverage mismatch')
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex: rows=list(ex.map(examine,selected))
    seen=collections.defaultdict(set)
    for row in rows:
        for key,c in row['charts'].items():seen[(key,c['slot'])].add(c['row_sha256'])
    hourly=[]
    for d in range(5,8):
        for hour in (0,*range(7,24)):
            slot=END.replace(day=d,hour=hour,minute=0).isoformat();record={'slot_kst':slot}
            for key in SOURCES:
                n=len(seen[key,slot]);record[key]=('no_verified_capture' if n==0 else 'conflicting' if n>1 else 'observed')
            hourly.append(record)
    result={'cutoff':END.isoformat(),'runs':rows,'last_three_complete_days':hourly,'publication_verified_by_this_audit':False,'scope':'only independently archived capture evidence, not album archives or site publication; no verified capture is not proof the chart was never observed'}
    Path('dec08-chart-replay.json').write_text(json.dumps(result,indent=2)+'\n'); print(' архивes:',dict(collections.Counter(x['review'] for x in rows)));print('hours:',dict(collections.Counter((x['melon_top100'],x['melon_hot100']) for x in hourly)))

if __name__=='__main__':main()
