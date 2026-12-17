import gzip,tempfile,unittest
from datetime import UTC,datetime
from pathlib import Path
from eaverse import fx_reference_sources as R
class ReferenceTests(unittest.TestCase):
    def test_reference_cross_direction(self):
        raw=b'<Envelope><Cube time="2026-12-16"><Cube currency="USD" rate="1.2"/><Cube currency="JPY" rate="180"/><Cube currency="GBP" rate=".8"/><Cube currency="CHF" rate=".96"/><Cube currency="CAD" rate="1.68"/><Cube currency="AUD" rate="1.8"/><Cube currency="NZD" rate="2.4"/></Cube></Envelope>'
        r=next(iter(R.reference_rows(raw,datetime(2026,12,17,tzinfo=UTC)).values()))
        self.assertEqual(float(r["USDJPY"]),150)
        self.assertEqual(float(r["GBPUSD"]),1.5)
        self.assertNotIn("XAUUSD",r)
    def test_historical_sample_not_live(self):
        b=gzip.compress(b"DateTime,BidOpen,BidHigh,BidLow,BidClose,AskOpen,AskHigh,AskLow,AskClose\n2020-01-03T22:00:00,1,1.2,.9,1.1,1.01,1.21,.91,1.11\n")
        p=R.sample_probe("EURUSD",lambda u:b)
        self.assertFalse(p["production_ready"])
        self.assertEqual(p["rows"],1)
        with self.assertRaises(ValueError):R.sample_probe("XAUUSD",lambda u:b)
    def test_histdata_fixed_est_no_dst_or_fabrication(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"DAT_ASCII_XAUUSD_M1_202607.csv"
            p.write_text("20260701 170000;100;102;99;101;0\n")
            rows=list(R.histdata_rows(p,datetime(2026,7,2,tzinfo=UTC)))
            self.assertEqual(rows[0][0],datetime(2026,7,1,22,tzinfo=UTC))
            self.assertEqual(len(rows),1)
            p.write_text("20260701 170000;100;102;99;101;0\n"*2)
            with self.assertRaises(ValueError):list(R.histdata_rows(p,datetime(2026,7,2,tzinfo=UTC)))
