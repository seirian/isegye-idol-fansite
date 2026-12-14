"""R-05 operational failure policy: no repeated full collection on unknown errors."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import socket
import ssl
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts'))
import album_hourly as hourly
from album_source_errors import diagnostic, failure_class

AT = datetime(2026, 12, 14, 9, 50, tzinfo=timezone.utc)
HOUR = hourly.slot(AT)


def candidate(source=HOUR, catalog_error=False):
    return {'generatedAt': AT.isoformat(),
            'providers': {'melon': {'state': 'error' if catalog_error else 'ok',
                'errors': [{'error': 'URLError', 'errorClass': 'dns'}] if catalog_error else []}},
            'domesticCharts': {kind: {'state': 'ok', 'checkedAt': AT.isoformat(),
                'updatedAt': source.isoformat()} for kind in hourly.KINDS},
            'tracks': {'x': {'melon': {'trackId': '123'}, 'charts': {
                kind: [{'at': source.isoformat(), 'trackId': '123', 'rank': 1, 'status': 'ranked'}]
                for kind in hourly.KINDS}}}}


def complete():
    return {'state': 'complete', 'incompleteRequired': []}


class AlbumSourceFailurePolicy(unittest.TestCase):
    def test_sanitized_error_classes(self):
        for error, label in (
                (URLError(socket.gaierror(-2, 'private-host')), 'dns'),
                (URLError(TimeoutError('private URL')), 'timeout'),
                (URLError(ssl.SSLError('private certificate')), 'tls'),
                (URLError(ConnectionRefusedError('private address')), 'connection'),
                (URLError('private signed URL'), 'network'),
                (HTTPError('https://example.invalid/private', 403, 'private body', {}, None), 'http_status_403'),
                (ValueError('private source data'), 'source_validation')):
            self.assertEqual(failure_class(error), label)
            self.assertNotIn('private', json.dumps(diagnostic(error)))

    def test_failed_chart_never_claims_attempt_as_source(self):
        doc = candidate()
        kind = hourly.KINDS[0]
        doc['domesticCharts'][kind].update(state='error', updatedAt=AT.isoformat(), errorClass='dns')
        current = hourly.coverage(doc, AT)
        self.assertIsNone(current['charts'][kind]['sourceAt'])
        self.assertEqual(current['charts'][kind]['sourceCheckedAt'], AT.isoformat())
        self.assertFalse(current['charts'][kind]['current'])

    def test_catalog_failure_never_retries_full_collection(self):
        doc = candidate(catalog_error=True)
        for kind in hourly.KINDS:
            doc['domesticCharts'][kind].update(state='error', updatedAt=None, errorClass='network')
        health = {'state': 'partial', 'incompleteRequired': ['melon:x', *hourly.KINDS]}
        result, calls = self.run_collector(doc, health)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['failureReason'], 'mandatory_catalog_unverified')
        self.assertEqual(len(result['attempts']), 1)
        self.assertEqual(result['attempts'][0]['failure']['catalogErrorClasses'], ['dns'])
        self.assertEqual(calls, 2)  # video verification plus one full collection

    def test_chart_transport_or_schema_failure_is_not_a_delayed_chart(self):
        for reason in ('dns', 'timeout', 'http_status_429', 'source_validation'):
            with self.subTest(reason=reason):
                doc = candidate()
                kind = hourly.KINDS[0]
                doc['domesticCharts'][kind].update(state='error', updatedAt=None, errorClass=reason)
                decision = hourly.collection_failure(doc,
                    {'state': 'partial', 'incompleteRequired': [kind]}, hourly.coverage(doc, AT))
                self.assertFalse(decision['retryable'])
                self.assertEqual(decision['reason'], 'mandatory_chart_request_or_validation_failed')

    def test_only_verified_previous_hour_can_retry(self):
        doc = candidate(HOUR-timedelta(hours=1))
        decision = hourly.collection_failure(doc, complete(), hourly.coverage(doc, AT))
        self.assertTrue(decision['retryable'])
        result, calls = self.run_collector(doc, complete())
        self.assertEqual(result['failureReason'], 'verified_source_hour_retry_budget_exhausted')
        self.assertEqual(len(result['attempts']), 3)
        self.assertEqual(calls, 4)
        for offset in (-2, 1):
            doc = candidate(HOUR+timedelta(hours=offset))
            self.assertFalse(hourly.collection_failure(doc, complete(), hourly.coverage(doc, AT))['retryable'])

    def test_previous_hour_with_missing_points_is_not_verified_delay(self):
        doc = candidate(HOUR-timedelta(hours=1))
        doc['tracks']['x']['charts'][hourly.KINDS[0]] = []
        result = hourly.collection_failure(doc, complete(), hourly.coverage(doc, AT))
        self.assertFalse(result['retryable'])

    def test_current_source_with_missing_points_is_not_delay(self):
        doc = candidate()
        doc['tracks']['x']['charts'][hourly.KINDS[0]] = []
        result = hourly.collection_failure(doc, complete(), hourly.coverage(doc, AT))
        self.assertFalse(result['retryable'])
        self.assertEqual(result['reason'], 'current_hour_coverage_unverified')

    def test_missing_other_mandatory_source_is_not_delay(self):
        doc = candidate(HOUR-timedelta(hours=1))
        result = hourly.collection_failure(doc, {'state': 'partial',
                    'incompleteRequired': ['identity:x']}, hourly.coverage(doc, AT))
        self.assertFalse(result['retryable'])

    def test_complete_current_hour_still_succeeds(self):
        result, calls = self.run_collector(candidate(), complete())
        self.assertEqual(result['status'], 'collected')
        self.assertEqual(calls, 2)

    def test_subprocess_failure_is_not_blindly_retried(self):
        with patch.object(hourly, 'allowed', return_value=True), \
             patch.object(hourly, 'command', side_effect=[None, RuntimeError('private details')]) as cmd:
            result = hourly.collect()
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['failureReason'], 'collection_or_validation_error')
        self.assertEqual(cmd.call_count, 2)
        self.assertNotIn('private', str(result))

    def run_collector(self, doc, health):
        import daily_albums
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'albums').mkdir()
            (root/'albums/snapshot.json').write_text(json.dumps(doc))
            with patch.object(hourly, 'ROOT', root), patch.object(hourly, 'now', return_value=AT), \
                 patch.object(hourly, 'allowed', return_value=True), \
                 patch.object(hourly, 'remaining', return_value=600), \
                 patch.object(hourly, 'command') as command, patch.object(hourly.time, 'sleep'), \
                 patch.object(daily_albums, 'validate', side_effect=lambda data, **kw: data), \
                 patch.object(daily_albums, 'health', return_value=health), \
                 patch.object(hourly, 'write_report'):
                result = hourly.collect()
                return result, command.call_count


if __name__ == '__main__':
    unittest.main()
