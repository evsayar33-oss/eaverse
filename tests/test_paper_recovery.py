"""Observed Coinbase revisions must not rewrite a frozen PAPER experiment."""
from datetime import UTC, datetime, timedelta
import json
import unittest
from unittest.mock import patch

from eaverse import data, engine, paper_archive, paper_recovery as recovery, research
from test_research import market_frame

ASSET="CRYPTO:LINK-USD"
MARKET=data.MARKETS[0]


class CoinbaseRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.db=engine.connect(":memory:")
        self.addCleanup(self.db.close)
        self.bars=market_frame(1000)
        self.now=datetime.combine(self.bars.index[-1].date()+timedelta(days=1), datetime.min.time(),UTC)+timedelta(hours=1)
        self.spec=next(research.catalog())
        self.anchor=self.bars.index[590]
        self.cutoff=self.bars.index[989]
        self.cursor=self.bars.index[-1]
        old=self.bars.loc[self.anchor:]
        self.db.execute("""INSERT INTO paper(asset,spec,cost,start,anchor,cutoff,digest,cursor,history_digest,version,policy,origin,status)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'active')""",
            (ASSET,research.canonical(self.spec),35,engine.date(self.bars.index[991]),engine.date(self.anchor),
             engine.date(self.cutoff),data.fingerprint(old.loc[:self.cutoff]),engine.date(self.cursor),data.fingerprint(old),
             research.VERSION,research.canonical(research.POLICY),research.canonical({"source":"coinbase","id":research.digest(self.spec)})))
        self.row=dict(self.db.execute("SELECT * FROM paper").fetchone())
        paper_archive.capture(self.db,self.row,old)
        self.db.execute("INSERT INTO paper_progress VALUES(?,?)",(self.row["sequence"],'{"bars":8}'))
        self.db.execute("INSERT INTO paper_data_issues VALUES(?,?)",(ASSET,"ValueError: PAPER origin candles were revised or are missing"))
        self.revised=self.bars.copy()
        self.revised.loc[self.bars.index[600],"volume"]+=1

    def execute(self, *, agree=True, passed=True, receipt=True):
        exact=(self.revised if agree else self.bars).loc[self.anchor:]
        with patch.object(recovery,"exact_coinbase",return_value=exact), \
             patch.object(research,"history_metrics",return_value={"pass":passed,"net":.03}), \
             patch.object(recovery.reference,"audit_validation",return_value={"status":"matched"}), \
             patch.object(recovery,"central_review",return_value={"live_allowed":False} if receipt else None):
            return recovery.recover(self.db,ASSET,MARKET,self.revised,self.now)[0]

    def test_confirmed_revision_seals_old_and_starts_future_only(self):
        out=self.execute()
        self.assertEqual(out["status"],"restarted")
        old,new=list(self.db.execute("SELECT * FROM paper ORDER BY sequence"))
        self.assertEqual(old["status"],"paused_integrity")
        for key in ("digest","history_digest","cursor","origin","spec","start"):
            self.assertEqual(old[key],self.row[key])
        self.assertEqual(json.loads(old["result"])["revision_recovery"]["replacement_sequence"],new["sequence"])
        self.assertEqual(new["status"],"active")
        self.assertIsNone(new["cursor"])
        self.assertGreater(new["start"],self.now.date().isoformat())
        self.assertEqual(json.loads(new["origin"])["revision_replaces"],old["sequence"])
        self.assertEqual(self.db.execute("SELECT metrics FROM paper_progress WHERE sequence=?",(old["sequence"],)).fetchone()[0],'{"bars":8}')
        self.assertIsNone(self.db.execute("SELECT 1 FROM paper_progress WHERE sequence=?",(new["sequence"],)).fetchone())
        archived,_=paper_archive.read_prefix(self.db,old["sequence"])
        self.assertEqual(data.fingerprint(archived),old["history_digest"])
        self.assertIsNone(self.db.execute("SELECT 1 FROM paper_data_issues").fetchone())
        self.assertIsNone(recovery.recover(self.db,ASSET,MARKET,self.revised,self.now)[0])

    def test_disagreeing_source_or_missing_contract_does_not_change_old_record(self):
        for kwargs in ({"agree":False},{"receipt":False}):
            self.assertEqual(self.execute(**kwargs)["status"],"waiting")
            self.assertEqual(dict(self.db.execute("SELECT * FROM paper").fetchone()),self.row)
            self.assertIsNotNone(self.db.execute("SELECT 1 FROM paper_data_issues").fetchone())

    def test_failed_current_qualification_never_creates_new_paper(self):
        self.assertEqual(self.execute(passed=False)["status"],"recheck_rejected")
        self.assertEqual(self.db.execute("SELECT count(*) FROM paper").fetchone()[0],1)
        self.assertEqual(self.db.execute("SELECT status FROM paper").fetchone()[0],"paused_integrity")

    def test_legacy_paused_row_can_recover_without_overwriting_progress(self):
        self.db.execute("UPDATE paper SET status='paused_integrity',result=?",
          (research.canonical({"reason":"persistent_source_integrity_failure","error":"PAPER origin candles were revised or are missing"}),))
        self.assertEqual(recovery.pending_assets(self.db),[ASSET])
        self.assertEqual(self.execute()["status"],"restarted")
        self.assertEqual(recovery.pending_assets(self.db),[])

    def test_exact_fetch_refuses_missing_candle(self):
        start=self.anchor.to_pydatetime().replace(tzinfo=UTC)
        end=self.cursor.to_pydatetime().replace(tzinfo=UTC)+timedelta(days=1)
        def pages(symbol,a,b):
            return [[int(t.timestamp()),r.low,r.high,r.open,r.close,r.volume]
                for t,r in self.bars.loc[self.anchor:].iterrows()
                if a<=t.to_pydatetime().replace(tzinfo=UTC)<b and t!=self.anchor]
        with patch.object(data,"candle_request",side_effect=pages):
            with self.assertRaises(ValueError):
                recovery.exact_coinbase("LINK-USD",start.date().isoformat(),end)


