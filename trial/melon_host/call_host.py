"""Run at the chosen KST hour from an independent scheduler, never on the web host.
Only the caller token is needed; no DB/SSH credentials. Does not install a schedule.
"""
from __future__ import annotations
import argparse, getpass, hashlib, http.client, json, os, re, ssl, sys, time
from datetime import datetime, timezone
from pathlib import Path

def main() -> None:
    p=argparse.ArgumentParser();p.add_argument('--slot',required=True,help='ISO 8601 hour with timezone');p.add_argument('--output',type=Path,required=True);args=p.parse_args()
    at=datetime.fromisoformat(args.slot);assert_aware=at.utcoffset() is not None
    if not assert_aware or at.minute or at.second or at.microsecond: raise SystemExit('Use an exact, timezone-aware hour')
    slot=int(at.timestamp());kst_hour=(slot//3600+9)%24
    if kst_hour in range(1,7) or not slot<=time.time()<slot+3540:raise SystemExit('Not inside the chosen active slot, with a minute of safety margin')
    token=os.getenv('MELON_CALLER_TOKEN') or getpass.getpass('One-slot caller key (hidden): ')
    if not re.fullmatch(r'[a-f0-9]{64}',token):raise SystemExit('Malformed one-slot key')
    def call(auth: str) -> tuple[int,dict]:
        c=http.client.HTTPSConnection('isegye-idol.kr',timeout=40,context=ssl.create_default_context())
        try:
            c.request('POST','/ops/melon-trial/index.php',body=b'',headers={'Authorization':'Bearer '+auth,'Cache-Control':'no-store'});r=c.getresponse();body=r.read(8193)
            if len(body)>8192:raise ValueError('Oversize response')
            obj=json.loads(body); return r.status,obj
        finally:c.close()
    # Create a new local receipt before any POST. No automatic retry after uncertain delivery.
    with args.output.open('x',encoding='utf8') as f:
        def line(d): f.write(json.dumps(d,separators=(',',':'))+'\n');f.flush();os.fsync(f.fileno())
        line({'scope':'inour_host_trial','slot':args.slot,'startedUtc':datetime.now(timezone.utc).isoformat()})
        try:
            code,obj=call('invalid');line({'anonymousStatus':code});
            if code!=403 or obj!={'error':'denied'}:raise ValueError('Unauthenticated route check failed')
            expected={'melon_top100','melon_hot100'};original={}
            for number in (1,2):
                line({'request':number,'phase':'sending','at':datetime.now(timezone.utc).isoformat()});code,obj=call(token)
                # Allowlist receipt fields; do not persist server bodies or tokens.
                charts=obj.get('charts',{});summary={'request':number,'http':code,'charts':{}}
                for k in expected:
                    row=charts.get(k,{});state=row.get('state');detail={'state':state if state in ('saved','already_saved','unverified') else 'unknown'}
                    for key in ('sourceSha256','ranksSha256'):
                        if re.fullmatch('[0-9a-f]{64}',str(row.get(key,''))): detail[key]=row[key]
                    if isinstance(row.get('reason'),str) and re.fullmatch('[a-z0-9_]{1,72}',row['reason']):detail['reason']=row['reason']
                    detail['rows']=row.get('rows') if isinstance(row.get('rows'),int) else None;summary['charts'][k]=detail
                line(summary)
                if code!=200 or obj.get('productionPublished') is not False or set(charts)!=expected:raise ValueError('Incomplete observation')
                for k,row in charts.items():
                    if datetime.fromisoformat(row['sourceAt']).timestamp()!=slot or row['rows']!=100 or row['state']!=('saved' if number==1 else 'already_saved'):raise ValueError('Different slot or unexpected delivery state')
                    digests=tuple(row.get(t,'') for t in ('sourceSha256','ranksSha256'))
                    if not all(re.fullmatch('[0-9a-f]{64}',v) for v in digests):raise ValueError('Missing digest')
                    if number==2 and original.get(k)!=digests:raise ValueError('Readback changed')
                    original[k]=digests
            line({'endpointChecksPassed':True,'databaseIndependentlyVerified':False,'recurringScheduleVerified':False,'productionPublished':False})
        except Exception as exc:
            line({'endpointChecksPassed':False,'stageErrorClass':type(exc).__name__,'blindRetry':False});raise SystemExit('Trial did not pass; inspect the receipt and reconcile first.') from None
if __name__=='__main__': main()
