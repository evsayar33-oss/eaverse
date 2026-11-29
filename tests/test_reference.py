import unittest
import numpy as np
import pandas as pd
from test_research import market_frame
from eaverse import reference, research


class AuditTests(unittest.TestCase):
    def test_reference_detects_changed_fold_profit(self):
        bars = market_frame()
        weights = pd.Series(np.arange(len(bars)) % 11 < 5, bars.index).astype(float)
        report = research.history_metrics(bars, weights, bars.index[-180:], 10, 252)
        self.assertEqual(reference.audit_validation(bars, weights, 10, report)["round_trips"], 17)
        report["folds"][1]["net"] += 0.01
        self.assertEqual(reference.audit_validation(bars, weights, 10, report)["status"], "mismatch")

    def test_fractional_cash_ledger_matches_drift_fees_and_terminal_liquidation(self):
        bars = market_frame()
        weights = pd.Series(np.resize([0., .25, .25, .7, 1., .4, 0.],len(bars)),bars.index)
        report = research.history_metrics(bars,weights,bars.index[-180:],35,252)
        audit = reference.audit_validation(bars,weights,35,report)
        self.assertEqual(audit["status"],"matched")
        self.assertEqual(audit["engine"],"independent_cash_units_ledger")
        self.assertEqual(audit["completed_trades"],report["trades"])
        import copy
        for field in ("net","drawdown","trades"):
            bad=copy.deepcopy(report)
            bad["folds"][1][field]+=(1 if field=="trades" else .01)
            self.assertEqual(reference.audit_validation(bars,weights,35,bad)["status"],"mismatch")

    def test_fractional_out_of_range_and_nan_never_match(self):
        bars=market_frame()
        weights=pd.Series(.5,index=bars.index)
        report=research.history_metrics(bars,weights,bars.index[-180:],10,252)
        for value in (np.nan,-.1,1.1):
            bad=weights.copy();bad.iloc[-40]=value
            self.assertEqual(reference.audit_validation(bars,bad,10,report)["status"],"mismatch")
