import sqlite3
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import pandas as pd
from eaverse import indicator_scheduler as s

class Continuity(unittest.TestCase):
    def test_short_history_debt_never_stops_new_positions(self):
        db=sqlite3.connect(":memory:")
        idx=pd.date_range("2026-01-01",periods=35)
        bars=pd.DataFrame({k:1.0 for k in ("open","high","low","close","volume")},index=idx)
        market=SimpleNamespace(source="test",cost_bps=1)
        for _ in range(25):
            out=s.run_asset(db,"CRYPTO:X",market,bars)
        self.assertEqual(out["1d"]["pending_count"],25)
        self.assertEqual(out["1w"]["pending_count"],25)
        self.assertEqual(out["1d"]["position"],24)

class IndependentCatalog(unittest.TestCase):
    def setUp(self):
        from eaverse import coverage_forward as f
        self.f=f
        self.db=sqlite3.connect(':memory:')
        self.db.row_factory=sqlite3.Row
        f.initialize(self.db)
        self.bars=pd.DataFrame({k:1.0 for k in ('open','high','low','close','volume')},index=pd.date_range('2026-01-01',periods=35))
        self.market=SimpleNamespace(source='test',cost_bps=1)

    def test_every_lane_rotates_without_history(self):
        f=self.f
        for i in range(len(f.LANES)):
            self.assertTrue(f.enqueue(self.db,'CRYPTO:X','1d',i))
        lanes={r[0] for r in self.db.execute('SELECT DISTINCT lane FROM independent_forward_cursor')}
        self.assertEqual(lanes,set(f.LANES))
        self.assertTrue(all(r[0]=='queued' for r in self.db.execute('SELECT status FROM independent_forward_trials')))

    def test_waiting_cannot_prevent_new_rank(self):
        from datetime import UTC,datetime,timedelta
        f=self.f; now=datetime(2026,3,1,tzinfo=UTC)
        with patch.object(f,'prepared',side_effect=f.native.Waiting('waiting_history','short')):
            for i in range(5):
                f.run(self.db,{'CRYPTO:X':self.bars},{'CRYPTO:X':self.market},{},{},now+timedelta(days=i),seconds=30)
        count=self.db.execute('SELECT count(*) FROM independent_forward_trials').fetchone()[0]
        self.assertGreaterEqual(count,8)
        self.assertGreater(self.db.execute("SELECT count(*) FROM independent_forward_trials WHERE status='waiting_history'").fetchone()[0],0)

    def test_seal_insufficient_keeps_old_receipt(self):
        from datetime import UTC,datetime
        self.f.enqueue(self.db,'CRYPTO:X','1d',0)
        row=self.db.execute('SELECT * FROM independent_forward_trials').fetchone()
        outcome=self.f.seal(self.db,row,{'observed_bars':270},'insufficient','thin',datetime(2026,3,1,tzinfo=UTC))
        self.assertEqual(outcome,'insufficient_requeued')
        self.assertEqual(self.db.execute('SELECT status,epoch,state FROM independent_forward_trials').fetchone()[:],('queued',1,None))
        self.assertEqual(self.db.execute('SELECT count(*) FROM independent_forward_epochs').fetchone()[0],1)

    def test_native_forward_is_future_only_and_never_admits(self):
        import numpy as np
        from datetime import UTC,datetime
        f=self.f
        ix=pd.date_range('2024-01-01',periods=660)
        price=100+np.sin(np.arange(len(ix))/15)*4+np.arange(len(ix))*.01
        bars=pd.DataFrame({'open':price,'high':price*1.01,'low':price*.99,'close':price*1.001,'volume':10000+np.arange(len(ix))},index=ix)
        f.enqueue(self.db,'CRYPTO:X','1d',0)
        row=self.db.execute('SELECT * FROM independent_forward_trials').fetchone()
        cutoff=ix[599].to_pydatetime().replace(tzinfo=UTC)
        with patch.dict('os.environ',{'GITHUB_ACTIONS':'false'}):
            self.assertEqual(f.register(self.db,row,bars.iloc[:600],self.market,{},{},cutoff),'active')
        row=self.db.execute('SELECT * FROM independent_forward_trials').fetchone()
        stamp=ix[619].to_pydatetime().replace(tzinfo=UTC)
        f.advance(self.db,row,bars.iloc[:620],self.market,{},{},stamp)
        import json
        state=json.loads(self.db.execute('SELECT state FROM independent_forward_trials').fetchone()[0])
        self.assertEqual(state['observed_bars'],20)
        self.assertEqual(state['first_observed'],str(ix[600].date()))
        self.assertFalse(state['paper_approved']);self.assertFalse(state['live_allowed'])
        changed=bars.iloc[:620].copy();changed.iloc[0,0]+=1
        row=self.db.execute('SELECT * FROM independent_forward_trials').fetchone()
        with self.assertRaisesRegex(ValueError,'prefix revised'):
            f.advance(self.db,row,changed,self.market,{},{},stamp)

    def test_new_ranks_advance_on_same_calendar_day(self):
        from datetime import UTC,datetime,timedelta
        f=self.f;now=datetime(2026,3,1,tzinfo=UTC)
        with patch.object(f,'prepared',side_effect=f.native.Waiting('waiting_history','short')):
            for i in range(3):
                f.run(self.db,{'CRYPTO:X':self.bars},{'CRYPTO:X':self.market},{},{},now+timedelta(hours=i),seconds=30)
        self.assertEqual(int(f.summary(self.db)['catalog_slots_visited']),6)