class EquityRecoveryTests(unittest.TestCase):
    def setUp(self):
        import pandas as pd
        self.db=engine.connect(":memory:")
        self.addCleanup(self.db.close)
        self.market=data.MARKETS[1]
        self.asset="US:AMDL"
        self.now=datetime(2026,12,2,10,tzinfo=UTC)
        sessions=recovery.equity_sessions(self.market,"2022-01-01","2026-12-01")
        self.bars=market_frame(len(sessions)).set_axis(sessions)
        self.spec=next(research.catalog())
        self.anchor=self.bars.index[-405]
        self.cutoff=self.bars.index[-6]
        self.cursor=self.bars.index[-1]
        prefix=self.bars.loc[self.anchor:]
        self.db.execute("""INSERT INTO paper(asset,spec,cost,start,anchor,cutoff,digest,cursor,history_digest,version,policy,origin,status,result)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,'paused_integrity',?)""",
            (self.asset,research.canonical(self.spec),self.market.cost_bps,engine.date(self.bars.index[-5]),
             engine.date(self.anchor),engine.date(self.cutoff),data.fingerprint(prefix.loc[:self.cutoff]),
             engine.date(self.cursor),data.fingerprint(prefix),research.VERSION,research.canonical(research.POLICY),
             research.canonical({"source":"yahoo","id":research.digest(self.spec),"periods":252}),
             research.canonical({"reason":"persistent_source_integrity_failure","error":"previously observed PAPER candles were revised or are missing"})))
        self.row=dict(self.db.execute("SELECT * FROM paper").fetchone())
        paper_archive.capture(self.db,self.row,prefix)
        self.db.execute("INSERT INTO paper_progress VALUES(?,?)",(self.row["sequence"],'{"bars":4}'))
        self.revised=self.bars.copy()
        self.revised.loc[self.cursor,"volume"]+=1

    def execute(self, bars, exact, passed=True):
        with patch.object(recovery,"exact_yahoo",return_value=exact.loc[self.anchor:]),              patch.object(research,"history_metrics",return_value={"pass":passed,"net":.03}) as metrics,              patch.object(recovery.reference,"audit_validation",return_value={"status":"matched"}),              patch.object(recovery,"central_review",return_value={"live_allowed":False}):
            result=recovery.recover(self.db,self.asset,self.market,bars,self.now)[0]
            if metrics.called:
                self.assertEqual(metrics.call_args.args[-1],252)
            return result

    def test_exact_return_resumes_original_without_replacing_evidence(self):
        self.assertIn(self.asset,recovery.pending_assets(self.db,"US"))
        self.assertEqual(self.execute(self.bars,self.bars)["status"],"resumed")
        row=self.db.execute("SELECT * FROM paper").fetchone()
        self.assertEqual(row["status"],"active")
        for key in ("sequence","digest","history_digest","cursor","origin","spec","start"):
            self.assertEqual(row[key],self.row[key])
        self.assertEqual(self.db.execute("SELECT metrics FROM paper_progress").fetchone()[0],'{"bars":4}')
        self.assertEqual(recovery.pending_assets(self.db,"US"),[])

    def test_confirmed_revision_seals_original_and_starts_future_session_only(self):
        out=self.execute(self.revised,self.revised)
        self.assertEqual(out["status"],"restarted")
        old,new=list(self.db.execute("SELECT * FROM paper ORDER BY sequence"))
        self.assertEqual(old["status"],"paused_integrity")
        self.assertEqual(old["history_digest"],self.row["history_digest"])
        self.assertEqual(old["cursor"],self.row["cursor"])
        self.assertEqual(new["status"],"active")
        self.assertIsNone(new["cursor"])
        self.assertGreater(new["start"],self.now.date().isoformat())
        self.assertEqual(json.loads(new["origin"])["periods"],252)
        self.assertEqual(self.db.execute("SELECT metrics FROM paper_progress").fetchone()[0],'{"bars":4}')
        original,_=paper_archive.read_prefix(self.db,self.row["sequence"])
        self.assertEqual(data.fingerprint(original),self.row["history_digest"])

    def test_disagreeing_or_missing_data_cannot_resume_or_requalify(self):
        missing=self.revised.drop(self.cursor)
        for bars,exact in ((self.revised,self.bars),(missing,missing)):
            self.assertEqual(self.execute(bars,exact)["status"],"waiting")
            self.assertEqual(dict(self.db.execute("SELECT * FROM paper").fetchone()),self.row)

    def test_exact_request_rejects_missing_exchange_session(self):
        with patch.object(recovery.history_sources,"equities_long",return_value=self.bars.loc[self.anchor:].drop(self.cursor)):
            with self.assertRaises(ValueError):
                recovery.exact_yahoo("AMDL",self.market,engine.date(self.anchor),self.now,self.cursor)

    def test_repeated_revision_keeps_quarantine_even_when_qualification_passes(self):
        self.db.execute("""INSERT INTO paper(asset,spec,cost,start,anchor,cutoff,digest,version,policy,origin,status)
            SELECT asset,spec,cost,start,anchor,cutoff,digest,version,policy,origin,'revised_before_start' FROM paper""")
        # Give the old retired record a prior sequence so the observed row is
        # still the latest eligible epoch.
        self.db.execute("UPDATE paper SET sequence=0 WHERE status='revised_before_start'")
        out=self.execute(self.revised,self.revised)
        self.assertEqual(out["reason"],"repeated_provider_revision_quarantine")
        self.assertEqual(self.db.execute("SELECT count(*) FROM paper WHERE status='active'").fetchone()[0],0)

    def test_capacity_limit_prevents_resuming_paused_equity(self):
        from eaverse import paper_admission
        with patch.dict(paper_admission.CAPACITY,{"US":0}):
            self.assertEqual(self.execute(self.bars,self.bars)["status"],"waiting")
        self.assertEqual(dict(self.db.execute("SELECT * FROM paper").fetchone()),self.row)

    def after_cursor(self, *, changed):
        sessions=recovery.equity_sessions(self.market,"2022-01-01","2026-12-02")
        frame=market_frame(len(sessions)).set_axis(sessions)
        if changed:
            frame.loc[self.cursor,"volume"]+=1
        self.now=datetime(2026,12,3,10,tzinfo=UTC)
        self.db.execute("DELETE FROM paper_candle_archive")
        return frame

    def test_missing_legacy_archive_can_start_separate_future_epoch(self):
        frame=self.after_cursor(changed=True)
        out=self.execute(frame,frame)
        self.assertEqual(out["status"],"fresh_epoch_started")
        old,new=list(self.db.execute("SELECT * FROM paper ORDER BY sequence"))
        self.assertEqual(dict(old),self.row)
        self.assertEqual(new["status"],"active")
        self.assertIsNone(new["cursor"])
        self.assertGreater(new["start"],self.now.date().isoformat())
        origin=json.loads(new["origin"])
        self.assertEqual(origin["revision_replaces"],old["sequence"])
        self.assertEqual(origin["revision_recovery"]["old_archive_status"],"missing")
        self.assertIsNone(origin["revision_recovery"]["changed_candles"])
        self.assertEqual(self.db.execute("SELECT metrics FROM paper_progress WHERE sequence=?",(old["sequence"],)).fetchone()[0],'{"bars":4}')
        self.assertIsNone(self.db.execute("SELECT 1 FROM paper_progress WHERE sequence=?",(new["sequence"],)).fetchone())
        self.assertIsNone(paper_archive.read_prefix(self.db,old["sequence"])[0])
        self.assertIsNotNone(paper_archive.read_prefix(self.db,new["sequence"])[0])
        self.assertEqual(recovery.pending_assets(self.db,"US"),[])
        self.assertIsNone(self.execute(frame,frame))
        self.assertEqual(self.db.execute("SELECT count(*) FROM paper").fetchone()[0],2)

    def test_missing_archive_does_not_bypass_rechecks_or_replace_old_record(self):
        frame=self.after_cursor(changed=True)
        self.assertEqual(self.execute(frame,frame,passed=False)["status"],"waiting")
        disagreeing=frame.copy()
        disagreeing.loc[self.cursor,"volume"]+=1
        self.assertEqual(self.execute(frame,disagreeing)["status"],"waiting")
        with patch.object(recovery,"capacity_available",return_value=False):
            self.assertEqual(self.execute(frame,frame)["status"],"waiting")
        self.assertEqual([dict(r) for r in self.db.execute("SELECT * FROM paper")],[self.row])
        self.assertEqual(self.db.execute("SELECT count(*) FROM paper_candle_archive").fetchone()[0],0)

    def test_missing_archive_never_resumes_old_epoch_even_on_exact_hash_match(self):
        self.after_cursor(changed=False)
        future=self.bars.iloc[[-1]].copy().set_axis([recovery.pd.Timestamp("2026-12-02")])
        exact=recovery.pd.concat([self.bars,future])
        out=self.execute(exact,exact)
        self.assertEqual(out["status"],"fresh_epoch_started")
        self.assertTrue(out["matches_old_hashes"])
        old,new=list(self.db.execute("SELECT * FROM paper ORDER BY sequence"))
        self.assertEqual(dict(old),self.row)
        self.assertIsNone(new["cursor"])

    def test_missing_archive_requires_a_research_only_central_review(self):
        frame=self.after_cursor(changed=True)
        for receipt in (None,{"live_allowed":True},{"live_allowed":False,"status":"INVALID_EVIDENCE"}):
            with patch.object(recovery,"exact_yahoo",return_value=frame.loc[self.anchor:]), \
                 patch.object(research,"history_metrics",return_value={"pass":True}), \
                 patch.object(recovery.reference,"audit_validation",return_value={"status":"matched"}), \
                 patch.object(recovery,"central_review",return_value=receipt):
                self.assertEqual(recovery.recover(self.db,self.asset,self.market,frame,self.now)[0]["status"],"waiting")
        self.assertEqual([dict(r) for r in self.db.execute("SELECT * FROM paper")],[self.row])
