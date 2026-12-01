import base64
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from batch_v2_store import (Budget, DeliveryUnknown, GitLedgerStore, StoreConflict,
                            StoreError, canonical, parse)


class GitAPI:
    """Immutable Git-object fake with true sibling fast-forward rejection."""
    def __init__(self):
        self.objects = {}
        self.sequence = 0
        self.calls = []
        self.patch_mode = None
        self.path = 'trials/test-v2/ledger.json'
        self.control_path = 'trials/test-v2/control.json'
        ledger = self.blob(canonical({'head': 'initial', 'events': []}))
        control = self.blob(canonical({'paused': False}))
        tree = self.tree({self.path: ledger, self.control_path: control})
        self.head = self.commit(tree, [])

    def key(self, kind):
        self.sequence += 1
        return hashlib.sha1((kind + str(self.sequence)).encode()).hexdigest()

    def blob(self, raw):
        sha = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
        self.objects[sha] = {'sha': sha, 'encoding': 'base64', 'size': len(raw),
                             'content': base64.b64encode(raw).decode()}
        return sha

    def tree(self, entries):
        sha = self.key('tree')
        self.objects[sha] = {'sha': sha, 'truncated': False,
            'tree': [{'path': p, 'type': 'blob', 'mode': '100644', 'sha': s}
                     for p, s in sorted(entries.items())]}
        return sha

    def commit(self, tree, parents):
        sha = self.key('commit')
        self.objects[sha] = {'sha': sha, 'tree': {'sha': tree},
                             'parents': [{'sha': p} for p in parents]}
        return sha

    def foreign_append(self):
        previous = self.head
        existing = self.objects[self.objects[previous]['tree']['sha']]['tree']
        entries = {x['path']: x['sha'] for x in existing}
        entries[self.path] = self.blob(canonical({'head': 'other', 'events': [{'id': 2}]}))
        self.head = self.commit(self.tree(entries), [previous])

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, deepcopy(payload)))
        if method == 'GET':
            if path == 'git/ref/heads/batch-v2-trial-ledger':
                return {'ref': 'refs/heads/batch-v2-trial-ledger', 'object': {'sha': self.head, 'type': 'commit'}}
            return deepcopy(self.objects[path.rsplit('/', 1)[-1].split('?')[0]])
        if path == 'git/blobs':
            return {'sha': self.blob(base64.b64decode(payload['content']))}
        if path == 'git/trees':
            entries = {x['path']: x['sha'] for x in self.objects[payload['base_tree']]['tree']}
            entries.update({x['path']: x['sha'] for x in payload['tree']})
            return {'sha': self.tree(entries)}
        if path == 'git/commits':
            return deepcopy(self.objects[self.commit(payload['tree'], payload['parents'])])
        if method == 'PATCH':
            candidate = payload['sha']
            mode, self.patch_mode = self.patch_mode, None
            if mode == 'race':
                self.foreign_append()
            if mode == 'timeout_before':
                raise StoreError('github_transport_unknown')
            if self.objects[candidate]['parents'] != [{'sha': self.head}]:
                raise StoreError('github_http_error', 422)
            self.head = candidate
            if mode == 'timeout_after':
                raise StoreError('github_transport_unknown')
            if mode == 'timeout_after_descendant':
                self.foreign_append()
                raise StoreError('github_transport_unknown')
            return {'object': {'sha': candidate}}
        raise AssertionError('unexpected transport')


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.api = GitAPI()
        self.store = GitLedgerStore(trial_id='test-v2', api=self.api)
        self.path = self.api.path

    def test_atomic_commit_roundtrip_and_fixed_write_scope(self):
        before, revision = self.store.load_json(self.path)
        after = {**before, 'head': 'next', 'events': [{'id': 1}]}
        new_revision = self.store.compare_and_swap_json(self.path, after, revision)
        actual, reread_revision = self.store.load_json(self.path)
        self.assertEqual((after, new_revision), (actual, reread_revision))
        mutations = [(m, p, b) for m, p, b in self.api.calls if m != 'GET']
        self.assertEqual(['git/blobs', 'git/trees', 'git/commits',
                          'git/refs/heads/batch-v2-trial-ledger'], [p for _, p, _ in mutations])
        self.assertEqual([revision], mutations[2][2]['parents'])
        self.assertIs(mutations[-1][2]['force'], False)
        self.assertLessEqual(self.store.budget.calls, 20)

    def test_racing_sibling_does_not_overwrite_other_receipt(self):
        _, revision = self.store.load_json(self.path)
        self.api.patch_mode = 'race'
        with self.assertRaises(StoreConflict):
            self.store.compare_and_swap_json(self.path, {'head': 'ours'}, revision)
        document, _ = self.store.load_json(self.path)
        self.assertEqual('other', document['head'])
        self.assertEqual(1, sum(m == 'PATCH' for m, _, _ in self.api.calls))

    def test_timeout_after_commit_is_resolved_without_second_patch(self):
        _, revision = self.store.load_json(self.path)
        self.api.patch_mode = 'timeout_after'
        resolved = self.store.compare_and_swap_json(self.path, {'head': 'ours'}, revision)
        self.assertEqual(self.api.head, resolved)
        self.assertEqual(1, sum(m == 'PATCH' for m, _, _ in self.api.calls))

    def test_timeout_before_commit_remains_unknown(self):
        _, revision = self.store.load_json(self.path)
        self.api.patch_mode = 'timeout_before'
        with self.assertRaises(DeliveryUnknown):
            self.store.compare_and_swap_json(self.path, {'head': 'ours'}, revision)
        self.assertEqual(revision, self.api.head)

    def test_verified_ancestor_can_resolve_lost_ack(self):
        _, revision = self.store.load_json(self.path)
        self.api.patch_mode = 'timeout_after_descendant'
        resolved = self.store.compare_and_swap_json(self.path, {'head': 'ours'}, revision)
        self.assertNotEqual(resolved, self.api.head)
        self.assertEqual([{'sha': resolved}], self.api.objects[self.api.head]['parents'])

    def test_stale_revision_performs_no_mutations(self):
        _, revision = self.store.load_json(self.path)
        self.api.foreign_append()
        with self.assertRaises(StoreConflict):
            self.store.compare_and_swap_json(self.path, {'head': 'ours'}, revision)
        self.assertFalse(any(m != 'GET' for m, _, _ in self.api.calls))

    def test_control_is_readable_but_never_worker_writable(self):
        control, revision = self.store.load_json(self.api.control_path)
        self.assertEqual({'paused': False}, control)
        with self.assertRaises(StoreError):
            self.store.compare_and_swap_json(self.api.control_path, {'paused': True}, revision)

    def test_branch_paths_endpoints_and_force_are_rejected_before_transport(self):
        with self.assertRaises(StoreError):
            GitLedgerStore(branch='main', trial_id='test-v2', api=self.api)
        for path in ('trials/other/ledger.json', '../main', '.github/workflows/production.yml'):
            with self.assertRaises(StoreError):
                self.store.load_json(path)
        for method, path, body in [('POST', 'actions/workflows/production.yml/dispatches', {}),
                                   ('PATCH', 'git/refs/heads/main', {}),
                                   ('PATCH', self.store.ref_write, {'sha': 'a'*40, 'force': True})]:
            with self.assertRaises(StoreError):
                self.store._call(method, path, body)
        self.assertEqual([], self.api.calls)

    def test_truncated_tree_and_wrong_blob_bytes_are_not_evidence(self):
        commit = self.api.objects[self.api.head]
        tree = self.api.objects[commit['tree']['sha']]
        tree['truncated'] = True
        with self.assertRaisesRegex(StoreError, 'tree_incomplete'):
            self.store.load_json(self.path)
        tree['truncated'] = False
        blob = self.api.objects[next(x['sha'] for x in tree['tree'] if x['path'] == self.path)]
        raw = b'{"corruption":true}'
        blob.update(content=base64.b64encode(raw).decode(), size=len(raw))
        with self.assertRaisesRegex(StoreError, 'hash_mismatch'):
            self.store.load_json(self.path)

    def test_duplicate_keys_and_nonfinite_json_fail(self):
        for raw in (b'{"a":1,"a":2}', b'{"a":NaN}', b'[]'):
            with self.assertRaises(StoreError):
                parse(raw)

    def test_shared_budget_reserves_receipt_calls_and_survives_phases(self):
        budget = Budget(max_calls=40, reserve=8)
        for _ in range(32):
            budget.take('read')
        with self.assertRaisesRegex(StoreError, 'budget_exhausted'):
            budget.take('read')
        restored = Budget(max_calls=40, reserve=8, snapshot=budget.snapshot())
        for _ in range(8):
            restored.take('write', critical=True)
        with self.assertRaises(StoreError):
            restored.take('write', critical=True)
        self.assertEqual(40, restored.calls)

    def test_explicit_throttle_blocks_even_reserved_network_calls(self):
        self.store.budget.record_rate({'retry-after': '120'})
        with self.assertRaisesRegex(StoreError, 'throttle_active'):
            self.store.load_json(self.path)
        self.store.critical = True
        with self.assertRaisesRegex(StoreError, 'throttle_active'):
            self.store.load_json(self.path)
        self.assertEqual([], self.api.calls)


if __name__ == '__main__':
    unittest.main()
