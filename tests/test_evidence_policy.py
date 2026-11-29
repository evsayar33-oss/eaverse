import unittest
from eaverse import evidence_policy

class EvidencePolicyTests(unittest.TestCase):
    def test_market_and_frame_specific_limits(self):
        self.assertEqual(evidence_policy.recovery_limit_days("CRYPTO:BTC-USD","1d"),120)
        self.assertEqual(evidence_policy.recovery_limit_days("US:AAPL","1d"),180)
        self.assertEqual(evidence_policy.recovery_limit_days("BIST:THYAO.IS","1w"),365)
    def test_sample_grade_is_explicit(self):
        self.assertEqual(evidence_policy.grade(5,12),"insufficient")
        self.assertEqual(evidence_policy.grade(12,12),"minimum")
        self.assertEqual(evidence_policy.grade(24,12),"stronger")
