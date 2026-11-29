import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import pandas as pd
from eaverse import intraday_grid as g, research, combination_research as c
from test_extended_flow import fake_bars, manifests

class IntradayGrid(unittest.TestCase):
    def test_aggregates_only_actual_complete_utc_groups(self):
        bars=fake_bars().iloc[:24]
        a,q=g.aggregate(bars,4)
        self.assertEqual(len(a),6)
        self.assertEqual(a.iloc[0].open,bars.iloc[0].open)
        self.assertEqual(a.iloc[0].close,bars.iloc[3].close)
        self.assertEqual(a.iloc[0].volume,bars.iloc[:4].volume.sum())
        a,q=g.aggregate(bars.drop(bars.index[6]),4)
        self.assertEqual(len(a),4)
        self.assertEqual(a.index[0].hour,8)
        self.assertEqual(q["discarded_partial_or_pre_gap_groups"],2)
    def test_source_and_rank_chain(self):
        bars=fake_bars()
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"ledger"
            with patch.object(g,"evaluate",return_value={"status":"blocked_history"}):
                a=g.run(bars,manifests("BTCUSDT"),"BTCUSDT",path)
                b=g.run(bars,manifests("BTCUSDT"),"BTCUSDT",path)
            self.assertEqual(len(a["attempts"]),14)
            self.assertEqual(len(b["attempts"]),14)
            self.assertEqual(a["sha256"],b["previous_sha256"])
            self.assertFalse(set(x["id"] for x in a["attempts"])&set(x["id"] for x in b["attempts"]))
            self.assertFalse(b["paper_approved"])
            self.assertTrue(all(x["spec"]["direction"]=="long" for x in b["attempts"]))
            broken=path.read_text().replace('"rank": "0"','"rank": "1"',1)
            path.write_text(broken)
            with self.assertRaisesRegex(ValueError,"chain"):
                g.restore(path,"BTCUSDT")
    def test_real_bar_execution_and_returns(self):
        bars,_=g.aggregate(fake_bars(),8)
        spec=g.plan("BTCUSDT",8,"joint_neighbor_technical",0)
        result=g.evaluate(bars,spec)
        self.assertEqual(result["status"],"evaluated_descriptive")
        for f in result["folds"].values():
            from math import prod
            self.assertAlmostEqual(prod(1+x for x in f["returns"])-1,f["metrics"]["net"])
    def test_no_macro_date_or_hypothetical_spot_short(self):
        self.assertTrue(all(x["name"] in c.MARKET_EVENTS for x in g.events()))
        self.assertTrue(all(g.plan("BTCUSDT",4,"joint_exact_event_deep",r)["direction"]=="long" for r in range(5)))

