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
