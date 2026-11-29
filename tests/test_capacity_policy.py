import sqlite3
import unittest
from eaverse import capacity_policy

class CapacityPolicyTests(unittest.TestCase):
    def db(self):
        db=sqlite3.connect(":memory:");db.row_factory=sqlite3.Row;return db
    def test_warmup_is_bounded(self):
        with self.db() as db:self.assertEqual(capacity_policy.choose(db,96,18,72)["budget"],48)
    def test_backoff_on_incomplete_runs(self):
        with self.db() as db:
            s={"budget":48,"event_budget":12,"assets_per_market":50}
            for i in range(3):capacity_policy.record(db,str(i),800,{"US":{"scheduled":50,"screened":20}},30,5,s)
            out=capacity_policy.choose(db,96,18,72);self.assertEqual(out["mode"],"backoff");self.assertLess(out["budget"],48)
    def test_growth_requires_headroom(self):
        with self.db() as db:
            s={"budget":48,"event_budget":12,"assets_per_market":50}
            for i in range(3):capacity_policy.record(db,str(i),300,{"US":{"scheduled":50,"screened":49}},1,20,s)
            out=capacity_policy.choose(db,96,18,72);self.assertEqual(out["mode"],"increase");self.assertGreater(out["budget"],48)
