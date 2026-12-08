import unittest
import numpy as np
import pandas as pd
from eaverse import lead_lag_research as lab, cross_asset_research
from test_research import market_frame

class LeadLag(unittest.TestCase):
    def test_prior_date_only_and_no_unobserved_future(self):
        s=market_frame(500)
        t=s.copy()
        frame=lab.matched(s,t)
        self.assertTrue((frame.source_date<frame.target_date).all())
        self.assertTrue((frame.target_date-frame.source_date<=lab.MAX_STALENESS).all())
        expected=t.open.shift(-2)/t.open.shift(-1)-1
        self.assertAlmostEqual(frame.future.iloc[-1],float(expected.dropna().iloc[-1]))
        first=lab.inspect_pair(s,t,10.)
        self.assertEqual(first["train_trials"],8)
        self.assertTrue(first["no_trade_authority"])
        self.assertLess(first["train_end"],first["validation_start"])
        # Changing only late outcomes cannot change the selected discovery design.
        changed=t.copy(); changed.iloc[-50:,changed.columns.get_loc("open")]*=1.02
        second=lab.inspect_pair(s,changed,10.)
        self.assertEqual((first["lag"],first["sign"]),(second["lag"],second["sign"]))

    def test_flat_pca_panel_is_explicit_unavailable(self):
        x=market_frame(400);x["close"]=100.
        r=cross_asset_research.analyze({str(i):x for i in range(4)})
        self.assertEqual(r["status"],"INSUFFICIENT_NONCONSTANT_ASSETS")

    def test_source_staleness_is_not_filled(self):
        s=market_frame(400);t=s.copy();s=s.iloc[:-20]
        frame=lab.matched(s,t)
        self.assertLess(frame.target_date.max(),t.index[-2])

    def test_regimes_partition_frozen_validation(self):
        s=market_frame(500)
        r=lab.inspect_pair(s,s,10)
        groups=r["validation_regimes"]["groups"]
        self.assertEqual(sum(x["n"] for x in groups.values()),r["validation_n"])
        self.assertAlmostEqual(sum(x["n"]*x["paired_excess"] for x in groups.values() if x["n"])/r["validation_n"],r["validation_excess"])
        f=lab.matched(s,s)
        changed=s.copy();changed.iloc[-30:,changed.columns.get_loc("close")]*=1.2
        later=lab.matched(s,changed)
        pd.testing.assert_series_equal(f.target_vol_ratio.iloc[:-30],later.target_vol_ratio.iloc[:-30])
