import unittest
from eaverse.dashboard_view import summarize
class DashboardViewTests(unittest.TestCase):
 def test_summary_counts_decision_state_without_mutation(self):
  payload={"entries":[{"status":"active","data_paused":False,"asset":"US:A"},{"status":"active","data_paused":True,"asset":"BIST:B.IS"},{"status":"verified_paper","data_paused":False,"asset":"CRYPTO:C-USD"}],"research":{"new_trials":7,"new_event_trials":2,"tested_assets":31,"paper_admission":{"candidate_counts":{"waiting":4}},"conditional_paper":{"counts":{"conditional_active":3,"awaiting_archive":2,"waiting_source":1,"conditional_paused":1},"records":[{"id":"x"}]}}}
  out=summarize(payload);self.assertEqual((out["active"],out["verified"],out["paused"]),(2,1,1));self.assertEqual(out["new_trials"],9);self.assertEqual(out["blockers"]["Koşullu veri/kanıt bekleyen"],3);self.assertEqual(out["conditional_active"],3)
