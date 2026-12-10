"""Fixed plan; no network writes or historical substitution. All time is KST."""
import datetime as dt
import json, os, subprocess, time
from pathlib import Path

REPO='seirian/isegye-idol-fansite'
KST=dt.timezone(dt.timedelta(hours=9))
START=int(dt.datetime(2026,12,14,9,tzinfo=KST).timestamp())
END=START+72*3600
MARKER='[melon-72h-20261214] '
WORKFLOW='.github/workflows/melon-private-72h.yml'
PATHS=(WORKFLOW,'scripts/melon_72h_plan.py','scripts/melon_hosted_72h.py',
       'monitoring/Melon72h.php','scripts/build_batch_monitor_host.py')
ROOT=Path(__file__).resolve().parents[1]
def need(ok,msg):
    if not ok: raise ValueError(msg)
def stamp(t):return dt.datetime.fromtimestamp(t,KST).isoformat()
def parse(s):return int(dt.datetime.fromisoformat(s.replace('Z','+00:00')).timestamp())
def charts(slot):
    need(START<=slot<END and slot%3600==0,'outside_trial_window')
    return ('top',) if 1<=dt.datetime.fromtimestamp(slot,KST).hour<=6 else ('top','hot')
def expected():
    return [{'slot':s,'slotKst':stamp(s),'charts':list(charts(s)),
             'hotNotPublished':'hot' not in charts(s)} for s in range(START,END,3600)]
def target(created,now):
    slot=created//3600*3600
    charts(slot)
    # Do not remap a queued or missed run to a later source hour.
    need(slot+720<=created<slot+3240 and slot+720<=now<slot+3240,'outside_delivery_window')
    return slot
def api(endpoint):
    return json.loads(subprocess.check_output(['gh','api','repos/'+REPO+'/'+endpoint],text=True))
def deployments(sha=None):
    q='actions/workflows/production.yml/runs?branch=main&event=push&per_page=100'
    if sha: q+='&head_sha='+sha
    else: q+='&created=2026-12-10T00:00:00Z..2026-12-14T00:00:00Z'
    doc=api(q);rows=doc['workflow_runs']
    need(doc['total_count']==len(rows)<=100,'deployment_inventory_incomplete')
    return rows
def good(run):
    return (run.get('event')=='push' and run.get('head_branch')=='main' and
        run.get('head_repository',{}).get('full_name')==REPO and
        run.get('status')=='completed' and run.get('conclusion')=='success' and
        run.get('run_attempt')==1 and run.get('path')=='.github/workflows/production.yml')
def deployed_jobs(run):
    doc=api('actions/runs/'+str(run['id'])+'/attempts/1/jobs?per_page=100')
    rows=doc['jobs']
    need(doc['total_count']==len(rows)<=100,'deployment_jobs_incomplete')
    for name in ('Prepare verified production candidate','Publish verified production candidate',
                 'Install protected monitor'):
        found=[j for j in rows if j['name']==name]
        need(len(found)==1 and found[0]['status']=='completed' and found[0]['conclusion']=='success',
             'deployment_job_not_verified')
    return True

def plan():
    env=os.environ;sha=env['GITHUB_SHA'];run_id=int(env['GITHUB_RUN_ID'])
    need(env.get('GITHUB_ACTIONS')=='true' and env.get('GITHUB_REPOSITORY')==REPO and
        env.get('GITHUB_REF')=='refs/heads/main' and env.get('GITHUB_EVENT_NAME')=='schedule' and
        env.get('GITHUB_RUN_ATTEMPT')=='1' and env.get('GITHUB_JOB') in ('plan','capture'),'wrong_identity')
    need(all(env.get(k)!='true' for k in ('PRODUCTION_PAUSED','ISEGYE_ALBUMS_PAUSED')),'paused')
    run=api('actions/runs/'+str(run_id))
    need(run['id']==run_id and run['head_sha']==sha and run['event']=='schedule' and
        run['head_branch']=='main' and run['run_attempt']==1 and run['path']==WORKFLOW,'run_identity')
    slot=target(parse(run['created_at']),int(time.time()))
    activation=[x for x in deployments() if good(x) and
        x.get('head_commit',{}).get('message','').startswith(MARKER) and parse(x['updated_at'])<START]
    need(len(activation)==1,'missing_or_ambiguous_prestart_deployment')
    active=activation[0];deployed_jobs(active)
    # An unrelated later release is OK only if every trial implementation byte
    # is identical to the pre-start approved release and it was deployed.
    for p in PATHS:
        local=subprocess.check_output(['git','hash-object',str(ROOT/p)],text=True).strip()
        need(api('contents/'+p+'?ref='+active['head_sha'])['sha']==local,'trial_code_changed')
    need(api('git/ref/heads/main')['object']['sha']==sha,'main_moved')
    deployed=[x for x in deployments(sha) if good(x)]
    need(len(deployed)==1,'current_release_not_verified')
    if deployed[0]['id']!=active['id']:deployed_jobs(deployed[0])
    return {'status':'registered','run':str(run_id),'slot':slot,'slotKst':stamp(slot),
        'requestedKst':stamp(parse(run['created_at'])),'registeredKst':stamp(time.time()),
        'activationDeployment':active['id'],'activationCommit':active['head_sha'],
        'activationCompletedKst':stamp(parse(active['updated_at'])),
        'releaseDeployment':deployed[0]['id'],'commit':sha,
        'windowStartKst':stamp(START),'windowEndKst':stamp(END),'expected':expected(),
        'expectedCharts':list(charts(slot))}
if __name__=='__main__':
    out=Path('melon-72h-plan.json')
    report={'status':'failed','run':os.getenv('GITHUB_RUN_ID'),'expected':expected(),
            'windowStartKst':stamp(START),'windowEndKst':stamp(END)}
    try:
        if not START<=time.time()<END:
            report['status']='outside_window';raise SystemExit(0)
        report.update(plan())
        with open(os.environ['GITHUB_OUTPUT'],'a') as f:
            print('slot='+str(report['slot']),file=f);print('registered='+report['registeredKst'],file=f)
        print('Registered',report['slotKst'],'request',report['requestedKst'],'activation',report['activationDeployment'])
    except ValueError as e:
        report['reason']=str(e)
        raise
    finally:out.write_text(json.dumps(report,indent=2)+'\n')
