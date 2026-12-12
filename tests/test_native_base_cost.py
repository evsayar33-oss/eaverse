from datetime import UTC, timedelta
import json
import unittest
from unittest.mock import patch

import pandas as pd

from eaverse import coverage, data, engine, native_base_cost as lane, research
from test_research import market_frame


class NativeBaselineTests(unittest.TestCase):
    def setUp(self):
        self.bars=market_frame(800)
        self.market=data.MARKETS[0]
        self.asset="CRYPTO:BTC-USD"
        self.origin=self.bars.iloc[:740]
        self.now=self.origin.index[-1].to_pydatetime().replace(tzinfo=UTC)
        self.db=engine.connect(":memory:")
        self.addCleanup(self.db.close)

    def test_exact_fees_apply_on_both_sides(self):
        bars=self.bars.iloc[:40].copy()
        bars["open"]=bars["close"]=100.
        bars["high"]=101.
        bars["low"]=99.
        weights=pd.Series(1.,index=bars.index)
        one=lane.measure(bars,weights,2,len(bars),100)
        two=lane.measure(bars,weights,2,len(bars),100,True)
        self.assertAlmostEqual(one["net"],.99**2-1)
        self.assertAlmostEqual(two["net"],.98**2-1)
        self.assertEqual(one["net"],one["benchmark_net"])
        self.assertFalse(one["beats_control"])

    def _seed(self):
        spec=coverage.plan("1d","single",0)
        rule=research.digest([coverage.VERSION,spec])
        snapshot=data.fingerprint(self.origin)
        discovered={"metrics":{"net":-.01},"superlab_receipt":{"paper_approved":False}}
        self.db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
           (coverage.VERSION,self.asset,rule,"coverage:1d:single",research.canonical(spec),self.market.source,
            snapshot,str(self.origin.index[-1].date()),"local",research.canonical(coverage.POLICY),
            research.canonical(discovered),'{"metrics":{"net":-0.01}}'))
        self.assertEqual(lane.seed(self.db,0,{self.asset:self.market},{self.asset:self.origin},self.now),1)
        return self.db.execute("SELECT * FROM native_base_cost").fetchone()

    def test_scope_keeps_other_frozen_adapters_out(self):
        spec=coverage.plan("1d","single",0)
        self.assertTrue(lane.supported(spec))
        self.assertFalse(lane.supported({**spec,"frame":"1w"}))
        self.assertFalse(lane.supported({**spec,"direction":"short"}))
        self.assertFalse(lane.supported({**spec,"lane":"macro","event":["CPI","only"]}))

    def test_negative_2x_does_not_veto_a_qualified_1x_review(self):
        row=self._seed()
        one={"net":.12,"benchmark_net":.07,"beats_control":True}
        two={"net":-.01,"benchmark_net":.07,"beats_control":False}
        with patch.object(lane.native,"evaluate",return_value=({},self.origin,{"reason":None},())), patch.object(
            lane,"measure",side_effect=[one,one,two,two]
        ):
            self.assertEqual(lane.review(self.db,row,self.origin,self.market,self.now),"queued_capacity")
        result=json.loads(self.db.execute("SELECT result FROM native_base_cost").fetchone()[0])
        self.assertTrue(result["historical_1x"][0]["beats_control"])
        self.assertFalse(result["historical_2x"][0]["beats_control"])
        self.assertFalse(result["trade_authorized"])

    def test_freeze_and_first_seen_market_clock_never_backfill(self):
        row=self._seed()
        lane.update(self.db,row,"queued_capacity",{"unit_fixture":True})
        row=self.db.execute("SELECT * FROM native_base_cost").fetchone()
        self.assertEqual(lane.activate(self.db,row,self.origin,self.market,self.now),lane.ACTIVE[0])
        row=self.db.execute("SELECT * FROM native_base_cost").fetchone()
        self.assertEqual(lane.advance(self.db,row,self.origin,self.market,self.now),lane.ACTIVE[0])
        self.assertEqual(lane.advance(self.db,row,self.bars.iloc[:741],self.market,self.now+timedelta(days=2)),"observing")
        prior=dict(self.db.execute("SELECT * FROM native_base_cost_marks").fetchone())
        self.assertEqual(json.loads(prior["candle"])["open"],self.bars.open.iloc[740])
        row=self.db.execute("SELECT * FROM native_base_cost").fetchone()
        self.assertEqual(lane.advance(self.db,row,self.bars.iloc[:743],self.market,self.now+timedelta(days=4)),
                         "integrity_hold")
        self.assertEqual([dict(r) for r in self.db.execute("SELECT * FROM native_base_cost_marks")],[prior])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM paper").fetchone()[0],0)
