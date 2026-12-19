"""Preserve the prior PR's real runtime fence regression checks (no SFTP)."""
from pathlib import Path
from types import SimpleNamespace
import stat
import sys
import unittest
from unittest.mock import Mock, patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import album_runtime as runtime
import production_lock as locks

SHA='a'*40


class RuntimeFence(unittest.TestCase):
    def setUp(self):
        self.remote=Mock()
        self.remote.info.side_effect=lambda p: None if p==locks.RECOVERY_LOCK else SimpleNamespace(
            st_mode=stat.S_IFDIR|0o700 if p==locks.LOCK else stat.S_IFREG|0o600)
        self.owner={'ref':'local','repository':locks.REPO,'runId':None,'runAttempt':None,
                    'workflowRef':'local','commit':SHA,'purpose':'local_album_history_repair'}
        self.fence=locks.HeldLock(locks.LOCK,self.owner,locks.encoded(self.owner))
        import inour_sftp as d
        def read(path):
            if path==d.ROOT+'/.isegye-owner':return d.OWNER
            if path==locks.LOCK+'/'+locks.OWNER_NAME:return self.fence.raw
            if path==d.ROOT+'/.htaccess':return b'router'
            return b'{"dailyAlbums":{"schemaVersion":1,"catalogTrackIds":["x"]}}'
        self.remote.read.side_effect=read
        self.enterContext(patch.object(runtime.routing,'release_of',return_value=('rfixture',True)))
        self.enterContext(patch('album_releases.load_catalog',return_value={'songs':[{'id':'x'}]}))

    def test_normal_actions_path_still_refuses_production_lock(self):
        with self.assertRaises(runtime.d.Stop):runtime.active(self.remote)

    def test_exact_owned_local_fence_allows_only_scoped_active_check(self):
        self.assertEqual(runtime.active(self.remote,production_fence=self.fence)[1],'rfixture')

    def test_foreign_changed_or_released_fence_refused(self):
        self.fence.released=True
        with self.assertRaises(runtime.d.Stop):runtime.active(self.remote,production_fence=self.fence)
        self.fence.released=False
        self.fence.owner['purpose']='other'
        with self.assertRaises(runtime.d.Stop):runtime.active(self.remote,production_fence=self.fence)

    def test_bad_marker_mode_refused(self):
        original=self.remote.info.side_effect
        self.remote.info.side_effect=lambda p: SimpleNamespace(st_mode=stat.S_IFREG|0o644) if p==locks.LOCK+'/'+locks.OWNER_NAME else original(p)
        with self.assertRaises(runtime.d.Stop):runtime.active(self.remote,production_fence=self.fence)


if __name__=='__main__':unittest.main()
