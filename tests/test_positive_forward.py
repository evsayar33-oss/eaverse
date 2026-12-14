import gzip
import hashlib
import json
import os
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from eaverse import conditional_paper as native, positive_forward as pf, data, engine, panel, research
from test_conditional_paper import frame, now_for, seed, COVERAGE, FOUNDRY, M
from eaverse import coverage, foundry

A="CRYPTO:BTC-USD"


def candidate(db):
    return db.execute("SELECT * FROM native_paper_candidates WHERE asset=?",(A,)).fetchone()


def low_count(d,v):
    v["metrics"]["entries"]=1


def low_q(db,b):
    row=candidate(db);spec,current,q,names=native.evaluate(row,b,M,{}, {})
    q={**q,"reason":"insufficient_trade_evidence"}
    return spec,current,q,names


class PositiveForwardTests(unittest.TestCase):
    def setUp(self):
        self.db=engine.connect(":memory:")
        self.bars=frame();self.now=now_for(self.bars)
        self.env=patch.dict(os.environ,{"GITHUB_ACTIONS":"false"});self.env.start()
    def tearDown(self):
        self.env.stop();self.db.close()

    def route(self,version=foundry.VERSION,spec=FOUNDRY):
        ident=seed(self.db,version,spec,A,self.bars,override=low_count)
        native.harvest(self.db)
        self.assertEqual(candidate(self.db)["status"],"screen_rejected")
        self.assertEqual(pf.seed(self.db,self.now),1)
        self.assertEqual(candidate(self.db)["status"],pf.QUEUED)
        self.assertEqual(pf.seed(self.db,self.now),0)
        return ident

    def register_low(self,version=foundry.VERSION,spec=FOUNDRY):
        self.route(version,spec)
        q=low_q(self.db,self.bars)
        with patch.object(native,"evaluate",return_value=q):
            r=pf.run(self.db,{A:self.bars},{A:M},{},{},self.now,10)
        self.assertEqual(r,{pf.ACTIVE:1},r)
        row=candidate(self.db)
        self.assertEqual(json.loads(row["forward"])["observed_bars"],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM paper").fetchone()[0],0)
        return row

    def test_low_count_handoff_archived_and_deduplicated(self):
        ident=seed(self.db,foundry.VERSION,FOUNDRY,A,self.bars,override=low_count)
        original=dict(self.db.execute("SELECT * FROM attempts").fetchone())
        native.harvest(self.db)
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/"archive.gz"
            with gzip.open(path,"wt") as stream:stream.write(research.canonical({"type":"technical","row":original})+"\n")
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            d=json.loads(original["discovered"])
            summary={"pass":False,"archive":sha,"discovery_metrics":d["metrics"],"validation_metrics":json.loads(original["validated"])["metrics"]}
            self.db.execute("UPDATE attempts SET spec='',policy='',discovered=?,validated=NULL",(json.dumps(summary),))
            self.db.execute("UPDATE native_paper_candidates SET record=NULL,archive=?",(sha,))
            self.assertEqual(pf.seed(self.db,self.now),1)
            self.assertEqual(candidate(self.db)["status"],pf.ARCHIVE)
            self.assertEqual(native.restore_archive(self.db,path,sha,1,self.now),1)
            self.assertEqual(candidate(self.db)["status"],pf.QUEUED)
            self.assertEqual(json.loads(candidate(self.db)["record"])["id"],ident)
            self.assertEqual(pf.seed(self.db,self.now),0)

    def test_known_risk_not_forwarded(self):
        def risk(d,v):
            low_count(d,v);v["metrics"]["max_recovery_days"]=recovery_limit=2000
        seed(self.db,foundry.VERSION,FOUNDRY,A,self.bars,override=risk)
        native.harvest(self.db)
        self.assertEqual(pf.seed(self.db,self.now),1)
        self.assertEqual(candidate(self.db)["status"],pf.EXCLUDED)
        self.assertEqual(candidate(self.db)["reason"],"recovery_time_exceeded")
        self.assertIsNone(candidate(self.db)["forward"])

    def test_forward_starts_after_registration_and_integrity_hold(self):
        row=self.register_low()
        state=json.loads(row["forward"])
        more=frame(1630)
        r=pf.run(self.db,{A:more},{A:M},{},{},now_for(more),10)
        self.assertEqual(r,{pf.ACTIVE:1},r)
        state=json.loads(candidate(self.db)["forward"])
        self.assertEqual(state["observed_bars"],30)
        self.assertGreater(state["first_observed"],state["registered_date"])
        self.assertNotIn("paper",state.get("status",""))
        revised=frame(1631);revised.iloc[0,0]*=1.001
        r=pf.run(self.db,{A:revised},{A:M},{},{},now_for(revised),10)
        self.assertEqual(r,{pf.HOLD:1},r)
        self.assertEqual(json.loads(candidate(self.db)["forward"]),state)

    def test_exact_source_prefix_recovery_refuses_revision_and_reuses_one_fetch(self):
        from dataclasses import replace
        from time import monotonic
        from eaverse import forward_prefix_recovery as r
        market=replace(M,source="yahoo",calendar="XNYS")
        full=frame(1631)
        prefix=full.iloc[:1630]
        state={"data_start":str(prefix.index[0].date()),"data_through":str(prefix.index[-1].date()),
               "data_sha256":data.fingerprint(prefix),"source":"yahoo","cost_bps":market.cost_bps}
        current=full.iloc[20:].copy()
        repair=r.PrefixRecovery()
        with patch.object(r.history_sources,"equities_long",return_value=full) as fetch:
            actual=repair.frame("US:TEST",market,current,state,now_for(full),monotonic()+100)
            self.assertEqual(data.fingerprint(actual),data.fingerprint(full))
            self.assertIs(repair.frame("US:TEST",market,current,state,now_for(full),monotonic()+100),actual)
            self.assertEqual(fetch.call_count,1)
        revised=full.copy();revised.iloc[0,0]*=1.001
        with patch.object(r.history_sources,"equities_long",return_value=full) as fetch:
            self.assertIs(repair.frame("US:TEST",market,revised,state,now_for(full),monotonic()+100),revised)
            fetch.assert_not_called()
        disagreement=full.copy();disagreement.iloc[-1,0]*=1.001
        with patch.object(r.history_sources,"equities_long",return_value=disagreement):
            self.assertIs(r.PrefixRecovery().frame("US:TEST",market,current,state,now_for(full),monotonic()+100),current)
        with patch.object(r.history_sources,"equities_long",return_value=revised):
            self.assertIs(r.PrefixRecovery().frame("US:TEST",market,current,state,now_for(full),monotonic()+100),current)
        with patch.object(r.history_sources,"equities_long") as fetch:
            self.assertIs(r.PrefixRecovery().frame("US:TEST",market,current,state,now_for(full),monotonic()+1),current)
            fetch.assert_not_called()

    def test_extension_positive_completion_handoff_and_seal(self):
        self.register_low()
        # Simulated evidence only for testing exact state machine branches.
        metrics={"net":.1,"entries":1,"status":"evaluated","drawdown":.05,"ruin":False,"max_recovery_days":10}
        more=frame(1690)
        with patch.object(native,"fold",return_value=metrics):
            r=pf.run(self.db,{A:more},{A:M},{},{},now_for(more),10)
        self.assertEqual(r,{pf.ACTIVE:1},r)
        s=json.loads(candidate(self.db)["forward"]);self.assertEqual((s["observed_bars"],s["target_bars"]),(90,180))
        more=frame(1780);metrics["entries"]=16
        with patch.object(native,"fold",return_value=metrics):
            r=pf.run(self.db,{A:more},{A:M},{},{},now_for(more),10)
        self.assertEqual(r,{pf.POSITIVE:1},r)
        sealed=json.loads(self.db.execute("SELECT result FROM positive_forward_origin").fetchone()[0])
        self.assertEqual(sealed["state"]["observed_bars"],180)
        self.assertFalse(sealed["state"]["paper_approved"])
        new=frame(1781)
        q=low_q(self.db,new)
        with patch.object(native,"evaluate",return_value=q),patch.object(native,"fold",return_value=metrics):
            r=pf.run(self.db,{A:new},{A:M},{},{},now_for(new),10)
        self.assertEqual(r,{native.ACTIVE:1},r)
        row=candidate(self.db);self.assertEqual(json.loads(row["forward"])["observed_bars"],0)
        self.assertEqual(json.loads(row["qualification"])["admission_route"],"positive_prospective_evidence")
        self.assertEqual(pf.summary(self.db)["records"][0]["observed_bars"],180)
        self.assertEqual(pf.summary(self.db)["counts"],{"conditional_handoff":1})
        self.assertEqual(self.db.execute("SELECT count(*) FROM paper").fetchone()[0],0)

    def test_exact_discovery_only_predecessor_and_unchanged_epoch(self):
        import ast, subprocess
        pin="6c618f190c9d8bf2369c2ba9693b60db4e08ce7e"
        # CI checks out history; prove the only old/current Foundry differences
        # are proposal generation, never warmup, signals, desired or execution.
        if os.getenv("CI")=="true":
            old=subprocess.check_output(["git","show",pin+":eaverse/foundry.py"])
            new=Path(foundry.__file__).read_bytes()
            def executable_ast(raw):
                tree=ast.parse(raw)
                tree.body=[node for node in tree.body if not (isinstance(node,ast.FunctionDef) and node.name in ("adaptive_plan","run_asset"))]
                return ast.dump(tree,include_attributes=False)
            self.assertEqual(executable_ast(old),executable_ast(new))
            self.assertEqual(native._adapter_digest(prior_advance=native._pre_compat_advance_source(),prior_foundry=old),
                             native.PRE_ADAPTIVE_DISCOVERY_ADAPTER_HASH)
        self.assertEqual(native.discovery_only_predecessors(),(native.PRE_ADAPTIVE_DISCOVERY_ADAPTER_HASH,native.PRE_COMPAT_FIX_ADAPTER_HASH))
        self.assertEqual(pf.discovery_only_predecessors(),(pf.PRE_ADAPTIVE_DISCOVERY_EXECUTOR_HASH,pf.PRE_COMPAT_FIX_EXECUTOR_HASH))
        row=self.register_low()
        state=json.loads(row["forward"])
        state["executor_sha256"]=pf.PRE_ADAPTIVE_DISCOVERY_EXECUTOR_HASH
        self.db.execute("UPDATE native_paper_candidates SET forward=?,status=?,reason=?,checked=?",
                        (json.dumps(state),pf.HOLD,"frozen prospective executor/source/cost changed",self.now.isoformat()))
        self.assertEqual(pf.schedule_discovery_compatibility_recheck(self.db,self.now),1)
        self.assertEqual(pf.schedule_discovery_compatibility_recheck(self.db,self.now),0)
        self.assertEqual(candidate(self.db)["status"],pf.HOLD)
        self.assertEqual(json.loads(candidate(self.db)["forward"]),state)
        more=frame(1630)
        self.assertEqual(pf.run(self.db,{A:more},{A:M},{},{},now_for(more),10),{pf.ACTIVE:1})
        actual=json.loads(candidate(self.db)["forward"])
        self.assertEqual(actual["registered_date"],state["registered_date"])
        self.assertEqual(actual["observed_bars"],30)
        revised=frame(1631);revised.iloc[0,0]*=1.001
        self.assertEqual(pf.run(self.db,{A:revised},{A:M},{},{},now_for(revised),10),{pf.HOLD:1})
        self.assertEqual(json.loads(candidate(self.db)["forward"]),actual)

    def test_discovery_only_native_compatibility_does_not_allow_unknown_hash(self):
        seed(self.db,coverage.VERSION,COVERAGE,A,self.bars)
        native.harvest(self.db);native.run(self.db,{A:self.bars},{A:M},{},{},self.now)
        state=json.loads(candidate(self.db)["forward"])
        state["adapter_sha256"]=native.PRE_ADAPTIVE_DISCOVERY_ADAPTER_HASH
        self.db.execute("UPDATE native_paper_candidates SET forward=?",(json.dumps(state),))
        more=frame(1620)
        self.assertEqual(native.run(self.db,{A:more},{A:M},{},{},now_for(more))["outcomes"],{native.ACTIVE:1})
        self.assertFalse(pf.executor_compatible(candidate(self.db),{"executor_sha256":"0"*64}))

    def test_existing_conditional_adapter_compatible(self):
        seed(self.db,coverage.VERSION,COVERAGE,A,self.bars)
        native.harvest(self.db);native.run(self.db,{A:self.bars},{A:M},{},{},self.now)
        state=json.loads(candidate(self.db)["forward"])
        state["adapter_sha256"]=native.PRE_FORWARD_RESEARCH_ADAPTER_HASH
        self.db.execute("UPDATE native_paper_candidates SET forward=?",(json.dumps(state),))
        more=frame(1620);r=native.run(self.db,{A:more},{A:M},{},{},now_for(more))
        self.assertEqual(r["outcomes"],{native.ACTIVE:1})
        self.assertGreater(json.loads(candidate(self.db)["forward"])["observed_bars"],0)

    def test_pre_multiframe_conditional_adapter_compatible(self):
        seed(self.db,coverage.VERSION,COVERAGE,A,self.bars)
        native.harvest(self.db);native.run(self.db,{A:self.bars},{A:M},{},{},self.now)
        state=json.loads(candidate(self.db)["forward"])
        state["adapter_sha256"]=native.PRE_MULTIFRAME_ADAPTER_HASH
        self.db.execute("UPDATE native_paper_candidates SET forward=?",(json.dumps(state),))
        more=frame(1620);r=native.run(self.db,{A:more},{A:M},{},{},now_for(more))
        self.assertEqual(r["outcomes"],{native.ACTIVE:1})
        self.assertGreater(json.loads(candidate(self.db)["forward"])["observed_bars"],0)

    def test_pre_exact_catalog_adapter_and_executor_compatible(self):
        seed(self.db,coverage.VERSION,COVERAGE,A,self.bars)
        native.harvest(self.db);native.run(self.db,{A:self.bars},{A:M},{},{},self.now)
        state=json.loads(candidate(self.db)["forward"])
        state["adapter_sha256"]=native.PRE_EXACT_CATALOG_ADAPTER_HASH
        self.db.execute("UPDATE native_paper_candidates SET forward=?",(json.dumps(state),))
        more=frame(1620)
        result=native.run(self.db,{A:more},{A:M},{},{},now_for(more))
        self.assertEqual(result["outcomes"],{native.ACTIVE:1})
        self.assertGreater(json.loads(candidate(self.db)["forward"])["observed_bars"],0)
        self.assertTrue(pf.executor_compatible(candidate(self.db),{"executor_sha256":pf.PRE_EXACT_CATALOG_EXECUTOR_HASH}))

    def test_existing_positive_forward_executor_compatible(self):
        self.register_low()
        state=json.loads(candidate(self.db)["forward"])
        state["executor_sha256"]=pf.PRE_MULTIFRAME_EXECUTOR_HASH
        self.db.execute("UPDATE native_paper_candidates SET forward=?",(json.dumps(state),))
        self.assertTrue(pf.executor_compatible(candidate(self.db),state))
        more=frame(1620)
        self.assertEqual(pf.run(self.db,{A:more},{A:M},{},{},now_for(more),10),{pf.ACTIVE:1})
        self.assertGreater(json.loads(candidate(self.db)["forward"])["observed_bars"],0)

    def test_short_exact_source_can_preregister_when_full_history_unavailable(self):
        self.route()
        b=self.bars.iloc[-100:]
        self.assertLess(len(b),600)
        with patch.object(native,"evaluate",side_effect=native.Waiting("waiting_history","fewer than 120 bars")),patch.object(pf,"current_risk",return_value=(None,None)):
            r=pf.run(self.db,{A:b},{A:M},{},{},self.now,10)
        self.assertEqual(r,{pf.ACTIVE:1},r)
        self.assertEqual(json.loads(candidate(self.db)["forward"])["observed_bars"],0)

    def test_data_only_lane_registers_same_identity_on_short_valid_source(self):
        self.route()
        b=self.bars.iloc[-100:]
        with patch.object(engine,"fetch_bars",return_value=(b,None)) as fetch, \
             patch.object(native,"evaluate",side_effect=native.Waiting("waiting_history","short")), \
             patch.object(pf,"current_risk",return_value=(None,None)):
            result=engine.process_native_backlog(self.db,["CRYPTO"],{}, {},{}, {},self.now,seconds=30)
        self.assertEqual(fetch.call_count,1)
        self.assertEqual(result["forward_research_outcomes"],{pf.ACTIVE:1})
        self.assertEqual(pf.summary(self.db)["counts"],{pf.ACTIVE:1})
        self.assertEqual(json.loads(candidate(self.db)["forward"])["observed_bars"],0)

    def test_negative_current_recheck_not_mislabelled_as_evidence_shortage(self):
        self.route();spec,current,q,names=low_q(self.db,self.bars)
        q["reason"]="nonpositive_history"
        with patch.object(native,"evaluate",return_value=(spec,current,q,names)):
            r=pf.run(self.db,{A:self.bars},{A:M},{},{},self.now,10)
        self.assertEqual(r,{pf.EXCLUDED:1})
        self.assertIsNone(candidate(self.db)["forward"])

    def test_forward_panel_all_candidates_and_active_conditional_navigation(self):
        from streamlit.testing.v1 import AppTest
        self.register_low()
        with tempfile.TemporaryDirectory() as tmp:
            # Actual forward summary plus 65 distinct synthetic conditional UI rows.
            report=pf.summary(self.db)
            rows=[{"asset":f"US:TEST{i}","id":f"test{i:03}","engine":"test","status":"conditional_active","frame":"1d",
                   "direction":"long","observed_bars":0,"target_bars":90,"registered":"2026-11-29","strategy":{"x":i}} for i in range(65)]
            payload={"schema":1,"published_at":self.now.isoformat(),"run_url":"https://example.org/run","entries":[],
                     "research":{"positive_forward":report,"conditional_paper":{"counts":{"conditional_active":65},"records":rows}}}
            path=Path(tmp)/"panel.json";path.write_text(json.dumps(payload))
            with patch.dict(os.environ,{"EAVERSE_DASHBOARD_FILE":str(path)}):
                app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py")).run()
                app.radio[0].set_value("Koşullu PAPER").run()
                self.assertFalse(app.exception)
                self.assertEqual(len(app.dataframe[0].value),65)
                app.text_input[0].set_value("TEST64").run()
                self.assertEqual(len(app.dataframe[0].value),1)
                app.radio[0].set_value("İleri testler").run()
                self.assertFalse(app.exception)
                self.assertEqual(len(app.dataframe[0].value),1)
                self.assertEqual(app.dataframe[0].value.iloc[0]["İleri bar"],"0 / 90")


if __name__=="__main__":unittest.main()
