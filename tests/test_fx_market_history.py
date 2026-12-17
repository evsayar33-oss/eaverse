import json,unittest
from datetime import datetime,UTC,date
from eaverse import fx_market_history as M
from eaverse.fx_usd_accounting import usd_round_trip as pnl
class ContractTests(unittest.TestCase):
    def test_sunday_open_dst_and_session_close(self):
        day,end=M.session("2026-03-08T21:00:00Z")
        self.assertEqual(day,date(2026,3,9))
        self.assertEqual(end,datetime(2026,3,9,21,tzinfo=UTC))
        with self.assertRaises(ValueError):M.session("2026-03-08T22:00:00Z")
    def test_reject_gap_and_unclosed_is_explicit(self):
        row={"symbol":"EURUSD","timestamp":"2026-12-15T22:00:00Z","open":1.1,"high":1.2,"low":1.0,"close":1.15,"volume":0,"is_gap":True,"gap_fill_method":1}
        r=M.validate_bid([row], "EURUSD",datetime(2026,12,17,16,tzinfo=UTC))
        self.assertEqual(r["provider_gap_rows"],1)
        self.assertEqual(r["last"],"2026-12-16")
        self.assertFalse(r["production_ready"])
        with self.assertRaises(ValueError):M.validate_bid([row,row],"EURUSD",datetime(2026,12,17,16,tzinfo=UTC))
    def test_only_free_capped_balance(self):
        d={"paid_bars":0,"free_bars":10000,"free_timeframes":["1h"],"key":{"monthly_cap":20000,"month_bars":0}}
        self.assertEqual(M.free_balance("fixture",lambda *a:(json.dumps(d).encode(),{})),10000)
        with self.assertRaises(ValueError):M.free_balance("fixture",lambda *a:(json.dumps({**d,"paid_bars":1}).encode(),{}))
        with self.assertRaises(ValueError):M.free_balance("fixture",lambda *a:(json.dumps({**d,"key":{}}).encode(),{}))
    def test_explicit_bid_ask_and_conversion(self):
        args=dict(side="long",units=100,entry_bid=100,entry_ask=101,exit_bid=110,exit_ask=111,commission_usd=1,financing_usd=-1)
        self.assertEqual(pnl(**args,quote_currency="USD"),898)
        self.assertAlmostEqual(pnl(**args,quote_currency="JPY",quote_to_usd_bid=.006,quote_to_usd_ask=.007),3.4)
        with self.assertRaises(ValueError):pnl(**args,quote_currency="JPY")

    def test_sanitized_balance_failure(self):
        d={"paid_bars":0,"free_bars":10000,"free_timeframes":["1h"],"key":{"monthly_cap":None,"month_bars":0,"secret":"do-not-print"}}
        checks=M.balance_diagnostic("fixture",lambda *a:(json.dumps(d).encode(),{}))
        self.assertFalse(checks["cap_configured"])
        self.assertTrue(checks["paid_zero"])
        self.assertNotIn("do-not-print",json.dumps(checks))
        self.assertNotIn("private",json.dumps(M.failure_status(ValueError("private"))))
        self.assertEqual(M.failure_status(ValueError("provider session header mismatch"))["reason"],"provider session header mismatch")

    def test_optional_provider_cap_local_quota(self):
        d={"paid_bars":0,"free_bars":250000,"free_timeframes":["1h"],"key":{"monthly_cap":None,"month_bars":249000}}
        self.assertEqual(M.free_balance("fixture",lambda *a:(json.dumps(d).encode(),{})),1000)
        d["key"]["monthly_cap"]=249500
        self.assertEqual(M.free_balance("fixture",lambda *a:(json.dumps(d).encode(),{})),500)
        d["key"]["monthly_cap"]=None;d["key"]["month_bars"]=250001
        self.assertEqual(M.free_balance("fixture",lambda *a:(json.dumps(d).encode(),{})),0)
        d["paid_bars"]=1
        with self.assertRaises(ValueError):M.free_balance("fixture",lambda *a:(json.dumps(d).encode(),{}))
