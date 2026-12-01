import unittest
from eaverse.dashboard_view import summarize
class DashboardViewTests(unittest.TestCase):
 def test_summary_counts_decision_state_without_mutation(self):
  payload={"entries":[{"status":"active","data_paused":False,"asset":"US:A"},{"status":"active","data_paused":True,"asset":"BIST:B.IS"},{"status":"verified_paper","data_paused":False,"asset":"CRYPTO:C-USD"}],"research":{"new_trials":7,"new_event_trials":2,"tested_assets":31,"paper_admission":{"candidate_counts":{"waiting":4}},"conditional_paper":{"counts":{"conditional_active":3,"awaiting_archive":2,"waiting_source":1,"conditional_paused":1},"records":[{"id":"x"}]}}}
  payload["research"]["capacity"]={"screened":20,"deferred":4,"elapsed_seconds":500}
  payload["research"]["markets"]={"US":{"scheduled":10,"screened":8,"unavailable":2}}
  out=summarize(payload);self.assertEqual((out["active"],out["verified"],out["paused"]),(2,1,1));self.assertEqual(out["new_trials"],9);self.assertEqual(out["blockers"]["Koşullu veri/kanıt bekleyen"],3);self.assertEqual(out["conditional_active"],3);self.assertEqual(out["blockers"]["Süre nedeniyle ertelenen varlık"],4);self.assertEqual(out["market_rows"][0]["Taranan"],8)

 def test_archived_integrity_is_not_an_active_incident(self):
  payload={"entries":[{"status":"paused_integrity","data_paused":True},{"status":"revised_before_start","data_paused":False}],"research":{}}
  out=summarize(payload);self.assertEqual(out["paused"],0);self.assertEqual(out["archived_paused"],1);self.assertEqual(out["revised_before_start"],1);self.assertFalse(out["action_required"])

 def test_recovery_wait_remains_actionable(self):
  out=summarize({"research":{"conditional_paper":{"counts":{"conditional_paused":0,"conditional_recovery_waiting":7}}}})
  self.assertEqual(out["action_required"],{"Koşullu kurtarma bekleyen":7})
