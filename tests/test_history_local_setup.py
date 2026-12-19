"""Pre-install source integrity and safe diagnostics; no hosting/network access."""
from pathlib import Path
from types import SimpleNamespace
import importlib.util
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('history_setup_under_test', ROOT/'scripts/album_history_local.py')
local = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local)
COMMIT = 'a'*40

class SourceIdentityStartup(unittest.TestCase):
    """Exercise the pre-install path, not just the mocked transaction path."""
    @staticmethod
    def blob(raw):
        import hashlib
        return hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest()

    def test_large_catalog_streamed_without_relaxing_report_limit(self):
        raw = b'x' * 9_838_365  # exact size of the catalog that blocked Windows setup
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'videos.json'; path.write_bytes(raw)
            with self.assertRaisesRegex(local.Stop, 'LOCAL_FILE_INVALID'):
                local.read_bytes(path, 8_000_000, allow_empty=True)
            with patch.object(Path, 'read_bytes', side_effect=AssertionError('must stream source')):
                local.verify_source_blob(path, self.blob(raw), len(raw))
            self.assertEqual(local.MAX_REPORT, 100_000)
            with self.assertRaisesRegex(local.Stop, 'LOCAL_FILE_INVALID'):
                local.read_bytes(path)

    def test_empty_source_remains_verifiable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'empty.py';path.write_bytes(b'')
            local.verify_source_blob(path,self.blob(b''),0)

    def test_same_size_modified_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'source.py';path.write_bytes(b'wrong')
            with self.assertRaisesRegex(local.Stop,'LOCAL_SOURCE_BYTES_DIFFER'):
                local.verify_source_blob(path,self.blob(b'right'),5)

    def test_truncated_and_enlarged_sources_are_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'source.py'
            for raw in (b'ab',b'abcd'):
                path.write_bytes(raw)
                with self.subTest(raw=raw),self.assertRaisesRegex(local.Stop,'SOURCE_SIZE_DIFFERS'):
                    local.verify_source_blob(path,self.blob(b'abc'),3)

    def test_invalid_metadata_never_opens_source(self):
        for sha,size in (('bad',0),('a'*40,-1),('a'*40,True),('a'*40,local.MAX_SOURCE_BLOB+1)):
            with self.subTest(sha=sha,size=size),patch.object(Path,'open') as opened:
                with self.assertRaisesRegex(local.Stop,'SOURCE_METADATA_INVALID'):
                    local.verify_source_blob(Path('never-opened'),sha,size)
                opened.assert_not_called()

    def test_source_link_is_still_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'source.py';path.write_bytes(b'a')
            with patch.object(Path,'is_symlink',return_value=True):
                with self.assertRaisesRegex(local.Stop,'LOCAL_LINK_REFUSED'):
                    local.verify_source_blob(path,self.blob(b'a'),1)

    def test_changed_file_metadata_during_read_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'source.py';path.write_bytes(b'abc');info=path.stat()
            changed=SimpleNamespace(st_dev=info.st_dev,st_ino=info.st_ino,
                                    st_size=info.st_size,st_mtime_ns=info.st_mtime_ns+1)
            with patch.object(local.os,'fstat',side_effect=[info,changed]):
                with self.assertRaisesRegex(local.Stop,'SOURCE_FILE_CHANGED'):
                    local.verify_source_blob(path,self.blob(b'abc'),3)

    def test_inventory_uses_exact_git_sizes_and_checks_all_required_sources(self):
        import os
        names=['scripts/album_history_local.py','scripts/album_history_repair.py',
               'scripts/album_runtime.py','scripts/production_lock.py',
               'catalog/album-history-repair-20261214.json','catalog/videos.json']
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);rows=[]
            for name in names:
                raw=b'x'*9_838_365 if name.endswith('videos.json') else b'fixture\n'
                path=root/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(raw)
                rows.append(f'100644 blob {self.blob(raw)} {len(raw):7d}\t{name}'.encode()+b'\0')
            with patch.object(local,'ROOT',root), \
                 patch.object(local,'os',SimpleNamespace(name='nt',getenv=lambda *a:'',fstat=os.fstat)), \
                 patch.object(local,'sys',SimpleNamespace(flags=SimpleNamespace(utf8_mode=1))), \
                 patch.object(local,'command',side_effect=[COMMIT,'']), \
                 patch.object(local,'command_bytes',return_value=b''.join(rows)) as command:
                local.local_identity(COMMIT)
                self.assertEqual(command.call_args.args[:3],('git','ls-tree','-rlz'))

    def test_dirty_checkout_is_not_accepted_by_streaming_fix(self):
        with patch.object(local,'os',SimpleNamespace(name='nt',getenv=lambda *a:'')), \
             patch.object(local,'sys',SimpleNamespace(flags=SimpleNamespace(utf8_mode=1))), \
             patch.object(local,'command',side_effect=[COMMIT,' M scripts/source.py']), \
             patch.object(local,'command_bytes') as inventory:
            with self.assertRaisesRegex(local.Stop,'CLEAN_CHECKOUT_REQUIRED'):
                local.local_identity(COMMIT)
            inventory.assert_not_called()

    def test_fixed_diagnostic_retains_known_code_only(self):
        result=local.diagnostic_fields(local.Stop('LOCAL_FILE_INVALID'))
        self.assertEqual(result,{'errorType':'Stop','errorCode':'LOCAL_FILE_INVALID'})
        for error in (ValueError('password=secret'),local.Stop('TOKEN_SECRET'),local.Stop({'secret':1})):
            self.assertEqual(local.diagnostic_fields(error)['errorCode'],'UNEXPECTED_LOCAL_ERROR')
            self.assertNotIn('secret',json.dumps(local.diagnostic_fields(error)))

    def test_setup_preflight_stop_exposes_stage_without_installing(self):
        import contextlib,io,runpy,sys
        output=io.StringIO()
        with patch.dict(sys.modules,{'album_history_local':local}), \
             patch.object(sys,'argv',['setup_history_local.py']), \
             patch.object(local,'command',return_value=COMMIT), \
             patch.object(local,'local_identity',side_effect=local.Stop('SOURCE_SIZE_DIFFERS')), \
             patch.object(local,'state_root') as state,patch('venv.create') as install, \
             contextlib.redirect_stdout(output),self.assertRaises(SystemExit) as ended:
            runpy.run_path(str(ROOT/'scripts/setup_history_local.py'),run_name='__main__')
        report=json.loads(output.getvalue())
        self.assertEqual(ended.exception.code,2)
        self.assertEqual(report['errorCode'],'SOURCE_SIZE_DIFFERS')
        self.assertEqual(report['stage'],'source_identity')
        self.assertFalse(report['hostingConnection']);self.assertFalse(report['remoteWrites'])
        state.assert_not_called();install.assert_not_called()

    def test_offline_preflight_stop_exposes_safe_code(self):
        import contextlib,io,runpy,sys
        output=io.StringIO()
        with patch.dict(sys.modules,{'album_history_local':local}), \
             patch.object(sys,'argv',['test_history_local_offline.py','--expected-head',COMMIT]), \
             patch.object(local,'local_identity',side_effect=local.Stop('LOCAL_SOURCE_BYTES_DIFFER')), \
             patch.object(local,'state_root') as state,contextlib.redirect_stdout(output), \
             self.assertRaises(SystemExit) as ended:
            runpy.run_path(str(ROOT/'scripts/test_history_local_offline.py'),run_name='__main__')
        report=json.loads(output.getvalue())
        self.assertEqual(ended.exception.code,2)
        self.assertEqual(report['errorCode'],'LOCAL_SOURCE_BYTES_DIFFER')
        self.assertFalse(report['remoteWrites']);state.assert_not_called()


if __name__ == '__main__':
    unittest.main()
