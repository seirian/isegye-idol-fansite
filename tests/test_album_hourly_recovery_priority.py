"""R-05: independent chart evidence must not be starved by album archives."""
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import album_observation_archive as archive
import album_capture_recovery as capture

AT = datetime(2026, 12, 13, 9, 40, tzinfo=timezone.utc)
HOUR = AT.replace(minute=0)
SHA = 'a'*40


def current():
    return {'generatedAt': HOUR.isoformat(), 'domesticCharts': {},
            'tracks': {'x': {'melon': {'trackId': '123', 'albumId': '45'},
                             'charts': {}}}}


def report():
    return {'addedPoints': 0, 'conflicts': 0, 'artifacts': [],
            'skippedArtifacts': [], 'errors': []}


def full_capture():
    rows = [['123', 1]] + [[str(1000+i), i] for i in range(2, 101)]
    return {'charts': {kind: {'sourceAt': HOUR.isoformat(), 'rows': rows}
                       for kind in archive.KINDS}}


class RecoveryPriority(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(archive, 'now', return_value=AT))
        self.enterContext(patch.object(archive, 'allowed', return_value=True))

    def test_independent_first_and_legacy_listing_failure_preserves_points(self):
        data, out, order = current(), report(), []
        original = deepcopy(data)

        def direct(doc, result, token, deadline, getter, at=None):
            order.append('direct')
            added, conflicts = capture.add_capture(doc, full_capture(), AT)
            result['addedPoints'] += added
            result['conflicts'] += conflicts

        def unavailable(*args, **kwargs):
            order.append('legacy')
            raise RuntimeError('synthetic listing failure')

        with patch.object(capture, 'recover', side_effect=direct), \
             patch.object(archive, 'request', side_effect=unavailable):
            archive.recover_archives(data, out, 'synthetic')
        self.assertEqual(order, ['direct', 'legacy'])
        self.assertEqual(out['addedPoints'], 2)
        self.assertEqual(data['generatedAt'], original['generatedAt'])
        self.assertEqual(data['domesticCharts'], original['domesticCharts'])
        self.assertEqual(data['tracks']['x']['charts']['melon_top100'][0]['at'], HOUR.isoformat())
        self.assertEqual(out['albumArchiveInspection']['stopReason'], 'listing_failed')
        self.assertEqual(out['recoveryInspection']['apiCalls'], 1)
        self.assertEqual(out['captureMissingAfter'], out['captureMissingAfterIndependent'])

    def test_shared_deadline_prevents_any_legacy_request(self):
        data, out, tick = current(), report(), [100.0]

        def direct(doc, result, token, deadline, getter, at=None):
            self.assertEqual(deadline, 220.0)
            tick[0] = deadline

        with patch.object(archive.time, 'monotonic', side_effect=lambda: tick[0]), \
             patch.object(capture, 'recover', side_effect=direct), \
             patch.object(archive, 'request') as request:
            archive.recover_archives(data, out, 'synthetic')
        request.assert_not_called()
        self.assertEqual(out['albumArchiveInspection']['stopReason'], 'budget_exhausted')
        self.assertEqual(out['recoveryInspection']['stopReason'], 'budget_exhausted')
        self.assertEqual(out['addedPoints'], 0)

    def test_direct_failure_does_not_suppress_verified_exact_attempt_fallback(self):
        for attempt in (2, 1):
            with self.subTest(attempt=attempt):
                data, out = current(), report()
                raw = b'fixture'
                item = {'id': 50, 'name': 'album-observation-99-2', 'expired': False,
                        'size_in_bytes': len(raw), 'digest': 'sha256:'+hashlib.sha256(raw).hexdigest(),
                        'created_at': AT.isoformat(), 'workflow_run': {'id': 99, 'head_sha': SHA}}
                archived = current()
                archived['domesticCharts'] = {k: {'source': archive.SOURCES[k]} for k in archive.KINDS}
                archived['tracks']['x']['charts'] = {k: [{'at': HOUR.isoformat(), 'trackId': '123',
                    'rank': 9, 'status': 'ranked'}] for k in archive.KINDS}
                calls = []

                def reader(url, token, binary=False, deadline=None):
                    calls.append(url)
                    self.assertIsNotNone(deadline)
                    if url.endswith('artifacts?per_page=100'):
                        return {'total_count': 1, 'artifacts': [item]}
                    if url.endswith('/actions/runs/99/attempts/2'):
                        return {'id': 99, 'run_attempt': attempt, 'status': 'completed',
                                'head_branch': 'main', 'path': '.github/workflows/albums-daily.yml',
                                'event': 'schedule', 'head_sha': SHA,
                                'repository': {'full_name': archive.REPOSITORY}}
                    if binary and url.endswith('/actions/artifacts/50/zip'):
                        return raw
                    raise AssertionError(url)

                with patch.object(capture, 'recover', side_effect=RuntimeError('direct inspection failed')), \
                     patch.object(archive, 'request', side_effect=reader), \
                     patch.object(archive, 'read_snapshot', return_value=archived) as read:
                    archive.recover_archives(data, out, 'synthetic')
                self.assertEqual(out['errors'][0]['source'], 'melon-chart-capture')
                self.assertTrue(any(s.endswith('/attempts/2') for s in calls))
                if attempt == 2:
                    self.assertEqual(out['addedPoints'], 2)
                    self.assertEqual(out['artifacts'][0]['runAttempt'], 2)
                    self.assertEqual(read.call_count, 1)
                else:
                    self.assertEqual(out['addedPoints'], 0)
                    read.assert_not_called()

    def test_night_boundary_stops_fallback(self):
        data, out, permit = current(), report(), [True]

        def direct(*args, **kwargs):
            permit[0] = False

        with patch.object(archive, 'allowed', side_effect=lambda: permit[0]), \
             patch.object(capture, 'recover', side_effect=direct), \
             patch.object(archive, 'request') as request:
            archive.recover_archives(data, out, 'synthetic')
        request.assert_not_called()
        self.assertEqual(out['albumArchiveInspection']['stopReason'], 'night_pause')

    def test_expired_request_cannot_open_network(self):
        with patch.object(archive.time, 'monotonic', return_value=100.0), \
             patch.object(archive, 'build_opener') as opener:
            with self.assertRaises(TimeoutError):
                archive.request(archive.API+'/actions/artifacts', 'synthetic', deadline=100.0)
        opener.assert_not_called()

    def test_already_published_observation_wins_direct_capture(self):
        data = current()
        data['tracks']['x']['charts']['melon_top100'] = [
            {'at': HOUR.isoformat(), 'trackId': '123', 'rank': 7, 'status': 'ranked'}]
        added, conflicts = capture.add_capture(data, full_capture(), AT)
        self.assertEqual((added, conflicts), (1, 1))
        self.assertEqual(data['tracks']['x']['charts']['melon_top100'][0]['rank'], 7)


if __name__ == '__main__':
    unittest.main()
