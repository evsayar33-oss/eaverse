import unittest
from datetime import UTC, datetime, timedelta

from eaverse.watchdog import should_recover_missing_schedule


class ResearchWatchdogRecovery(unittest.TestCase):
    def test_recover_stale_success_only_without_active_or_failed_attempt(self):
        now = datetime(2026, 12, 3, 10, tzinfo=UTC)

        def run(age, status, conclusion=None):
            stamp = (now - timedelta(hours=age)).isoformat()
            return dict(created_at=stamp, updated_at=stamp, status=status, conclusion=conclusion)

        stale = run(8, "completed", "success")
        self.assertTrue(should_recover_missing_schedule([stale], now))
        self.assertFalse(should_recover_missing_schedule([], now))
        self.assertFalse(should_recover_missing_schedule([run(5, "completed", "success")], now))
        self.assertFalse(should_recover_missing_schedule([stale, run(1, "queued")], now))
        self.assertFalse(should_recover_missing_schedule([run(7, "completed", "failure"), stale], now))
