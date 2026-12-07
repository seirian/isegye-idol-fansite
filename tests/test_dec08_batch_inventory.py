import datetime as dt
import unittest
from scripts import dec08_batch_inventory as inv

T = dt.datetime(2026, 12, 7, 15, tzinfo=inv.UTC)

def row(i=1, updated=T):
    r = dict.fromkeys(inv.FIELDS)
    r.update(id=i, created_at=inv.stamp(T), updated_at=inv.stamp(updated), status='completed', conclusion='success')
    return r

class Inventory(unittest.TestCase):
    def run_rows(self, data):
        return inv.collect(lambda w,p:data, T, T)
    def test_empty(self):
        self.assertEqual(self.run_rows(dict(total_count=0,workflow_runs=[])), [])
    def test_actual(self):
        self.assertEqual(self.run_rows(dict(total_count=1,workflow_runs=[row()]))[0]['cutoff_conclusion'],'success')
    def test_future(self):
        self.assertEqual(self.run_rows(dict(total_count=1,workflow_runs=[row(updated=T+dt.timedelta(seconds=1))]))[0]['cutoff_conclusion'],'unknown_updated_after_cutoff')
    def test_partial_duplicate_out_of_range_and_limit(self):
        cases=[(2,[row()]),(2,[row(),row()]),(1,[{**row(),'created_at':inv.stamp(T-dt.timedelta(seconds=1))}]),(1000,[])]
        for n,rows in cases:
            with self.subTest(n=n), self.assertRaises(ValueError):
                self.run_rows(dict(total_count=n,workflow_runs=rows))
    def test_multiple_pages(self):
        rows=[row(i) for i in range(101)]
        self.assertEqual(len(inv.collect(lambda w,p:dict(total_count=101, workflow_runs=rows[(p-1)*100:p*100]),T,T)),101)
    def test_day_boundary(self):
        windows=[]
        def read(w,p):
            windows.append(w); return dict(total_count=0,workflow_runs=[])
        inv.collect(read,T,T+dt.timedelta(days=1)); self.assertEqual(windows,[inv.stamp(T)+'..'+inv.stamp(T+dt.timedelta(days=1,seconds=-1)), inv.stamp(T+dt.timedelta(days=1))+'..'+inv.stamp(T+dt.timedelta(days=1))])
