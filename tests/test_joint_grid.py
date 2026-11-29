import itertools
import unittest
from eaverse import joint_grid as j, combination_research as c, combination_debt as debt, research, engine
from test_research import market_frame

class JointGrid(unittest.TestCase):
    def test_colex_complete_and_orderings(self):
        for n in range(1,9):
            for k in range(n+1):
                from math import comb
                self.assertEqual({j.subset(n,k,r) for r in range(comb(n,k))},set(itertools.combinations(range(n),k)))
        items=list(range(4))
        self.assertEqual([tuple(j.ordered(items,i)) for i in range(24)],list(itertools.permutations(items)))
    def test_every_layer_and_big_rank(self):
        for frame in c.FRAMES:
            for lane in (*j.TECH,*j.EVENT):
                n=c.total(frame,lane)
                specs=[c.plan("BTC",frame,lane,p) for p in [*range(16), n-1]]
                self.assertEqual(len({research.canonical(s) for s in specs}),len(specs))
                for s in specs:
                    self.assertTrue(s["rules"] or s["events"])
                    self.assertTrue(not s["risk"]["partial"] or s["risk"]["tp"] is not None)
                if lane.endswith("_deep"):self.assertGreater(n,10**40)
                # Representative actual signals and order mechanics are executable.
                target,valid=c.technical_target(market_frame(700),specs[1])
                self.assertEqual(len(target),len(valid))
                self.assertLessEqual(target.abs().max(),1.)
        self.assertEqual(len(c.plan("X","1d","joint_exact_technical_deep",c.total("1d","joint_exact_technical_deep")-1)["rules"]),55)
    def test_round_robin_layers(self):
        frame="1d";lane="joint_exact_event_small";e=len(c.event_parameter_catalog(frame));m=len(c.event_names(frame))
        rows=j.catalog(frame,lane,e,m)
        self.assertEqual([j.layer_at(frame,lane,e,m,r)[0] for r in range(len(rows))],list(rows))
        self.assertEqual([j.layer_at(frame,lane,e,m,r)[1] for r in range(len(rows))],[0]*len(rows))
    def test_long_rank_debt_is_lossless_and_sortable(self):
        ranks=[0,(10**40-1)*1024,10**40*1024,10**70*1024+7,10**71*1024]
        keys=[debt.chunk_key(x)[0] for x in ranks]
        self.assertEqual(sorted(keys),keys)
        self.assertEqual([debt.chunk_number(k)*1024+debt.chunk_key(x)[1] for k,x in zip(keys,ranks)],ranks)
        with engine.connect(":memory:") as db:
            debt.initialize(db);args=("BTC","1d","joint","v1")
            for x in ranks:debt.set_reason(db,args,x,"blocked_history")
            self.assertEqual(debt.count(db,args),len(ranks))
            for k,x in enumerate(ranks):
                self.assertEqual(debt.next_blocked(db,args,0 if k==0 else ranks[k-1]+1,ranks[-1]+1),x)
            debt.set_reason(db,args,ranks[-1],None)
            self.assertEqual(debt.count(db,args),len(ranks)-1)
