#!/usr/bin/env python3
"""Restricted Git journal storage for the isolated V2 trial.

Only one journal path on one fixed non-production branch can be mutated.
Single-parent, non-force ref updates implement compare-and-swap: concurrent
siblings cannot both fast-forward the same branch. A lost acknowledgement is
resolved by reading the exact candidate, never by resubmitting a side effect.
"""
from __future__ import annotations

import base64
from copy import deepcopy
import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

REPOSITORY = 'seirian/isegye-idol-fansite'
LEDGER_BRANCH = 'batch-v2-trial-ledger'
MAX_BYTES = 12_000_000
SHA = re.compile(r'[0-9a-f]{40}')
TRIAL = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}')


class StoreError(RuntimeError):
    def __init__(self, reason_code, status=None):
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.status = status


class StoreConflict(StoreError):
    pass


class DeliveryUnknown(StoreError):
    pass


def canonical(document):
    try:
        raw = (json.dumps(document, ensure_ascii=False, sort_keys=True,
                          separators=(',', ':'), allow_nan=False) + '\n').encode('utf-8')
    except (TypeError, ValueError):
        raise StoreError('invalid_json_document') from None
    if len(raw) > MAX_BYTES:
        raise StoreError('journal_size_exceeded')
    return raw


def parse(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_BYTES:
        raise StoreError('invalid_json_bytes')
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise StoreError('duplicate_json_key')
            result[key] = value
        return result
    def bad_constant(_):
        raise StoreError('invalid_json_constant')
    try:
        document = json.loads(raw.decode('utf-8'), object_pairs_hook=pairs,
                              parse_constant=bad_constant)
    except (ValueError, UnicodeError):
        raise StoreError('invalid_json_document') from None
    if not isinstance(document, dict):
        raise StoreError('json_object_required')
    return document


class Budget:
    """One explicit REST budget, including failed calls and reconciliation.

    Reserve is unavailable to source inspection, but remains available for
    persisting failure receipts. Actions artifact upload traffic is separate.
    Persist snapshot() locally between execute/finalize to retain this budget.
    """
    def __init__(self, max_calls=360, reserve=48, snapshot=None):
        if type(max_calls) is not int or not 40 <= max_calls <= 400:
            raise StoreError('invalid_api_budget')
        if type(reserve) is not int or not 8 <= reserve < max_calls:
            raise StoreError('invalid_api_reserve')
        self.max_calls, self.reserve = max_calls, reserve
        self.calls = self.reads = self.writes = 0
        self.rate_samples = []
        self.blocked_until = 0
        if snapshot is not None:
            if (not isinstance(snapshot, dict) or snapshot.get('maxCalls') != max_calls
                    or snapshot.get('reserve') != reserve):
                raise StoreError('budget_snapshot_mismatch')
            for attr in ('calls', 'reads', 'writes'):
                value = snapshot.get(attr)
                if type(value) is not int or not 0 <= value <= max_calls:
                    raise StoreError('invalid_budget_snapshot')
                setattr(self, attr, value)
            if self.calls != self.reads + self.writes:
                raise StoreError('invalid_budget_snapshot')
            blocked = snapshot.get('blockedUntil', 0)
            if type(blocked) not in (int, float) or not 0 <= blocked < 100_000_000_000:
                raise StoreError('invalid_budget_snapshot')
            self.blocked_until = blocked

    def take(self, category='read', critical=False):
        if category not in ('read', 'write') or type(critical) is not bool:
            raise StoreError('invalid_budget_category')
        if time.time() < self.blocked_until:
            raise StoreError('github_throttle_active')
        ceiling = self.max_calls if critical else self.max_calls - self.reserve
        if self.calls >= ceiling:
            raise StoreError('api_budget_exhausted')
        self.calls += 1
        if category == 'read':
            self.reads += 1
        else:
            self.writes += 1

    def record_rate(self, headers):
        if not hasattr(headers, 'get'):
            return
        row = {}
        for key in ('x-ratelimit-limit', 'x-ratelimit-remaining', 'x-ratelimit-reset', 'retry-after'):
            value = headers.get(key)
            if isinstance(value, str) and value.isdigit():
                row[key] = int(value)
        if row:
            self.rate_samples = (self.rate_samples + [row])[-8:]
            if row.get('retry-after', 0) > 0:
                self.blocked_until = max(self.blocked_until, time.time() + row['retry-after'])
            if row.get('x-ratelimit-remaining') == 0:
                self.blocked_until = max(self.blocked_until, row.get('x-ratelimit-reset', time.time() + 60))

    def snapshot(self):
        return {'maxCalls': self.max_calls, 'reserve': self.reserve, 'calls': self.calls,
                'reads': self.reads, 'writes': self.writes,
                'blockedUntil': self.blocked_until,
                'rateSamples': deepcopy(self.rate_samples),
                'scope': 'explicit_github_rest_calls_excludes_actions_artifact_upload'}


class GitLedgerStore:
    def __init__(self, repo=REPOSITORY, branch=LEDGER_BRANCH, trial_id=None,
                 token=None, api=None, budget=None):
        if repo != REPOSITORY or branch != LEDGER_BRANCH:
            raise StoreError('isolated_ledger_branch_required')
        if not isinstance(trial_id, str) or not TRIAL.fullmatch(trial_id):
            raise StoreError('invalid_trial_id')
        self.repo, self.branch, self.trial_id = repo, branch, trial_id
        self.token, self.api = token, api
        self.budget = budget or Budget()
        self.journal_path = f'trials/{trial_id}/ledger.json'
        self.control_path = f'trials/{trial_id}/control.json'
        self.ref_read = 'git/ref/heads/' + branch
        self.ref_write = 'git/refs/heads/' + branch
        self.critical = False

    def _transport(self, method, path, payload):
        if not self.token:
            raise StoreError('github_token_required')
        url = 'https://api.github.com/repos/' + self.repo + '/' + path
        headers = {'Authorization': 'Bearer ' + self.token,
                   'Accept': 'application/vnd.github+json',
                   'X-GitHub-Api-Version': '2022-11-28',
                   'Content-Type': 'application/json',
                   'User-Agent': 'isegye-isolated-batch-v2'}
        request = urllib.request.Request(url, data=canonical(payload) if payload is not None else None,
                                         headers=headers, method=method)
        # Git object/ref endpoints never need redirects. Never forward this token.
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, hdrs, newurl):
                return None
        try:
            with urllib.request.build_opener(NoRedirect).open(request, timeout=35) as response:
                self.budget.record_rate(response.headers)
                raw = response.read(MAX_BYTES * 2 + 1)
        except urllib.error.HTTPError as exc:
            self.budget.record_rate(exc.headers)
            if exc.code == 429:
                self.budget.blocked_until = max(self.budget.blocked_until, time.time() + 60)
            raise StoreError('github_http_error', exc.code) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise StoreError('github_transport_unknown') from None
        if len(raw) > MAX_BYTES * 2:
            raise StoreError('github_response_too_large')
        # Git blobs use base64, so the API envelope can exceed the document bound.
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            raise StoreError('invalid_github_json') from None
        if not isinstance(value, dict):
            raise StoreError('invalid_github_object')
        return value

    def _call(self, method, path, payload=None):
        allowed = (method == 'GET' and (path == self.ref_read or bool(re.fullmatch(
            r'git/(commits|trees|blobs)/[0-9a-f]{40}(?:\?recursive=1)?', path))))
        allowed |= method == 'POST' and path in ('git/blobs', 'git/trees', 'git/commits')
        allowed |= method == 'PATCH' and path == self.ref_write
        if not allowed:
            raise StoreError('storage_endpoint_not_allowed')
        if method == 'PATCH' and (not isinstance(payload, dict) or payload.get('force') is not False
                                  or set(payload) != {'sha', 'force'}):
            raise StoreError('non_force_update_required')
        self.budget.take('read' if method == 'GET' else 'write', critical=self.critical)
        result = self.api(method, path, payload) if self.api else self._transport(method, path, payload)
        if not isinstance(result, dict):
            raise StoreError('invalid_github_object')
        return result

    @staticmethod
    def _sha(value):
        if not isinstance(value, str) or not SHA.fullmatch(value):
            raise StoreError('invalid_git_sha')
        return value

    def _head(self):
        result = self._call('GET', self.ref_read)
        if result.get('ref') != 'refs/heads/' + self.branch or result.get('object', {}).get('type') != 'commit':
            raise StoreError('ledger_ref_mismatch')
        return self._sha(result['object']['sha'])

    def _commit(self, revision):
        revision = self._sha(revision)
        result = self._call('GET', 'git/commits/' + revision)
        if result.get('sha') != revision:
            raise StoreError('ledger_commit_mismatch')
        self._sha(result.get('tree', {}).get('sha'))
        return result

    def _blob_at(self, revision, path):
        commit = self._commit(revision)
        tree_sha = commit['tree']['sha']
        tree = self._call('GET', 'git/trees/' + tree_sha + '?recursive=1')
        if tree.get('sha') != tree_sha or tree.get('truncated') is not False:
            raise StoreError('ledger_tree_incomplete')
        entries = [x for x in tree.get('tree', []) if x.get('path') == path]
        if len(entries) != 1:
            raise StoreError('ledger_path_missing_or_ambiguous')
        entry = entries[0]
        if entry.get('type') != 'blob' or entry.get('mode') != '100644':
            raise StoreError('ledger_path_not_regular_file')
        blob_sha = self._sha(entry.get('sha'))
        value = self._call('GET', 'git/blobs/' + blob_sha)
        if value.get('sha') != blob_sha or value.get('encoding') != 'base64':
            raise StoreError('ledger_blob_mismatch')
        try:
            content = ''.join(value['content'].split())
            raw = base64.b64decode(content, validate=True)
        except (KeyError, ValueError, TypeError):
            raise StoreError('invalid_ledger_encoding') from None
        if len(raw) > MAX_BYTES or type(value.get('size')) is not int or value['size'] != len(raw):
            raise StoreError('ledger_blob_size_mismatch')
        computed = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
        if computed != blob_sha:
            raise StoreError('ledger_blob_hash_mismatch')
        return raw

    def load_json(self, path):
        if path not in (self.journal_path, self.control_path):
            raise StoreError('storage_path_not_allowed')
        revision = self._head()
        return parse(self._blob_at(revision, path)), revision

    def _verify_candidate(self, candidate, path, expected_bytes):
        current = self._head()
        probe = current
        # At most four intervening commits; beyond that preserve uncertainty.
        for depth in range(5):
            if probe == candidate:
                if self._blob_at(candidate, path) != expected_bytes:
                    raise StoreError('ledger_readback_mismatch')
                return candidate
            if depth == 4:
                break
            parents = self._commit(probe).get('parents', [])
            if len(parents) != 1:
                break
            probe = self._sha(parents[0].get('sha'))
        raise DeliveryUnknown('ledger_acknowledgement_unresolved')

    def compare_and_swap_json(self, path, document, expected_revision):
        if path != self.journal_path:
            raise StoreError('storage_write_path_not_allowed')
        expected_revision = self._sha(expected_revision)
        raw = canonical(document)
        if self._head() != expected_revision:
            raise StoreConflict('ledger_revision_conflict')
        base = self._commit(expected_revision)
        blob = self._call('POST', 'git/blobs', {'content': base64.b64encode(raw).decode(), 'encoding': 'base64'})
        blob_sha = self._sha(blob.get('sha'))
        expected_blob = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
        if blob_sha != expected_blob:
            raise StoreError('created_blob_hash_mismatch')
        tree = self._call('POST', 'git/trees', {'base_tree': base['tree']['sha'],
            'tree': [{'path': path, 'mode': '100644', 'type': 'blob', 'sha': blob_sha}]})
        tree_sha = self._sha(tree.get('sha'))
        commit = self._call('POST', 'git/commits', {
            'message': 'Record isolated batch V2 journal', 'tree': tree_sha, 'parents': [expected_revision]})
        candidate = self._sha(commit.get('sha'))
        if commit.get('tree', {}).get('sha') != tree_sha or [p.get('sha') for p in commit.get('parents', [])] != [expected_revision]:
            raise StoreError('candidate_commit_mismatch')
        if self._head() != expected_revision:
            raise StoreConflict('ledger_revision_conflict')
        try:
            result = self._call('PATCH', self.ref_write, {'sha': candidate, 'force': False})
            if result.get('object', {}).get('sha') != candidate:
                raise DeliveryUnknown('ledger_update_response_mismatch')
        except StoreError as exc:
            # Even a 409/422 may be a lost response followed by another writer.
            try:
                return self._verify_candidate(candidate, path, raw)
            except DeliveryUnknown:
                if exc.status in (409, 422):
                    raise StoreConflict('ledger_revision_conflict') from None
                raise DeliveryUnknown('ledger_acknowledgement_unresolved') from None
            except StoreError:
                raise DeliveryUnknown('ledger_acknowledgement_unresolved') from None
        return self._verify_candidate(candidate, path, raw)
