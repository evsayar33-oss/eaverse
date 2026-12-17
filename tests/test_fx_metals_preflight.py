import json,lzma,unittest
from datetime import UTC,datetime
from eaverse import fx_metals_preflight as F
class FxMetalsPreflightTests(unittest.TestCase):
    def test_completed_bars_and_inactive_not_fabricated(self):
        raw=F.FMT.pack(0,100000,100100,99900,100200,1.0)+F.FMT.pack(86400,100100,100100,100100,100100,0.0)+F.FMT.pack(172800,100000,100100,99900,100200,1.0)
        rows,inactive=F.decode(lzma.compress(raw),"EURUSD",2026,datetime(2026,1,3,12,tzinfo=UTC))
        self.assertEqual(list(rows),["2026-01-01"])
        self.assertEqual(rows["2026-01-01"],(1.0,1.002,.999,1.001,1.0))
        self.assertEqual(inactive,["2026-01-02"])
    def test_reject_duplicate_invalid_and_unlisted(self):
        row=F.FMT.pack(0,100000,100100,99900,100200,1.0)
        with self.assertRaises(ValueError):F.decode(lzma.compress(row+row),"EURUSD",2026,datetime(2026,1,3,tzinfo=UTC))
        with self.assertRaises(ValueError):F.url("AAPL",2026,"BID")
    def test_scope_keeps_crypto_excludes_equity(self):
        self.assertEqual(set(F.ACTIVE_TARGET),{"CRYPTO","FOREX","METALS"})
        self.assertEqual(set(F.RETIRING),{"US","BIST"})

    def test_preview_remains_not_production_evidence(self):
        payload=json.dumps({"symbol":"EURUSD","timestamp":"2026-01-02T00:00:00Z","open":1.1,"high":1.2,"low":1.0,"close":1.15,"volume":2,"is_gap":False,"gap_fill_method":0}).encode()
        out=F.market_history_preview("EURUSD",datetime(2026,1,4,tzinfo=UTC),reader=lambda _:payload)
        self.assertEqual(out["rows"],1)
        self.assertFalse(out["production_ready"])
        self.assertFalse(out["independent_upstream_proven"])
        with self.assertRaises(ValueError):
            F.market_history_preview("XAUUSD",datetime(2026,1,4,tzinfo=UTC),reader=lambda _:payload)
