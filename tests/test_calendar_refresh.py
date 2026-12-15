import json
import sqlite3
import unittest
from datetime import date
from unittest.mock import patch

from eaverse import calendar_refresh as events


class MacroCalendarRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE event_catalog (family PRIMARY KEY, checked, asof, dates, error)")
        self.day = date(2026, 12, 15)
        self.prior_days = ["2026-11-25"]
        self.archive = "\n".join(
            f'<i data-release-date="{year}-{month:02d}-10"></i>'
            for year in (2024, 2025, 2026) for month in range(1, 13)
        ) + '\n<i data-release-date="2026-12-15"></i>'

    @patch.object(events, "FAMILIES", {"US_GDP"})
    def test_timeout_preserves_cutoff_and_later_run_recovers(self):
        self.db.execute("INSERT INTO event_catalog (family, asof, checked, dates, error) VALUES (?,?,?,?,?)",
                        ("US_GDP", "2026-12-11", "2026-12-11", json.dumps(self.prior_days), None))
        with patch.object(events, "read_url", side_effect=[TimeoutError(), self.archive]) as read:
            dates, coverage = events.refresh(self.db, self.day)
            self.assertEqual(dates["US_GDP"], self.prior_days)
            self.assertEqual(coverage["US_GDP"]["fetched"], "2026-12-11")
            self.assertEqual(coverage["US_GDP"]["error"], "TimeoutError")
            events.refresh(self.db, self.day)
            self.assertEqual(read.call_count, 1)
            dates, coverage = events.refresh(self.db, self.day, recovery_window=True)
            self.assertEqual(coverage["US_GDP"]["fetched"], "2026-12-15")
            self.assertIsNone(coverage["US_GDP"]["error"])
            self.assertNotIn("2026-12-15", dates["US_GDP"])
            events.refresh(self.db, self.day, recovery_window=True)
            self.assertEqual(read.call_count, 2)

    @patch.object(events, "FAMILIES", {"US_GDP"})
    def test_cold_start_fallback_is_not_fresh_or_retried_each_hour(self):
        with patch.object(events, "read_url", side_effect=TimeoutError()) as read:
            _, first = events.refresh(self.db, self.day)
            events.refresh(self.db, self.day)
            _, later = events.refresh(self.db, self.day, recovery_window=True)
            events.refresh(self.db, self.day, recovery_window=True)
            self.assertEqual(read.call_count, 2)
            self.assertEqual(first, later)
            self.assertLess(later["US_GDP"]["fetched"], self.day.isoformat())
            self.assertEqual(later["US_GDP"]["error"], "TimeoutError")
