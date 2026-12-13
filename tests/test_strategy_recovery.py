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
