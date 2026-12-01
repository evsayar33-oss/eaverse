"""Actual native simulator fixtures: no historical PAPER fabricated."""
import gzip
import hashlib
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from eaverse import conditional_paper as native, combination_research as combo, coverage, data, engine, foundry, indicator_research as indicator, research

M=data.MARKETS[0]
RISK={"atr_window":14,"stop":None,"tp":None,"trail":None,"partial":False,"staged":False,"max_hold":None}
COVERAGE={"frame":"1d","lane":"single","rules":[["sma",5,None,"above"]],"vote":1,
          "event":None,"direction":"long","style":"state","sizing":"full"}
FOUNDRY={"frame":"1d","lane":"grammar","rules":[["sma",5,None,"above"]],"logic":"all",
         "direction":"long","confirmation":1,"size":1.,"risk":RISK}
COMBO={"frame":"1d","rules":[{"family":"legacy:sma","rule":["sma",5,None,"above"]}],
       "logic":"all","direction":"long","confirmation":1,"size":1.,"risk":RISK,
       "events":[],"event_logic":"all","event_mode":"only"}
INDICATOR=indicator.plan("CRYPTO:BTC-USD","1d",6)
SPECS={coverage.VERSION:COVERAGE,foundry.VERSION:FOUNDRY,combo.VERSION:COMBO,indicator.VERSION:INDICATOR}


def frame(n=1600):
    # Deliberately synthetic repeated regimes for deterministic regression only.
    i=np.arange(n)
    p=100*np.exp(.0003*i+.07*np.sin(i*2*np.pi/32))
    return pd.DataFrame({"open":p,"close":p,"high":p*1.01,"low":p*.99,"volume":10000},
                        index=pd.date_range("2020-01-01",periods=n))


def now_for(bars):
    return datetime.combine(bars.index[-1].date(),datetime.min.time(),tzinfo=UTC)+timedelta(hours=14)


def seed(db,version,spec,asset="CRYPTO:BTC-USD",bars=None,override=None):
    if bars is None:
        bars=frame()
    current,target,_,warm,_=native.prepare(version,spec,bars,M,{}, {})
    boundary=warm+(len(current)-warm)*3//4
    if version==coverage.VERSION:
        d={"metrics":coverage.evaluate_fold(current,target,warm,boundary,M.cost_bps),"pass":False}
        v={"metrics":coverage.evaluate_fold(current,target,boundary,len(current),M.cost_bps)}
    else:
        d_metrics,train=foundry.execute(current,target,warm,boundary,spec["risk"],M.cost_bps)
        v_metrics,valid=foundry.execute(current,target,boundary,len(current),spec["risk"],M.cost_bps)
        evidence={"discovery":train,"validation":valid}
        evidence["sha256"]=research.digest(evidence)
        d={"metrics":d_metrics,"return_evidence":evidence,"pass":False}
        v={"metrics":v_metrics}
    if override:
        override(d,v)
    ident=research.digest([version,spec])
    db.execute("INSERT INTO attempts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
               (version,asset,ident,"fixture",research.canonical(spec),M.source,data.fingerprint(current),
                str(current.index[-1].date()),"test",research.canonical(native.POLICIES[version]),
                research.canonical(d),research.canonical(v)))
    return ident


