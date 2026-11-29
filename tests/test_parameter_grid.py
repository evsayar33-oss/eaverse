import itertools
import json
import unittest
from unittest.mock import patch
from eaverse import combination_research as c, parameter_grid as g, combination_debt as debt, data, engine, research
from test_research import market_frame


class ExactGrid(unittest.TestCase):
    def test_lazy_indexing_and_bijections(self):
        for n in range(2,20):
            self.assertEqual([g.pair_at(n,i) for i in range(n*(n-1)//2)],list(itertools.combinations(range(n),2)))
        counts=(2,4,1)
        expect=[(i,j) for j in range(max(counts)) for i,n in enumerate(counts) if j<n]
        self.assertEqual([g.interleave(counts,i) for i in range(sum(counts))],expect)

    def test_all_families_have_executable_first_and_last_settings(self):
        bars=market_frame(1000)
        for f in c.FRAMES:
            for name in g.FAMILIES:
                n=g.rule_count(name,f)
                self.assertGreater(n,0)
                for i in (0,n-1):
                    r=g.rule_at(name,f,i)
                    flag,valid=c.rule_signal(bars,r)
                    self.assertEqual(len(flag),len(bars))
                    self.assertEqual(len(valid),len(bars))
                    self.assertGreater(c.rule_warmup(r),0)

    def test_exact_lanes_unique_at_high_rank_and_valid_risk(self):
        for frame in c.FRAMES:
            for lane in (*g.TECH,*c.EXACT_EVENTS):
                count=c.total(frame,lane)
                positions=[*range(80), count-1]
                specs=[c.plan("A",frame,lane,p) for p in positions]
                self.assertEqual(len({research.canonical(s) for s in specs}),len(specs),(frame,lane))
                self.assertTrue(all(not s["risk"]["partial"] or s["risk"]["tp"] is not None for s in specs))
                if lane=="parameter_pair_same":
                    self.assertTrue(all(s["rules"][0]["family"]==s["rules"][1]["family"] and s["rules"][0]!=s["rules"][1] for s in specs))
                if lane=="parameter_pair_cross":
                    self.assertTrue(all(s["rules"][0]["family"]!=s["rules"][1]["family"] for s in specs))

    def test_parameter_blocked_ranks_are_recovered_without_reset(self):
        with engine.connect(":memory:") as db:
            lane="parameter_exact";m=data.MARKETS[0];bars=market_frame(800)
            db.execute(c.SCHEMA); db.execute(c.PENDING)
            with patch.object(c,"evaluate",return_value=("blocked_history","X")):
                c.run_lane(db,"A",m,bars,"1d",lane,{},{},"old")
                c.run_lane(db,"A",m,bars,"1d",lane,{},{},"old")
            args=("A","1d",lane,c.VERSION)
            self.assertEqual(debt.count(db,args),2)
            with patch.object(c,"evaluate",return_value=("evaluated","X")):
                c.run_lane(db,"A",m,bars,"1d",lane,{},{},"new")
            self.assertEqual(debt.count(db,args),1)
            self.assertEqual(c.cursor(db,"A","1d",lane),2)
            report=c.summary(db)[0]["exact_setting_lanes"][lane]
            self.assertEqual(report["visited"],"2")
            self.assertEqual(report["blocked"],1)

    def test_legacy_random_setting_ranks_use_original_pool(self):
        self.assertNotIn("parameter_exact",c.ORIGINAL_TECH_LANES)
        self.assertNotIn("event_parameter_exact",c.ORIGINAL_EVENT_LANES)
