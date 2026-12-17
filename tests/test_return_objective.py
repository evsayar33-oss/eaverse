import unittest
from eaverse import return_objective as R
class ObjectiveTests(unittest.TestCase):
    def test_exact_year_and_below_target_remain_observations(self):
        a=R.observation({"net":.56,"trades":12,"drawdown":.2},"2024-01-01","2026-01-01",usd_proven=True)
        self.assertAlmostEqual(a["annual_net_usd"],.248809664597,places=10)
        self.assertFalse(a["admission_effect"])
        b=R.observation({"net":.1,"trades":5},"2025-01-01","2026-01-01",usd_proven=True)
        self.assertEqual(b["status"],"BELOW_TARGET_OBSERVED")
        self.assertFalse(b["risk_adjusted_qualification"])
    def test_short_forward_no_annualization(self):
        a=R.observation({"net":.3,"entries":10},"2026-01-01","2026-02-01",usd_proven=True)
        self.assertEqual(a["status"],"SHORT_WINDOW_NO_ANNUALIZATION")
        self.assertIsNone(a["annual_net_usd"])
    def test_unknown_currency_window_no_trade_and_ruin(self):
        m={"net":.5,"entries":10}
        self.assertEqual(R.observation(m,"2024-01-01","2026-01-01")["status"],"USD_BASIS_UNVERIFIED")
        self.assertEqual(R.observation(m,None,"2026-01-01",usd_proven=True)["status"],"EXACT_WINDOW_UNAVAILABLE")
        self.assertEqual(R.observation({"net":.5,"entries":0},"2024-01-01","2026-01-01",usd_proven=True)["status"],"TRADE_EVIDENCE_UNAVAILABLE")
        self.assertEqual(R.observation({"net":-1,"entries":4},"2024-01-01","2026-01-01",usd_proven=True)["status"],"CAPITAL_RUIN")
        self.assertFalse(R.usd_asset("CRYPTO:BTC-USDT","coinbase"))
    def test_never_use_full_history_or_registration_as_validation_window(self):
        item={"asset":"CRYPTO:BTC-USD","origin":{"source":"coinbase","start":"2020-01-01","end":"2026-01-01","validation":{"net":.5,"entries":5}}}
        self.assertEqual(R.historical(item,"validation")["status"],"EXACT_WINDOW_UNAVAILABLE")
        state={"registered_date":"2020-01-01","observed_through":"2026-01-01","metrics":{"net":.5,"entries":5}}
        self.assertEqual(R.forward_state("CRYPTO:BTC-USD","coinbase",state)["status"],"EXACT_WINDOW_UNAVAILABLE")
