import json
import unittest
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd

from eaverse import (conditional_paper, data, engine, history_sources,
                     mechanism_research as m, short_history as sh, research)


def candles(n=800):
    rng=np.random.default_rng(17)
    c=100*np.exp(np.cumsum(rng.normal(.001,.025,n)))
    o=c*np.exp(rng.normal(0,.004,n))
    return pd.DataFrame({"open":o,"high":np.maximum(o,c)*1.01,"low":np.minimum(o,c)*.99,
                         "close":c,"volume":rng.lognormal(9,.5,n)},
                        index=pd.date_range("2023-01-01",periods=n))


class AdaptiveMechanisms(unittest.TestCase):
    def setUp(self):
        self.db=engine.connect(":memory:")
        self.market=data.MARKETS[0]
        self.asset="CRYPTO:BTC-USD"
        self.bars=candles()
    def tearDown(self): self.db.close()

    def test_all_families_and_synthesis_causal(self):
        for rank in range(len(m.NAMES)):
            spec=m.base_spec("1d",rank)
            b,t,v=m.targets(self.bars,spec)
            _,short,sv=m.targets(self.bars.iloc[:450],spec)
            pd.testing.assert_series_equal(t.iloc[:450],short)
            pd.testing.assert_series_equal(v.iloc[:450],sv)
            self.assertTrue(v.iloc[80:].any(),spec)
        for lane in ("synthesis","indicator","higher"):
            spec=m.synthesis(self.asset,"1d",82,lane)
            _,t,v=m.targets(self.bars,spec)
            _,short,sv=m.targets(self.bars.iloc[:450],spec)
            pd.testing.assert_series_equal(t.iloc[:450],short)
            pd.testing.assert_series_equal(v.iloc[:450],sv)

    def test_pairs_all_reachable(self):
        pairs={tuple(r["name"] for r in m.synthesis(self.asset,"1d",i)["rules"])
               for i in range(66)}
        self.assertEqual(len(pairs),66)
        pairs={(s["rules"][0]["name"],s["indicators"][0]["family"])
               for s in (m.synthesis(self.asset,"1d",i,"indicator") for i in range(12*len(m.roles.FAMILIES)))}
        self.assertEqual(len(pairs),12*len(m.roles.FAMILIES))
        self.assertEqual(len(m.synthesis(self.asset,"1d",4016,"higher")["rules"]),12)

    def test_evidence_replay_and_no_duplicate(self):
        spec=m.base_spec("1d",4)
        status,ident=m.evaluate(self.db,self.asset,self.market,self.bars,spec,"base")
        self.assertEqual(status,"evaluated")
        row=self.db.execute("SELECT * FROM attempts").fetchone()
        self.assertEqual(conditional_paper.verify_record(row),spec)
        current,target,valid,warm,_=conditional_paper.prepare(m.VERSION,spec,self.bars,self.market,{}, {})
        bound=warm+(len(current)-warm)*3//4
        result=conditional_paper.fold(m.VERSION,current,target,warm,bound,spec,self.market.cost_bps)
        self.assertAlmostEqual(json.loads(row["discovered"])["metrics"]["net"],result["net"])
        self.assertEqual(m.evaluate(self.db,self.asset,self.market,self.bars,spec,"base")[0],"covered_existing")
        self.assertEqual(self.db.execute("SELECT count(*) FROM attempts").fetchone()[0],1)

    def test_adaptation_never_reads_validation(self):
        spec=m.base_spec("1d",1)
        status,i=m.evaluate(self.db,self.asset,self.market,self.bars,spec,"base")
        self.assertEqual(status,"evaluated")
        d={"metrics":{"net":0,"entries":0,"drawdown":0,"ruin":False}}
        self.db.execute("UPDATE attempts SET discovered=?,validated='{}'",(json.dumps(d),))
        before=m.adaptive_plan(self.db,self.asset,"1d",1)
        self.db.execute("UPDATE attempts SET validated=?", (json.dumps({"metrics":{"net":99}}),))
        self.assertEqual(before,m.adaptive_plan(self.db,self.asset,"1d",1))
        self.assertEqual(before[1],i)
        self.assertEqual(before[2],"no_entries")
        self.assertGreaterEqual(before[0]["rules"][0]["threshold"],spec["rules"][0]["threshold"])
        d["metrics"].update(entries=15,net=-.2,max_recovery_days=220)
        self.db.execute("UPDATE attempts SET discovered=?",(json.dumps(d),))
        s,parent,reason=m.adaptive_plan(self.db,self.asset,"1d",0)
        self.assertEqual(reason,"slow_recovery")
        self.assertLess(s["size"],1)

    def test_binance_catalog_query_is_bounded_and_keeps_identity(self):
        from urllib.parse import parse_qs,urlsplit
        from eaverse import universe
        endpoint=history_sources.LIST_ENDPOINTS["BINANCE_SPOT"]
        with patch.object(universe,"urlopen") as opened:
            opened.return_value.__enter__.return_value.read.return_value=b'{"symbols":[]}'
            self.assertEqual(universe.read_url(endpoint),'{"symbols":[]}')
            request=opened.call_args.args[0]
            self.assertEqual(request.full_url.split("?")[0],endpoint)
            self.assertEqual(parse_qs(urlsplit(request.full_url).query),
                {"permissions":["SPOT"],"showPermissionSets":["false"],"symbolStatus":["TRADING"]})
        self.assertIn(endpoint,[row[0] for row in universe.source_definitions("CRYPTO")])

    def test_short_source_validation_is_not_relaxed_ohlcv(self):
        bars=self.bars.iloc[:40]
        with self.assertRaisesRegex(ValueError,"600"):data.validate(bars,bars.index)
        pd.testing.assert_frame_equal(history_sources.validated_history(bars,bars.index,1),bars)
        broken=bars.copy();broken.iloc[-1,0]=-1
        with self.assertRaises(ValueError):history_sources.validated_history(broken,broken.index,1)
        records={idx.to_pydatetime().replace(tzinfo=UTC):tuple(row) for idx,row in bars.iterrows()}
        end=(bars.index[-1]+pd.Timedelta(days=1)).to_pydatetime().replace(tzinfo=UTC)
        loaded=history_sources.contiguous_crypto(records,end,"boundary",end,minimum=1)
        self.assertEqual(len(loaded),40)
        records.pop(list(records)[-1])
        with self.assertRaises(ValueError):history_sources.contiguous_crypto(records,end,"boundary",end,minimum=1)

    def test_prospective_no_backfill_and_hold(self):
        b=self.bars.iloc[:40]
        now=b.index[-1].to_pydatetime().replace(tzinfo=UTC)+timedelta(days=1)
        with patch.dict("os.environ",{"GITHUB_ACTIONS":"false"}):
            r=sh.observe(self.db,self.asset,self.market,b.iloc[:20],now)
            self.assertEqual(r["status"],"waiting_warmup")
            self.assertEqual(sh.summary(self.db)["trials"],0)
            r=sh.observe(self.db,self.asset,self.market,b,now)
            self.assertEqual(r["trials"]["observing"],12)
            self.assertEqual(sh.priority_assets(self.db,"CRYPTO",now.date()+timedelta(days=1)),["BTC-USD"])
            row=self.db.execute("SELECT * FROM short_history_trials LIMIT 1").fetchone()
            state=json.loads(row["state"])
            self.assertEqual(state["observed_bars"],0)
            state["executor_sha256"]=sh.PRE_EXACT_CATALOG_EXECUTOR_HASH
            self.db.execute("UPDATE short_history_trials SET state=? WHERE id=?",(json.dumps(state),row["id"]))
            new=self.bars.iloc[:45]
            sh.observe(self.db,self.asset,self.market,new,now+timedelta(days=5))
            row=self.db.execute("SELECT * FROM short_history_trials WHERE id=?",(row["id"],)).fetchone()
            state=json.loads(row["state"])
            self.assertEqual(state["observed_bars"],4)
            self.assertGreater(state["first_observed"],state["registered_date"])
            revised=new.copy();revised.iloc[0,4]*=.999
            sh.observe(self.db,self.asset,self.market,revised,now+timedelta(days=6))
            row=self.db.execute("SELECT * FROM short_history_trials WHERE id=?",(row["id"],)).fetchone()
            self.assertEqual(row["status"],"integrity_hold")
            self.assertEqual(json.loads(row["state"])["observed_bars"],4)
            self.assertEqual(self.db.execute("SELECT count(*) FROM native_paper_candidates").fetchone()[0],0)

    def test_engine_routes_short_data_without_historical_attempts(self):
        from datetime import date
        b=self.bars.iloc[:40]
        with patch.dict("os.environ",{"GITHUB_ACTIONS":"false"}), \
                patch.object(engine.universe,"refresh",return_value=(["BTC-USD"],{"listing_date":date.today().isoformat()})), \
                patch.object(engine,"fetch_bars",return_value=(b,None)):
            result=engine.run(self.db,["CRYPTO"],1,event_budget=0,asset_limit=1,focus_slots=1)
        self.assertEqual(result["markets"]["CRYPTO"]["short_history"],1)
        self.assertEqual(result["markets"]["CRYPTO"]["unavailable"],0)
        self.assertEqual(result["short_history"]["trials"],12)
        self.assertEqual(self.db.execute("SELECT count(*) FROM attempts WHERE asset='CRYPTO:BTC-USD'").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM native_paper_candidates").fetchone()[0],0)

    def test_short_history_pairs_preregister_incrementally(self):
        b=self.bars.iloc[:60]
        now=b.index[-1].to_pydatetime().replace(tzinfo=UTC)+timedelta(days=1)
        with patch.dict("os.environ",{"GITHUB_ACTIONS":"false"}):
            sh.observe(self.db,self.asset,self.market,b,now)
            self.assertEqual(sh.summary(self.db)["trials"],14)
            sh.observe(self.db,self.asset,self.market,b,now)
            self.assertEqual(sh.summary(self.db)["trials"],14)
            sh.observe(self.db,self.asset,self.market,self.bars.iloc[:61],now+timedelta(days=1))
            self.assertEqual(sh.summary(self.db)["trials"],16)
        self.assertEqual(self.db.execute("SELECT count(*) FROM native_paper_candidates").fetchone()[0],0)

    def test_low_entries_extend_without_paper(self):
        b=self.bars.iloc[:40]
        now=b.index[-1].to_pydatetime().replace(tzinfo=UTC)+timedelta(days=1)
        with patch.dict("os.environ",{"GITHUB_ACTIONS":"false"}):
            sh.observe(self.db,self.asset,self.market,b,now)
            metrics={"net":.1,"entries":1,"status":"evaluated","ruin":False,"max_recovery_days":20}
            with patch.object(m,"execute",return_value=(metrics,[.1])):
                sh.observe(self.db,self.asset,self.market,self.bars.iloc[:131],now+timedelta(days=92))
            for row in self.db.execute("SELECT * FROM short_history_trials WHERE json_array_length(spec,'$.rules')=1"):
                self.assertEqual(row["status"],"observing")
                state=json.loads(row["state"])
                self.assertEqual(state["observed_bars"],90)
                self.assertEqual(state["target_bars"],180)
            self.assertEqual(self.db.execute("SELECT count(*) FROM native_paper_candidates").fetchone()[0],0)

    def test_zero_observation_restart_and_future_only(self):
        with patch.dict("os.environ",{"GITHUB_ACTIONS":"false"}):
            bars=self.bars.iloc[:40]
            now=bars.index[-1].to_pydatetime().replace(tzinfo=UTC)+timedelta(days=1)
            sh.observe(self.db,self.asset,self.market,bars,now)
            revised=bars.copy();revised.iloc[0,4]*=.999
            sh.observe(self.db,self.asset,self.market,revised,now+timedelta(days=1))
            self.assertEqual(self.db.execute("SELECT count(*) FROM short_history_restarts").fetchone()[0],12)
            for row in self.db.execute("SELECT * FROM short_history_trials"):
                self.assertEqual(json.loads(row["state"])["observed_bars"],0)
                self.assertEqual(json.loads(row["state"])["registered_date"],(now+timedelta(days=1)).date().isoformat())


if __name__=="__main__":unittest.main()
