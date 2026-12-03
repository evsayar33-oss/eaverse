import sqlite3
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from eaverse import coverage_forward, coverage_sources


class CoverageSourceGapTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.addCleanup(self.db.close)
        self.now = datetime(2026, 12, 3, 10, tzinfo=UTC)
        self.asset = "US:AMDL"

    def test_missing_source_registers_bounded_wait_not_result(self):
        report = coverage_sources.sync(self.db, {self.asset}, [], self.now)
        self.assertEqual(report, {"recorded_outages_this_run": 1,
                                 "seeded_waiting_ranks_this_run": 2,
                                 "assets_waiting_on_source": 1})
        rows = self.db.execute("""SELECT frame,status,epoch,state,checked
            FROM independent_forward_trials ORDER BY frame""").fetchall()
        self.assertEqual([tuple(x) for x in rows],
                         [("1d", "waiting_source", 0, None, self.now.isoformat()),
                          ("1w", "waiting_source", 0, None, self.now.isoformat())])
        later = self.now + timedelta(hours=5)
        report = coverage_sources.sync(self.db, {self.asset}, [], later)
        self.assertEqual(report["seeded_waiting_ranks_this_run"], 0)
        self.assertEqual(tuple(self.db.execute("SELECT first_missing,last_missing FROM independent_forward_source_gap").fetchone()),
                         (self.now.isoformat(), later.isoformat()))
        self.assertEqual(coverage_forward.summary(self.db)["sealed_epochs"], 0)

    def test_active_frozen_trial_survives_outage_and_source_recovery(self):
        coverage_sources.sync(self.db, {self.asset}, [], self.now)
        self.db.execute("""UPDATE independent_forward_trials
            SET status='active', state='frozen witness', checked=? WHERE frame='1d'""", (self.now.isoformat(),))
        before = tuple(self.db.execute("SELECT * FROM independent_forward_trials WHERE frame='1d'").fetchone())
        later = self.now + timedelta(days=1)
        self.assertEqual(coverage_sources.sync(self.db, {self.asset}, [], later)["assets_waiting_on_source"], 1)
        self.assertEqual(tuple(self.db.execute("SELECT * FROM independent_forward_trials WHERE frame='1d'").fetchone()), before)
        report = coverage_sources.sync(self.db, {self.asset}, {self.asset}, later)
        self.assertEqual(report["assets_waiting_on_source"], 0)
        self.assertEqual(report["recorded_outages_this_run"], 0)
        with patch.object(coverage_forward, "advance", return_value="active") as advance, \
             patch.object(coverage_forward, "register", return_value="active") as register:
            coverage_forward.run(self.db, {self.asset: object()}, {self.asset: object()}, {}, {}, later)
        self.assertTrue(any(tuple(call.args[1]) == before for call in advance.call_args_list))
        self.assertTrue(any(call.args[1]["status"] == "waiting_source" for call in register.call_args_list))
        self.assertEqual(coverage_forward.summary(self.db)["sealed_epochs"], 0)