class NativePaperTests(unittest.TestCase):
    def test_four_actual_executors_qualify_and_freeze_prospectively(self):
        b=frame();now=now_for(b)
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            assets={}
            for i,(version,spec) in enumerate(SPECS.items()):
                asset=f"CRYPTO:ASSET{i}-USD"
                seed(db,version,spec,asset,b)
                assets[asset]=b
            self.assertEqual(native.harvest(db),4)
            self.assertEqual(native.harvest(db),0)
            r=native.run(db,assets,{a:M for a in assets},{},{},now)
            self.assertEqual(r["outcomes"].get(native.ACTIVE),4,r)
            rows=list(db.execute("SELECT * FROM native_paper_candidates"))
            for row in rows:
                q=json.loads(row["qualification"]);f=json.loads(row["forward"])
                self.assertIsNone(q["reason"])
                self.assertEqual(len(q["folds"]),3)
                self.assertEqual(f["observed_bars"],0)
                self.assertFalse(f["paper_approved"])
                self.assertFalse(f["live_allowed"])
            self.assertEqual(db.execute("SELECT count(*) FROM paper").fetchone()[0],0)
            future=frame(1700)
            r=native.run(db,{a:future for a in assets},{a:M for a in assets},{},{},now_for(future))
            self.assertEqual(sum(r["outcomes"].values()),4)
            for row in db.execute("SELECT * FROM native_paper_candidates"):
                self.assertIn(row["status"],("conditional_completed_positive","conditional_completed_failed"))
                f=json.loads(row["forward"])
                self.assertEqual(f["observed_bars"],90)
                self.assertGreater(f["first_observed"],f["registered_date"])
                self.assertFalse(f["live_allowed"])

    def test_coverage_scalar_reference_is_independent_and_detects_bad_result(self):
        b=frame();cur,t,_,w,_=native.prepare(coverage.VERSION,COVERAGE,b,M,{}, {})
        true=coverage.evaluate_fold(cur,t,w,w+180,M.cost_bps)
        reference=native.coverage_reference(cur,t,w,w+180,M.cost_bps)
        self.assertAlmostEqual(true["net"],reference["net"],places=9)
        with patch.object(coverage,"evaluate_fold",return_value={**true,"net":true["net"]+.1}):
            with self.assertRaisesRegex(ValueError,"replay mismatch"):
                native.fold(coverage.VERSION,cur,t,w,w+180,COVERAGE,M.cost_bps)

    def test_historical_risk_and_entries_terminal_before_source_fetch(self):
        with engine.connect(":memory:") as db:
            seed(db,coverage.VERSION,COVERAGE,override=lambda d,v:v["metrics"].update(drawdown=.42))
            seed(db,foundry.VERSION,FOUNDRY,"CRYPTO:ETH-USD",override=lambda d,v:v["metrics"].update(entries=1))
            native.harvest(db)
            result=native.summary(db)
            self.assertEqual(result["counts"],{"queued":1,"screen_rejected":1})
            self.assertEqual({r["reason"] for r in result["reasons"]},
                             {"insufficient_trade_evidence"})
            self.assertEqual(native.harvest(db),0)

    def test_archive_positive_is_restored_by_original_hash_without_repeating_attempt(self):
        with engine.connect(":memory:") as db,tempfile.TemporaryDirectory() as tmp:
            ident=seed(db,combo.VERSION,COMBO)
            row=dict(db.execute("SELECT * FROM attempts").fetchone())
            d=json.loads(row["discovered"]);v=json.loads(row["validated"])
            path=Path(tmp)/"native.gz"
            path.write_bytes(gzip.compress((json.dumps({"type":"technical","row":row})+"\n").encode()))
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            db.execute("UPDATE attempts SET spec='',policy='',validated=NULL,discovered=?",
                     (research.canonical({"pass":False,"archive":sha,"discovery_metrics":d["metrics"],"validation_metrics":v["metrics"]}),))
            native.harvest(db)
            self.assertEqual(native.summary(db)["counts"],{"awaiting_archive":1})
            self.assertEqual(native.restore_archive(db,path,sha,1,now_for(frame())),1)
            self.assertEqual(native.summary(db)["counts"],{"queued":1})
            self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT policy FROM attempts").fetchone()[0],"")
            with self.assertRaisesRegex(ValueError,"checksum"):
                native.restore_archive(db,path,"0"*64,1,now_for(frame()))

    def test_legacy_archive_above_64_mib_streams_and_retries_same_day(self):
        now=now_for(frame())
        with engine.connect(":memory:") as db,tempfile.TemporaryDirectory() as tmp:
            seed(db,coverage.VERSION,COVERAGE)
            row=dict(db.execute("SELECT * FROM attempts").fetchone())
            path=Path(tmp)/"legacy.gz"
            with gzip.open(path,"wt",encoding="utf-8",compresslevel=1) as out:
                out.write(json.dumps({"type":"technical","row":row})+"\n")
                for i in range(10):
                    out.write(json.dumps({"type":"event","row":{"version":"old","asset":"US:X","id":str(i),
                              "summary":"x"*(7*1024*1024)}})+"\n")
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            d,v,_,_=native.metrics_pair(row)
            db.execute("UPDATE attempts SET spec='',policy='',validated=NULL,discovered=?",
                       (research.canonical({"pass":False,"archive":sha,"discovery_metrics":d["metrics"],"validation_metrics":v["metrics"]}),))
            native.harvest(db)
            db.execute("INSERT INTO history_archives VALUES (?,?,?)",(sha,
                       f"https://github.com/example/repo/releases/download/research-history-2026-11/research-{sha}.jsonl.gz",11))
            db.execute("INSERT INTO native_paper_archive_attempts VALUES (?,?,?,?)",
                       (sha,now.isoformat(),"pending","native archive expanded size cap"))
            def download(*args):
                import shutil
                shutil.copyfile(path,Path(args[args.index("--dir")+1])/f"research-{sha}.jsonl.gz")
            with patch.dict(os.environ,{"GITHUB_REPOSITORY":"example/repo"}),patch("eaverse.delivery.gh",side_effect=download):
                result=native.recover_archives(db,now)
            self.assertEqual(result[0]["status"],"recovered",result)
            self.assertEqual(result[0]["added"],1)
            self.assertEqual(native.summary(db)["counts"],{"queued":1})

    def test_revised_source_seals_old_epoch_and_restarts_without_backfill(self):
        b=frame();now=now_for(b)
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            seed(db,coverage.VERSION,COVERAGE);native.harvest(db)
            a="CRYPTO:BTC-USD"
            native.run(db,{a:b},{a:M},{},{},now)
            more=frame(1610);native.run(db,{a:more},{a:M},{},{},now_for(more))
            old=db.execute("SELECT forward FROM native_paper_candidates").fetchone()[0]
            self.assertGreater(json.loads(old)["observed_bars"],0)
            changed=frame(1611);changed.loc[changed.index[50],"close"]*=1.001
            restarted=now_for(changed)
            r=native.run(db,{a:changed},{a:M},{},{},restarted)
            self.assertEqual(r["outcomes"],{"conditional_active":1},r)
            row=db.execute("SELECT * FROM native_paper_candidates").fetchone()
            fresh=json.loads(row["forward"])
            self.assertEqual(row["status"],"conditional_active")
            self.assertEqual(fresh["registered_date"],restarted.date().isoformat())
            self.assertEqual(fresh["observed_bars"],0)
            archived=db.execute("SELECT previous,reason FROM native_paper_restarts").fetchone()
            self.assertEqual(json.loads(archived["previous"])["forward"],old)
            self.assertIn("price prefix",archived["reason"])

    def test_existing_provider_revision_pause_is_requeued(self):
        b=frame();now=now_for(b);a="CRYPTO:BTC-USD"
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            seed(db,coverage.VERSION,COVERAGE);native.harvest(db)
            native.run(db,{a:b},{a:M},{},{},now)
            changed=frame(1601);changed.loc[changed.index[50],"close"]*=1.001
            db.execute("UPDATE native_paper_candidates SET status='conditional_paused',reason=?",
                       ("frozen native PAPER price prefix revised or absent",))
            restarted=now_for(changed)
            r=native.run(db,{a:changed},{a:M},{},{},restarted)
            self.assertEqual(r["outcomes"],{"conditional_active":1},r)
            row=db.execute("SELECT status,forward FROM native_paper_candidates").fetchone()
            self.assertEqual(row["status"],"conditional_active")
            self.assertEqual(json.loads(row["forward"])["observed_bars"],0)
            self.assertEqual(db.execute("SELECT count(*) FROM native_paper_restarts").fetchone()[0],1)

    def test_weekly_forward_never_counts_registration_week(self):
        b=frame(3000)
        weekly=coverage.weekly(b)
        date="2026-11-25" # Wednesday
        positions=native.forward_window(weekly,"1w",date)
        self.assertGreater(weekly.index[positions[0]].to_period("W-SUN").start_time,pd.Timestamp(date))

    def test_macro_missing_data_is_pending_not_negative_or_future_imputed(self):
        spec={**COVERAGE,"lane":"macro","event":["US_CPI","only"]}
        with self.assertRaises(native.Waiting) as ctx:
            native.prepare(coverage.VERSION,spec,frame(),M,{}, {})
        self.assertEqual(ctx.exception.status,"waiting_calendar")

    def test_unlimited_candidates_for_same_asset_and_no_repeat(self):
        b=frame();now=now_for(b);a="CRYPTO:BTC-USD"
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            for version,spec in SPECS.items():
                seed(db,version,spec,a,b)
            native.harvest(db)
            r=native.run(db,{a:b},{a:M},{},{},now)
            self.assertEqual(r["outcomes"],{"conditional_active":4},r)
            with patch.object(native,"evaluate",side_effect=AssertionError("repeated recheck")):
                r=native.run(db,{a:b},{a:M},{},{},now+timedelta(days=1))
            self.assertEqual(r["checked_this_run"],0)
            self.assertEqual(native.summary(db)["counts"].get("conditional_active"),4)

    def test_v1_drawdown_and_capacity_decisions_reopened_once(self):
        b=frame();now=now_for(b);a="CRYPTO:BTC-USD"
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            seed(db,coverage.VERSION,COVERAGE,a,b)
            seed(db,foundry.VERSION,FOUNDRY,a,b)
            native.harvest(db)
            db.execute("UPDATE native_paper_candidates SET status='screen_rejected',reason='historical_drawdown_limit',record=NULL WHERE version=?",(coverage.VERSION,))
            db.execute("UPDATE native_paper_candidates SET status='qualified_waiting_capacity' WHERE version=?",(foundry.VERSION,))
            self.assertEqual(native.migrate_policy(db,now),2)
            self.assertEqual(native.migrate_policy(db,now),0)
            self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM native_paper_policy_migration").fetchone()[0],2)
            r=native.run(db,{a:b},{a:M},{},{},now)
            self.assertEqual(r["outcomes"],{"conditional_active":2},r)

    def test_zero_bar_revision_requalifies_without_backdating(self):
        b=frame();now=now_for(b);a="CRYPTO:BTC-USD"
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            seed(db,coverage.VERSION,COVERAGE,a,b);native.harvest(db)
            native.run(db,{a:b},{a:M},{},{},now)
            changed=frame(1601);changed.loc[changed.index[50],"close"]*=1.001
            newer=now_for(changed)
            r=native.run(db,{a:changed},{a:M},{},{},newer)
            self.assertEqual(r["outcomes"],{"conditional_active":1},r)
            f=json.loads(db.execute("SELECT forward FROM native_paper_candidates").fetchone()[0])
            self.assertEqual(f["registered_date"],newer.date().isoformat())
            self.assertEqual(f["observed_bars"],0)
            self.assertEqual(db.execute("SELECT count(*) FROM native_paper_restarts").fetchone()[0],1)

    def test_zero_bar_unknown_adapter_pause_is_requalified_and_archived(self):
        b=frame();now=now_for(b);a="CRYPTO:BTC-USD"
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            seed(db,coverage.VERSION,COVERAGE);native.harvest(db)
            native.run(db,{a:b},{a:M},{},{},now)
            row=db.execute("SELECT * FROM native_paper_candidates").fetchone()
            old=json.loads(row["forward"]);old["adapter_sha256"]="obsolete-executor"
            db.execute("UPDATE native_paper_candidates SET status='conditional_paused',reason=?,forward=?",
                       (native.FROZEN_CHANGE,native.canonical(old)))
            self.assertIn("BTC-USD",native.priority_assets(db,"CRYPTO",now.date())[0])
            later=frame(1610);newer=now_for(later)
            with patch.object(engine,"fetch_bars",return_value=(later,None)) as fetch:
                result=engine.process_native_backlog(db,["CRYPTO"],{}, {},{}, {},newer,seconds=30)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(result["outcomes"],{native.ACTIVE:1},result)
            fresh=json.loads(db.execute("SELECT forward FROM native_paper_candidates").fetchone()[0])
            self.assertEqual(fresh["observed_bars"],0)
            self.assertEqual(fresh["registered_date"],newer.date().isoformat())
            self.assertEqual(fresh["adapter_sha256"],native.adapter_hash())
            previous=json.loads(db.execute("SELECT previous FROM native_paper_restarts").fetchone()[0])
            self.assertEqual(json.loads(previous["forward"]),old)
            self.assertEqual(native.summary(db)["recovery_status_counts"],{native.ACTIVE:1})

    def test_source_unavailable_is_visible_and_retries_same_sealed_epoch(self):
        b=frame();now=now_for(b);a="CRYPTO:BTC-USD"
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            seed(db,coverage.VERSION,COVERAGE);native.harvest(db)
            native.run(db,{a:b},{a:M},{},{},now)
            old=db.execute("SELECT forward FROM native_paper_candidates").fetchone()[0]
            db.execute("UPDATE native_paper_candidates SET status='conditional_paused',reason=?",(native.FROZEN_CHANGE,))
            native.observe_unavailable(db,a,"source down",now)
            native.observe_unavailable(db,a,"source still down",now+timedelta(hours=1))
            self.assertEqual(db.execute("SELECT status FROM native_paper_candidates").fetchone()[0],native.RECOVERY_WAIT)
            self.assertEqual(db.execute("SELECT count(*) FROM native_paper_restarts").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT forward FROM native_paper_candidates").fetchone()[0],old)
            self.assertIn("BTC-USD",native.priority_assets(db,"CRYPTO",now.date())[0])
            later=frame(1605)
            result=native.run(db,{a:later},{a:M},{},{},now_for(later))
            self.assertEqual(result["outcomes"],{native.ACTIVE:1})
            self.assertEqual(db.execute("SELECT count(*) FROM native_paper_restarts").fetchone()[0],1)

    def test_observed_unknown_executor_remains_sealed_not_restarted(self):
        b=frame();now=now_for(b);a="CRYPTO:BTC-USD"
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            seed(db,coverage.VERSION,COVERAGE);native.harvest(db)
            native.run(db,{a:b},{a:M},{},{},now)
            later=frame(1610);native.run(db,{a:later},{a:M},{},{},now_for(later))
            old=json.loads(db.execute("SELECT forward FROM native_paper_candidates").fetchone()[0])
            self.assertGreater(old["observed_bars"],0)
            old["adapter_sha256"]="obsolete-executor"
            db.execute("UPDATE native_paper_candidates SET status='conditional_paused',reason=?,forward=?",
                       (native.FROZEN_CHANGE,native.canonical(old)))
            future=frame(1620);result=native.run(db,{a:future},{a:M},{},{},now_for(future))
            self.assertEqual(result["outcomes"],{"conditional_paused":1})
            self.assertEqual(json.loads(db.execute("SELECT forward FROM native_paper_candidates").fetchone()[0]),old)
            self.assertEqual(db.execute("SELECT count(*) FROM native_paper_restarts").fetchone()[0],0)

    def test_data_only_backlog_fetches_unselected_asset_once_for_all_strategies(self):
        b=frame();now=now_for(b);a="CRYPTO:ETH-USD"
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            seed(db,coverage.VERSION,COVERAGE,a,b);seed(db,foundry.VERSION,FOUNDRY,a,b)
            native.harvest(db)
            with patch.object(engine,"fetch_bars",return_value=(b,None)) as fetch:
                result=engine.process_native_backlog(db,["CRYPTO"],{}, {},{}, {},now,seconds=30)
            self.assertEqual(fetch.call_count,1)
            self.assertEqual(result["data_only_fetched"],1)
            self.assertEqual(result["outcomes"],{"conditional_active":2})

    def test_cross_market_data_lane_preserves_each_provider(self):
        b=frame();now=now_for(b)
        assets=["CRYPTO:BTC-USD","US:SPY","BIST:THYAO.IS"]
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            for a in assets:
                seed(db,coverage.VERSION,COVERAGE,a,b)
                if not a.startswith("CRYPTO:"):
                    db.execute("UPDATE attempts SET source='yahoo' WHERE asset=?",(a,))
            native.harvest(db)
            seen=[]
            def fetch(market,symbol,now):
                seen.append((market.name,symbol,market.source));return b,None
            with patch.object(engine,"fetch_bars",side_effect=fetch):
                result=engine.process_native_backlog(db,["CRYPTO","US","BIST"],{}, {},{}, {},now,seconds=30)
            self.assertCountEqual(seen,[("CRYPTO","BTC-USD","coinbase"),("US","SPY","yahoo"),("BIST","THYAO.IS","yahoo")])
            self.assertEqual(result["data_only_fetched"],3)
            self.assertEqual(result["outcomes"],{"conditional_active":3},result)

    def test_legacy_handoff_executes_without_regular_market_or_asset_quota(self):
        from eaverse import paper_admission
        b=frame();now=now_for(b);a="CRYPTO:BTC-USD"
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            for n in (5,6,7,8):
                spec={"rules":[["sma",n]],"vote":1,"sizing":"full","confirmation":1}
                d={"pass":True,"net":.15};v={"pass":True,"net":.04,"execution_audit":{"status":"matched"}}
                db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                  (research.VERSION,a,research.digest(spec),"sma",research.canonical(spec),M.source,
                   data.fingerprint(b),str(b.index[-1].date()),"test",research.canonical(research.LEGACY_POLICY),
                   research.canonical(d),research.canonical(v)))
            self.assertEqual(paper_admission.seed(db),4)
            self.assertEqual(native.harvest_legacy(db,now),4)
            self.assertEqual(native.harvest_legacy(db,now),0)
            self.assertEqual(db.execute("SELECT count(*) FROM paper_candidates WHERE status='waiting'").fetchone()[0],0)
            result=native.run(db,{a:b},{a:M},{},{},now,seconds=30)
            self.assertEqual(result["outcomes"],{"conditional_active":4},result)
            self.assertEqual(native.summary(db)["counts"],{"conditional_active":4})
            self.assertEqual(db.execute("SELECT count(*) FROM paper").fetchone()[0],0)

    def test_legacy_pending_audits_and_exact_venue_recover_without_weakening_gate(self):
        from eaverse import paper_admission, history_sources
        b=frame();now=now_for(b)
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            outcomes=[
                ("CRYPTO:BTC-USD","coinbase","unsupported_fractional_sizing"),
                ("CRYPTO:ETH-USD","coinbase",None),
                ("CRYPTO:BINANCE_SPOT:BTCUSDT","binance_spot","matched"),
                ("CRYPTO:OKX_SPOT:BTC-USDT","okx_spot","matched"),
                ("CRYPTO:SOL-USD","coinbase","mismatch"),
                ("CRYPTO:ADA-USD","other","matched"),
            ]
            for n,(asset,source,audit) in enumerate(outcomes,5):
                spec={"rules":[["sma",n]],"vote":1,"sizing":"full","confirmation":1}
                d={"pass":True,"net":.15};v={"pass":True,"net":.04}
                if audit:
                    v["execution_audit"]={"status":audit}
                db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (research.VERSION,asset,research.digest(spec),"sma",research.canonical(spec),source,
                     data.fingerprint(b),str(b.index[-1].date()),"test",research.canonical(research.POLICY),
                     research.canonical(d),research.canonical(v)))
            self.assertEqual(paper_admission.seed(db),6)
            self.assertEqual(native.harvest_legacy(db,now),5)
            self.assertEqual(native.harvest_legacy(db,now),0)
            states={x["asset"]:x["status"] for x in db.execute("SELECT asset,status FROM paper_candidates")}
            self.assertEqual(states,{asset:"conditional_handoff" if index<4 else "invalid_evidence"
                                      for index,(asset,_,_) in enumerate(outcomes)})
            assets=[asset for asset,_,_ in outcomes[:4]]
            markets={asset:history_sources.market_for_symbol(M,asset.split(":",1)[1]) for asset in assets}
            result=native.run(db,{asset:b for asset in assets},markets,{},{},now,seconds=30)
            self.assertEqual(result["outcomes"],{"conditional_active":4},result)
            self.assertEqual(db.execute("SELECT count(*) FROM paper").fetchone()[0],0)
            for row in db.execute("SELECT forward FROM native_paper_candidates WHERE status='conditional_active'"):
                self.assertEqual(json.loads(row["forward"])["observed_bars"],0)

    def test_actual_autonomous_cycle_admits_native_candidate(self):
        b=frame()
        with engine.connect(":memory:") as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
            seed(db,coverage.VERSION,COVERAGE)
            with patch.object(engine.universe,"refresh",return_value=(["BTC-USD"],{"listing_date":"2026-11-27"})), \
                 patch.object(engine,"fetch_bars",return_value=(b,None)):
                report=engine.run(db,["CRYPTO"],1,event_budget=0,asset_limit=1,focus_slots=1)
            self.assertGreaterEqual(report["conditional_paper"]["counts"].get("conditional_active",0),1)
            self.assertGreaterEqual(report["conditional_paper"]["old_candidates_harvested"],1)
            self.assertEqual(report["conditional_paper"]["live_allowed"],False)

    def test_hash_tampering_rejected_before_any_forward_observation(self):
        with engine.connect(":memory:") as db:
            def tamper(d,v):
                d["return_evidence"]["discovery"][0]+=.1
            seed(db,foundry.VERSION,FOUNDRY,override=tamper)
            native.harvest(db)
            self.assertEqual(native.summary(db)["counts"],{"invalid_evidence":1})

    def test_dashboard_renders_conditional_with_no_legacy_or_forward_result(self):
        from streamlit.testing.v1 import AppTest
        from eaverse import panel
        bars=frame(); now=now_for(bars); asset="CRYPTO:BTC-USD"
        with tempfile.TemporaryDirectory() as work:
            path=Path(work)/"state.sqlite"
            with engine.connect(path) as db,patch.dict(os.environ,{"GITHUB_ACTIONS":"false"}):
                seed(db,coverage.VERSION,COVERAGE,asset,bars)
                native.harvest(db)
                native.run(db,{asset:bars},{asset:M},{},{},now)
            snapshot=panel.projection(path,{"time":now.isoformat(),"assets":{}},"https://example.org/run")
            self.assertEqual(snapshot["research"]["conditional_paper"]["counts"][native.ACTIVE],1)
            feed=Path(work)/"panel.json"
            feed.write_text(json.dumps(snapshot))
            with patch.dict(os.environ,{"EAVERSE_DASHBOARD_FILE":str(feed)}):
                app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py")).run()
            self.assertFalse(app.exception)


if __name__=="__main__":
    unittest.main()
