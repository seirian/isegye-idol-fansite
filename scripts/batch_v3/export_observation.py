"""Export only the public chart observations from a one-shot V3 probe, never raw HTML."""
import argparse
import hashlib
import json
from datetime import timedelta
from pathlib import Path
import re

from .archive import Archive
from .config import stamp, canonical
from .melon import URLS, validate_chart


def export_observation(report, archive, repository, run_id, attempt, sha):
    if repository != 'seirian/isegye-idol-fansite' or not re.fullmatch(r'[1-9][0-9]*',run_id) or not re.fullmatch(r'[1-9][0-9]*',attempt) or not re.fullmatch(r'[a-f0-9]{40}',sha):
        raise ValueError('invalid workflow origin')
    out={'schemaVersion':1,'repository':repository,'workflow':'batch-v3-source-probe.yml','runId':int(run_id),'runAttempt':int(attempt),'codeRevision':sha,'trialStarted':False,'publicationVerified':False,'productionChanged':False,'charts':{}}
    if report.get('trialStarted') is not False:raise ValueError('not an isolated probe')
    if report.get('status')=='scheduled_night_pause' and not report.get('charts'):
        out['status']='scheduled_night_pause';return out
    if report.get('productionChanged') is not False or report.get('status') not in ('complete','incomplete') or set(report['charts'])!=set(URLS):raise ValueError('invalid probe summary')
    slot=stamp(report['sourceSlot']); end=stamp(report['checkedAt']);out['sourceSlot']=slot.isoformat()
    if any([slot.minute,slot.second,slot.microsecond]):raise ValueError('not an hour boundary')
    for kind,item in report['charts'].items():
        if item.get('ok') is not True:continue
        if item.get('verified') is not True or item['evidence']['independent_source'] is not True or item['evidence']['source_kind']!=kind:raise ValueError('unverified source')
        ref=item['reference']; origin=item['evidence']['raw'];prefix='trial-preflight/melon/'+kind+'/'+slot.strftime('%Y%m%dT%H%M%SZ')+'/'
        for r,k in ((ref,'validated'),(origin,'raw')):
            if r['kind']!=k or stamp(r['indexed_at'])!=slot or r['path']!=prefix+k+'-'+r['sha256']+'.bin':raise ValueError('wrong archive identity')
        if ref['sha256']!=item['sha256']:raise ValueError('reference mismatch')
        raw=archive.read(origin); candidate=archive.read(ref); doc=json.loads(candidate); checked=stamp(doc['checkedAt'])
        if not slot<=checked<slot+timedelta(hours=1) or checked>end:raise ValueError('source time mismatch')
        # Reparse the archived response. Require the same canonical payload, not just a flag.
        verified=validate_chart(kind,slot,raw,checked)
        if canonical(verified)!=candidate or hashlib.sha256(raw).hexdigest()!=origin['sha256']:raise ValueError('replay diverged')
        chart=verified['charts'][kind]
        if any(not isinstance(song,str) or not re.fullmatch('[0-9]{1,20}',song) or type(rank) is not int for song,rank in chart['rows']):raise ValueError('non-public chart identifiers')
        out['charts'][kind]={'source':URLS[kind],'sourceAt':slot.isoformat(),'checkedAt':checked.isoformat(),'responseSha256':chart['responseSha256'],'validatedSha256':ref['sha256'],'rows':chart['rows']}
    out['status']='complete' if len(out['charts'])==len(URLS) else 'incomplete'
    if out['status']!=report['status']:raise ValueError('summary mismatch')
    return out


def main():
    import os
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--state',type=Path,required=True);p.add_argument('--report',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    result=export_observation(json.loads(a.report.read_bytes()),Archive(a.state/'archive'),*[os.environ[k] for k in ('GITHUB_REPOSITORY','GITHUB_RUN_ID','GITHUB_RUN_ATTEMPT','GITHUB_SHA')]);
    # Upload only this allowlisted JSON. An empty/partial export never proves a pair.
    with a.output.open('xb') as f:f.write(canonical(result)+b'\n')

if __name__=='__main__':main()
