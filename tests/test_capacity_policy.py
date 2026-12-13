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

    def test_automatic_minimum_never_overrides_explicit_ceiling(self):
        with self.db() as db:
            settings={"budget":48,"event_budget":12,"assets_per_market":50}
            for i in range(3):
                capacity_policy.record(db,str(i),800,{"US":{"scheduled":50,"screened":20}},30,5,settings)
            result=capacity_policy.choose(db,3,0,1)
            self.assertEqual((result["budget"],result["event_budget"],result["assets_per_market"]),(3,0,1))

    def test_forward_backlog_and_provider_failures_do_not_shrink_fast_screening(self):
        with self.db() as db:
            settings={"budget":48,"event_budget":12,"assets_per_market":50}
            for i in range(3):
                capacity_policy.record(db,str(i),1800,{"US":{"scheduled":50,"screened":20}},0,5,
                                       settings,screen_seconds=300)
            result=capacity_policy.choose(db,96,18,72)
            self.assertEqual(result["mode"],"increase")
            self.assertEqual(result["median_completion_ratio"],1.)
            self.assertEqual(result["median_elapsed_seconds"],300.)

    def test_existing_total_cycle_measurements_are_preserved_not_misused(self):
        with self.db() as db:
            db.execute("""CREATE TABLE run_capacity(stamp TEXT PRIMARY KEY,elapsed_seconds REAL,
                scheduled INTEGER,screened INTEGER,deferred INTEGER,new_trials INTEGER,
                budget INTEGER,event_budget INTEGER,assets_per_market INTEGER)""")
            for i in range(3):
                db.execute("INSERT INTO run_capacity VALUES (?,?,?,?,?,?,?,?,?)",
                           (str(i),2600,50,50,0,20,48,12,50))
            result=capacity_policy.choose(db,96,18,72)
            self.assertEqual(result["mode"],"warmup")
            self.assertEqual(db.execute("SELECT count(*) FROM run_capacity").fetchone()[0],3)

    def test_recent_pressure_not_hidden_by_quiet_median(self):
        with self.db() as db:
            settings={"budget":48,"event_budget":12,"assets_per_market":50}
            for i in range(5):
                pressure=i>=3
                capacity_policy.record(db,str(i),850 if pressure else 300,
                    {"US":{"scheduled":50,"screened":20 if pressure else 50}},
                    30 if pressure else 0,5,settings)
            result=capacity_policy.choose(db,96,18,72)
            self.assertEqual(result["mode"],"backoff")
            self.assertEqual(result["capacity_reason"],"recent_pressure")
            self.assertEqual(result["median_elapsed_seconds"],300.)

    def test_zero_work_is_not_capacity_headroom(self):
        with self.db() as db:
            settings={"budget":48,"event_budget":12,"assets_per_market":50}
            for i in range(3):
                capacity_policy.record(db,str(i),1,{"US":{"scheduled":0}},0,0,settings)
            result=capacity_policy.choose(db,96,18,72)
            self.assertEqual(result["mode"],"warmup")
            self.assertEqual(result["samples"],0)
