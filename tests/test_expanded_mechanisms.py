import unittest
import pandas as pd
from eaverse import mechanism_research as m
from test_research import market_frame

class Expanded(unittest.TestCase):
    def test_frozen_old_families_and_new_synthesis(self):
        self.assertEqual(len(m.NAMES),12)
        self.assertEqual(len(m.EXPANDED_NAMES),6)
        for i in range(len(m.EXPANDED_NAMES)):
            a=m.expanded_plan("BTC","1d","math_base",i)
            self.assertEqual(a["rules"][0]["name"],m.EXPANDED_NAMES[i])
        a=m.expanded_plan("BTC","1d","math_pair",0)
        self.assertEqual(len(a["rules"]),2)
        a=m.expanded_plan("BTC","1d","math_indicator",0)
        self.assertEqual(len(a["indicators"]),1)

    def test_causality_unknown_and_dynamic_entry_size(self):
        bars=market_frame(1000)
        for name in m.EXPANDED_NAMES:
            rule=m.rule(name,20,1)
            x=m.flags(bars,rule);y=m.flags(bars.iloc[:-30],rule)
            for l,r in zip(x,y):pd.testing.assert_series_equal(l.iloc[:-30],r)
        spec=m.expanded_plan("BTC","1d","adaptive_exposure",10)
        _,t,v=m.targets(bars,spec);_,short_t,short_v=m.targets(bars.iloc[:-30],spec)
        pd.testing.assert_series_equal(t.iloc[:-30],short_t)
        pd.testing.assert_series_equal(v.iloc[:-30],short_v)
        self.assertLessEqual(t.abs().max(),1.)
