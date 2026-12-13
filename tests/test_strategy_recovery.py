import unittest
import sqlite3
import json
from datetime import datetime,timezone
from eaverse import strategy_recovery as R, mechanism_research as M

class Recovery(unittest.TestCase):
    def test_archived_negative_remains_intact_and_visible(self):
        db=sqlite3.connect(":memory:")
        db.row_factory=sqlite3.Row
        db.execute("CREATE TABLE attempts(version TEXT,asset TEXT,id TEXT,spec TEXT,policy TEXT,discovered TEXT,snapshot TEXT,asof TEXT,validated TEXT, PRIMARY KEY(version,asset,id))")
        original=json.dumps({"outcome":"historical_loss","archive":"abc"})
        db.execute("INSERT INTO attempts VALUES(?,?,?,?,?,?,?,?,?)",(M.VERSION,"US:X","x","","",original,"snap","2026-01-01",None))
        db.execute("SAVEPOINT outer")
        result=R.run(db,{"US:X":None},{},datetime.now(timezone.utc),lambda *args:None)
        self.assertEqual(result["this_run"]["blocked_archive"],1)
        self.assertEqual(db.execute("SELECT discovered FROM attempts").fetchone()[0],original)
        self.assertEqual(db.execute("SELECT status FROM strategy_recovery_receipts").fetchone()[0],"BLOCKED_ARCHIVE_SPEC")
        db.execute("ROLLBACK TO outer")
        db.execute("RELEASE outer")
        self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='strategy_recovery_receipts'").fetchone())

    def test_native_foundry_uses_original_and_alternative_risk(self):
        from unittest.mock import patch
        import pandas as pd
        from eaverse import foundry
        b=pd.DataFrame(index=pd.date_range("2020-01-01",periods=800))
        spec=foundry.plan("US:X","1d","risk",2);original=dict(spec["risk"])
        seen=[]
        def native(bars,target,start,stop,risk,cost):
            seen.append((dict(risk),cost));return {"entries":1,"net":.01},[]
        with patch.object(foundry,"warmup",return_value=20),patch.object(foundry,"desired",return_value=pd.Series(1,index=b.index)),patch.object(foundry,"execute",side_effect=native):
            out=R.evaluate_foundry(b,spec,5)
        self.assertIn("original",out["groups"]);self.assertEqual(spec["risk"],original)
        self.assertEqual({x[1] for x in seen},{5,10});self.assertGreater(len(out["groups"]),1)
