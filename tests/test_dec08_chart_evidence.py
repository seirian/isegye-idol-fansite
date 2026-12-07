import copy
import unittest
from scripts import dec08_chart_evidence as e

class Replay(unittest.TestCase):
    def setUp(self):
        self.r={'id':1,'run_attempt':2,'created_at':'2026-12-07T14:01:00Z'}
        self.chart={'source':e.SOURCES['melon_top100'],'sourceAt':'2026-12-07T14:00:00Z','responseSha256':'a'*64,'rows':[[str(i),i] for i in range(1,101)]}
        self.d={'repository':e.REPO,'workflow':'melon-chart-capture.yml','runId':1,'runAttempt':2,'checkedAt':'2026-12-07T14:05:02Z','charts':{'melon_top100':self.chart}}
    def test_partial_is_preserved(self):
        x=e.observe(self.d,self.r);self.assertEqual(set(x['charts']),{'melon_top100'});self.assertEqual(x['charts']['melon_top100']['slot'],'2026-12-07T23:00:00+09:00')
    def test_duplicate_id_and_wrong_rank(self):
        for i,v in [(0,'2'),(1,2),(1,True)]:
            d=copy.deepcopy(self.d);d['charts']['melon_top100']['rows'][0][i]=v
            with self.assertRaises(ValueError):e.observe(d,self.r)
    def test_stale_future_source_and_bad_url(self):
        for key,val in [('sourceAt','2026-12-07T13:00:00Z'),('sourceAt','2026-12-07T15:00:00Z'),('source','https://example.com')]:
            d=copy.deepcopy(self.d);d['charts']['melon_top100'][key]=val
            with self.assertRaises(ValueError):e.observe(d,self.r)
    def test_wrong_attempt_and_after_cutoff(self):
        for key,val in [('runAttempt',1),('checkedAt','2026-12-07T15:10:01Z')]:
            with self.assertRaises(ValueError):e.observe({**self.d,key:val},self.r)
    def test_pause_no_credit(self):
        self.assertFalse(e.observe({**self.d,'charts':{},'status':'scheduled_night_pause'},self.r)['charts'])
