import sqlite3
import unittest
from datetime import date

from eaverse import source_incidents as S


class SourceIncidentTests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE health(asset TEXT PRIMARY KEY,failures INTEGER,episode INTEGER);
            CREATE TABLE asset_rotation(market TEXT,symbol TEXT,visited TEXT,due TEXT);
            CREATE TABLE history_coverage(asset TEXT,source TEXT,checked TEXT,last_bar TEXT,status TEXT,snapshot TEXT);
            CREATE TABLE paper(sequence INTEGER,asset TEXT,status TEXT,cursor TEXT);
            INSERT INTO health VALUES ('US:AUGP',2,2),('US:WAIT',3,1),('US:DELIST',4,1),
                ('US:ACTIVE',2,1),('US:RESET',0,2),('US:ONCE',1,1),('listings:US',4,1);
            INSERT INTO asset_rotation VALUES ('US','WAIT','2026-12-01','2026-12-18');
            INSERT INTO history_coverage VALUES ('US:AUGP','yahoo','2026-12-16T22:00:00Z','2026-12-15','verified','abc');
            INSERT INTO paper VALUES (1,'US:AUGP','paused_integrity','2026-12-15');
        """)

    def test_due_retry_respects_budget_listing_and_active(self):
        listed={'AUGP','WAIT','ACTIVE'}
        self.assertEqual(S.retry_symbols(self.db,'US',listed,{'ACTIVE'},date(2026,12,17)),['AUGP'])
        self.assertEqual(S.retry_symbols(self.db,'US',{'WAIT'},set(),date(2026,12,17)),[])
        self.assertEqual(S.retry_symbols(self.db,'US',{'WAIT'},set(),date(2026,12,18)),['WAIT'])

    def test_no_false_paper_recovery(self):
        self.assertTrue(S.is_open(self.db,'US:AUGP'))
        self.assertFalse(S.can_reset(self.db,'US:AUGP'))
        self.assertTrue(S.can_reset(self.db,'US:RESET'))
        rows={r['asset']:r for r in S.snapshot(self.db)}
        self.assertEqual(rows['US:AUGP']['status'],'OPEN')
        self.assertEqual(rows['US:AUGP']['last_price_receipt']['through'],'2026-12-15')
        self.assertEqual(rows['US:AUGP']['latest_paper']['status'],'paused_integrity')
        self.assertEqual(rows['US:RESET']['status'],'HEALTH_RESET_NOT_PAPER_PROOF')
        self.assertFalse(rows['US:RESET']['paper_continuity_verified'])
        self.assertNotIn('US:ONCE',rows)
        self.assertNotIn('listings:US',rows)
