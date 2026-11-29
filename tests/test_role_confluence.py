import json
import math
import random
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from eaverse import conditional_paper, confluence_research as c, coverage, data, engine, research


def frame(close, volume=None):
    close=np.asarray(close,dtype=float)
    op=np.r_[close[0],close[:-1]]
    return pd.DataFrame(dict(open=op,high=np.maximum(op,close)*1.001,low=np.minimum(op,close)*.999,
                             close=close,volume=np.ones(len(close))*100 if volume is None else volume),
                        index=pd.date_range("2016-01-01",periods=len(close)))


def random_bars(n=2000):
    rng=np.random.default_rng(53)
    return frame(100*np.exp(np.cumsum(rng.normal(.0005,.02,n))),rng.lognormal(5,.5,n))


class RoleConfluenceTests(unittest.TestCase):
    def test_requested_stack_confirmed_later_and_held_without_volume(self):
        n=155
        prices=np.r_[np.full(110,100.),np.linspace(110,140,35),np.linspace(90,70,10)]
        vol=np.full(n,100.);vol[112]=220
        bars=frame(prices,vol)
        spec=c.plan("CRYPTO:TEST","1d","foundation",0)
        self.assertEqual(spec["periods"],[9,21,50,100])
        self.assertEqual(spec["trigger_window"],3)
        _,target,valid=c.targets(bars,spec)
        self.assertTrue(valid.iloc[110])
        self.assertEqual(target.iloc[110:113].tolist(),[0.,0.,1.])
        self.assertEqual(target.iloc[113:145].min(),1.)
        self.assertEqual(target.iloc[-1],0.)

    def test_explicit_short_and_neutral_not_inverted(self):
        spec=c.plan("US:TEST","1d","foundation",2)
        self.assertEqual(spec["direction"],"long_short")
        prices=np.r_[np.full(110,100.),np.linspace(90,60,35),np.linspace(110,140,10)]
        vol=np.full(len(prices),100.);vol[112]=220
        _,target,_=c.targets(frame(prices,vol),spec)
        self.assertEqual(target.iloc[:110].abs().sum(),0)
        self.assertEqual(target.iloc[110:113].tolist(),[0.,0.,-1.])
        self.assertEqual(target.iloc[113:145].max(),-1.)
        # A flat market with high volume never becomes a false short.
        _,flat,_=c.targets(frame(np.full(155,100.),np.arange(155)+100),spec)
        self.assertEqual(flat.abs().sum(),0)

    def test_causal_higher_timeframe_and_strategy_prefix(self):
        bars=random_bars(1900)
        for f in ("1d","1w"):
            spec=c.plan("BIST:TEST",""+f,"foundation",12)
            self.assertEqual(spec["context"],"weighted")
            full,t,v=c.targets(bars,spec)
            prefix,p,pv=c.targets(bars.iloc[:1732],spec)
            pd.testing.assert_series_equal(t.loc[p.index],p)
            pd.testing.assert_series_equal(v.loc[pv.index],pv)
            sc=c.higher_score(bars,full,f)
            sp=c.higher_score(bars.iloc[:1732],prefix,f)
            pd.testing.assert_series_equal(sc.loc[sp.index],sp)

    def test_every_family_has_both_signals_and_finite_subsets(self):
        bars=random_bars(1000);rng=random.Random(25)
        names=set()
        for i in range(len(c.FAMILIES)):
            spec=c.plan("US:A","1d","single",i)
            rule=spec["rules"][0]
            names.add(rule["family"])
            for mode in ("state","cross","recovery"):
                r=c.confirmation_rule(rule["family"],rng,"1d",mode)
                bull,bear,valid=c.rule_pair(bars,r)
                self.assertTrue(bull.index.equals(bars.index))
                self.assertFalse((bull&~valid).any())
                self.assertFalse((bear&~valid).any())
        self.assertEqual(names,set(c.FAMILIES))
        pairs={tuple(r["family"] for r in c.plan("US:A","1d","pair",i)["rules"])
               for i in range(math.comb(len(c.FAMILIES),2))}
        self.assertEqual(len(pairs),math.comb(len(c.FAMILIES),2))
        higher=[c.higher_subset(i) for i in range(len(c.FAMILIES)-2)]
        self.assertEqual(set(map(len,higher)),set(range(3,len(c.FAMILIES)+1)))
        self.assertEqual(len(c.higher_subset(sum(c.higher_counts())-1))>=3,True)
        self.assertEqual(set(c.CURATED[4]),{"bank:"+n for n in c.bank.REQUESTED})
        for rank in (0,1,37,299,100000,100001):
            spec=c.plan("US:A","1d","settings",rank)
            self.assertEqual(spec,c.plan("US:A","1d","settings",rank))
            c.targets(bars,spec)

    def test_indicator_role_pairs_are_not_ema_dependent(self):
        bars=random_bars(2000)
        keys=[]
        for rank in range(len(c.ROLE_PAIRS)):
            spec=c.plan("CRYPTO:TEST","1d","indicator_roles",rank)
            self.assertIsNone(spec["periods"])
            keys.append((spec["trend_rule"]["family"],spec["trigger_rule"]["family"]))
        self.assertEqual(len(set(keys)),len(c.ROLE_PAIRS))
        self.assertEqual(keys[0],("bank:supertrend","bank:wavetrend"))
        for rank in (0,1,2,3,4,5,len(c.ROLE_PAIRS)*2,c.total("indicator_roles")-1):
            spec=c.plan("CRYPTO:TEST","1d","indicator_roles",rank)
            full,t,v=c.targets(bars,spec)
            _,p,pv=c.targets(bars.iloc[:1700],spec)
            pd.testing.assert_series_equal(t.loc[p.index],p)
            pd.testing.assert_series_equal(v.loc[pv.index],pv)
            self.assertTrue(set(t.unique()).issubset({-1.,0.,1.}))
        with engine.connect(":memory:") as db:
            spec=c.plan("CRYPTO:TEST","1d","indicator_roles",0)
            status,ident=c.evaluate(db,"CRYPTO:TEST",data.MARKETS[0],bars,spec,"indicator_roles")
            self.assertEqual(status,"evaluated")
            original=dict(db.execute("SELECT * FROM attempts WHERE id=?",(ident,)).fetchone())
            self.assertEqual(conditional_paper.verify_record(original),spec)

    def test_multi_frame_grid_includes_all_ordered_pairs_and_is_causal(self):
        bars=random_bars(2600)
        pairs=set()
        for rank in range(len(c.FAMILIES)**2):
            spec=c.plan("CRYPTO:TEST","1d","multi_frame",rank)
            pairs.add((spec["higher_rule"]["family"],spec["rules"][0]["family"]))
        self.assertEqual(len(pairs),len(c.FAMILIES)**2)
        for frame_name in ("1d","1w"):
            for rank in (0,len(c.FAMILIES)+1,2*len(c.FAMILIES)+5):
                spec=c.plan("CRYPTO:TEST",frame_name,"multi_frame",rank)
                self.assertIn(spec["higher_frame"],("1w","1mo"))
                full,t,v=c.targets(bars,spec)
                prefix,p,pv=c.targets(bars.iloc[:2421],spec)
                pd.testing.assert_series_equal(t.loc[p.index],p)
                pd.testing.assert_series_equal(v.loc[pv.index],pv)
        # Distinct old plan is untouched; no new field or altered identity.
        old=c.plan("CRYPTO:TEST","1d","foundation",0)
        self.assertNotIn("higher_rule",old)

    def test_protective_control_lane_frozen_and_nonredundant(self):
        bars=random_bars(1000)
        keys=set()
        for rank in range(c.total("protective")):
            spec=c.plan("US:A","1d","protective",rank)
            self.assertEqual(spec,c.plan("US:A","1d","protective",rank))
            self.assertTrue(spec["risk"]["stop"] is not None or spec["risk"]["tp"] is not None or
                            spec["risk"]["trail"] is not None or spec["risk"]["max_hold"] is not None or spec["size"]<1)
            keys.add(research.digest(spec))
        self.assertGreater(len(keys),c.total("protective")*.9)
        with engine.connect(":memory:") as db:
            for rank in range(8):
                spec=c.plan("US:A","1d","protective",rank)
                self.assertEqual(c.evaluate(db,"US:A",data.MARKETS[1],bars,spec,"protective")[0],"evaluated")

    def test_actual_return_paths_and_new_engine_paper_replay(self):
        # Alternating long directional waves, no future labels.
        increments=np.tile(np.r_[np.full(125,.012),np.full(125,-.012)],10)
        bars=frame(100*np.exp(np.cumsum(increments)))
        market=data.MARKETS[0];asset="CRYPTO:TEST"
        spec=c.plan(asset,"1d","foundation",5)  # volume-free alignment, both directions
        with engine.connect(":memory:") as db:
            status,ident=c.evaluate(db,asset,market,bars,spec,"foundation")
            self.assertEqual(status,"evaluated")
            record=dict(db.execute("SELECT * FROM attempts WHERE id=?",(ident,)).fetchone())
            self.assertEqual(conditional_paper.verify_record(record),spec)
            cur,target,valid,warm,names=conditional_paper.prepare(c.VERSION,spec,bars,market,{}, {})
            self.assertFalse(names)
            d,v,train,test=conditional_paper.metrics_pair(record)
            boundary=warm+(len(cur)-warm)*3//4
            for a,b,metrics in ((warm,boundary,train),(boundary,len(cur),test)):
                replay=conditional_paper.fold(c.VERSION,cur,target,a,b,spec,market.cost_bps)
                self.assertAlmostEqual(metrics["net"],replay["net"],places=10)
                self.assertEqual(metrics["entries"],replay["entries"])
                self.assertEqual(metrics["max_recovery_days"],replay["max_recovery_days"])
            self.assertGreater(train["net"],0);self.assertGreater(test["net"],0)
            self.assertEqual(conditional_paper.harvest(db),1)
            row=db.execute("SELECT * FROM native_paper_candidates WHERE version=?",(c.VERSION,)).fetchone()
            self.assertEqual(row["status"],"queued")
            now=(bars.index[-1]+pd.Timedelta(days=1)).tz_localize("UTC").to_pydatetime()
            with patch.dict("os.environ",{"GITHUB_ACTIONS":"false"}):
                self.assertEqual(conditional_paper.admit(db,row,bars,market,{}, {},now),"conditional_active")
            active=db.execute("SELECT * FROM native_paper_candidates WHERE version=?",(c.VERSION,)).fetchone()
            self.assertEqual(json.loads(active["forward"])["observed_bars"],0)
            self.assertFalse(json.loads(active["forward"])["live_allowed"])
            self.assertEqual(conditional_paper.advance(db,active,bars,market,{}, {},now),"conditional_active")
            self.assertEqual(c.evaluate(db,asset,market,bars,spec,"foundation")[0],"covered_existing")
            self.assertEqual(conditional_paper.harvest(db),0)
            self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0],1)

    def test_scheduler_every_asset_and_pending_persistence(self):
        bars=random_bars(600)
        with engine.connect(":memory:") as db:
            for market,asset in [(data.MARKETS[0],"CRYPTO:BTC-USD"),(data.MARKETS[1],"US:AAPL"),(data.MARKETS[2],"BIST:THYAO.IS")]:
                result=c.run_asset(db,asset,market,bars)
                self.assertGreater(result.get("evaluated",0),0)
                self.assertGreater(result.get("blocked_history",0),0)
            summary=c.summary(db)
            self.assertEqual(summary["assets"],3)
            self.assertEqual({r["market"] for r in summary["by_market_frame"]},{"CRYPTO","US","BIST"})
            self.assertGreater(summary["pending"],0)
            row=db.execute("SELECT next_rank FROM role_confluence_cursor WHERE asset=? AND frame='1d' AND lane='foundation'",("US:AAPL",)).fetchone()
            first=int(row[0])
            c.run_asset(db,"US:AAPL",data.MARKETS[1],bars)
            row=db.execute("SELECT next_rank FROM role_confluence_cursor WHERE asset=? AND frame='1d' AND lane='foundation'",("US:AAPL",)).fetchone()
            self.assertGreater(int(row[0]),first)
            self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0],
                             db.execute("SELECT count(*) FROM (SELECT DISTINCT version,asset,id FROM attempts)").fetchone()[0])


if __name__=="__main__":unittest.main()
