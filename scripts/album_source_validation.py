"""Public-source PR validation with the same KST collection boundary as production.

No SFTP, publication, dispatch or recovery. A deferred validation is never
evidence of fresh source health, even when the workflow completes successfully.
"""
import json
import os
import sys

from album_hourly import ROOT, allowed, command, now

STAGES = (
    ('official_release_videos', ('scripts/check_album_release_videos.py',), 90),
    ('registered_release_preparation', ('scripts/prepare_album_release.py',), 180),
    ('fresh_public_collection', ('scripts/daily_albums.py',), 300),
    ('mandatory_source_validation', ('scripts/daily_albums.py', '--check'), 90),
)


def validate_sources(permitted=None, runner=None):
    permitted = permitted if permitted is not None else allowed
    runner = runner if runner is not None else command
    report = {'schemaVersion': 1, 'status': 'not_started', 'liveValidated': False,
              'checkedAt': now().isoformat(), 'completedStages': [], 'remoteWrites': False}
    for stage, argv, max_seconds in STAGES:
        if not permitted():
            report.update(status='deferred_night_pause', deferredBeforeStage=stage,
                          reason='KST 01:00-06:59: no new live validation',
                          finishedAt=now().isoformat())
            return report
        try:
            # Existing subprocess time budget also enforces the next night boundary.
            runner([sys.executable, *argv], max_seconds)
        except Exception as exc:
            # A started command that fails is not a planned skip. Never hide
            # source/validation errors as a successful deferral.
            report.update(status='failed', failedStage=stage, errorType=type(exc).__name__,
                          finishedAt=now().isoformat())
            return report
        report['completedStages'].append(stage)
    report.update(status='live_verified', liveValidated=True, finishedAt=now().isoformat())
    return report


def main():
    report = validate_sources()
    report.update(runId=os.getenv('GITHUB_RUN_ID'), runAttempt=os.getenv('GITHUB_RUN_ATTEMPT'),
                  commit=os.getenv('GITHUB_SHA'))
    (ROOT/'albums-source-validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(report, ensure_ascii=False))
    if report['status'] == 'deferred_night_pause':
        print('::notice::Live source validation deferred; fresh source evidence is still required before publication.')
    summary = os.getenv('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary, 'a', encoding='utf-8') as out:
            out.write('Album public source validation: '+report['status']+'\n')
            out.write('Live source evidence verified: '+str(report['liveValidated']).lower()+'\n')
            if not report['liveValidated']:
                out.write('This run does not satisfy the live-source validation gate.\n')
    return int(report['status'] == 'failed')


if __name__ == '__main__':
    raise SystemExit(main())
