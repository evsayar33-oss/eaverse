import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

from eaverse import base_cost_forward as f, data, engine
from test_research import market_frame


class ForwardBaselineTests(unittest.TestCase):
    def setUp(self):
        self.bars = market_frame(800)
        self.market = data.MARKETS[0]
        self.asset = "CRYPTO:BTC-USD"
        self.spec = {"rules":[["sma",20]],"sizing":"full","confirmation":1,"vote":1}
        self.registration_bars = self.bars.iloc[:740]
        self.now = self.registration_bars.index[-1].to_pydatetime().replace(tzinfo=UTC)
        self.review = {"baseline_1x":{"validation":{"pass":True,"execution_audit":"matched"}},
                       "stress_2x_discovery_pass":False, "stress_2x_validation_pass":False}
        self.db = engine.connect(":memory:")
        self.addCleanup(self.db.close)

    def enroll(self):
        return f.register(self.db,self.asset,self.market,self.registration_bars,self.now,self.spec,"spec-id",self.review)

    def test_only_new_observed_market_sessions_count(self):
        self.assertEqual(self.enroll(),"registered_waiting_for_new_data")
        self.assertEqual(self.enroll(),"already_registered")
        self.assertEqual(f.advance(self.db,self.asset,self.market,self.registration_bars,self.now),"awaiting_first_market_bar")
        self.assertEqual(f.summary(self.db)["rows"][0]["result"],None)
        self.assertEqual(f.advance(self.db,self.asset,self.market,self.bars.iloc[:741],self.now+timedelta(days=2)),"observing")
        self.assertEqual(f.summary(self.db)["rows"][0]["result"]["observed_intervals"],0)
        self.assertEqual(f.advance(self.db,self.asset,self.market,self.bars.iloc[:742],self.now+timedelta(days=3)),"observing")
        record=f.summary(self.db)["rows"][0]["result"]
        self.assertEqual(record["observed_intervals"],1)
        self.assertFalse(record["trade_authorized"])
        self.assertIn("baseline_1x",record)
        self.assertIn("stress_2x",record)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM paper").fetchone()[0],0)

    def test_historical_gap_is_not_inserted_as_forward(self):
        self.enroll()
        self.assertEqual(f.advance(self.db,self.asset,self.market,self.bars.iloc[:743],self.now+timedelta(days=4)),"integrity_hold")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM base_cost_shadow_mark").fetchone()[0],0)

    def test_missing_independent_execution_audit_cannot_enroll(self):
        self.review["baseline_1x"]["validation"]["execution_audit"] = "mismatch"
        self.assertEqual(self.enroll(),"not_eligible")
        self.assertEqual(f.summary(self.db)["enrolled"],0)

    def test_provider_revision_cannot_enroll_as_new_observation(self):
        self.enroll()
        changed=self.bars.iloc[:741].copy()
        changed.iloc[-5,0] *= 1.01
        self.assertEqual(f.advance(self.db,self.asset,self.market,changed,self.now+timedelta(days=2)),"integrity_hold")
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM base_cost_shadow_mark").fetchone()[0],0)

    def test_capacity_queue_freezes_origin_but_sets_a_new_start_on_activation(self):
        for suffix in ("BTC-USD","ETH-USD"):
            self.assertEqual(f.register(self.db,"CRYPTO:"+suffix,self.market,self.registration_bars,self.now,
                             self.spec,"rule-id",self.review),"registered_waiting_for_new_data")
        self.asset = "CRYPTO:SOL-USD"
        self.assertEqual(self.enroll(),f.QUEUE)
        self.assertEqual(f.summary(self.db)["queued"],1)
        self.db.execute("UPDATE base_cost_shadow SET status='integrity_hold' WHERE asset='CRYPTO:ETH-USD'")
        actual = self.now+timedelta(days=4)
        self.assertEqual(f.advance(self.db,self.asset,self.market,self.bars.iloc[:743],actual),f.ACTIVE[0])
        row=self.db.execute("SELECT start,cutoff,registered FROM base_cost_shadow WHERE asset=?",(self.asset,)).fetchone()
        self.assertEqual(row["start"],(actual.date()+timedelta(days=1)).isoformat())
        self.assertEqual(row["registered"],self.now.isoformat())
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM base_cost_shadow_mark").fetchone()[0],0)
