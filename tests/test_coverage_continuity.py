import sqlite3
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import pandas as pd
from eaverse import indicator_scheduler as s

class Continuity(unittest.TestCase):
    def test_short_history_debt_never_stops_new_positions(self):
        db=sqlite3.connect(":memory:")
        idx=pd.date_range("2026-01-01",periods=35)
        bars=pd.DataFrame({k:1.0 for k in ("open","high","low","close","volume")},index=idx)
        market=SimpleNamespace(source="test",cost_bps=1)
        for _ in range(25):
            out=s.run_asset(db,"CRYPTO:X",market,bars)
        self.assertEqual(out["1d"]["pending_count"],25)
        self.assertEqual(out["1w"]["pending_count"],25)
        self.assertEqual(out["1d"]["position"],24)
