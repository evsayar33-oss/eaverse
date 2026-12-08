import json
import sqlite3
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from eaverse import conditional_paper, coverage_forward, forward_priority


NOW = datetime(2026, 12, 8, 12, tzinfo=UTC)
REASON = 'fewer than 600 completed bars; prospective research only'


class ExactShortHistoryPriority(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript(conditional_paper.SCHEMA)
        coverage_forward.initialize(self.db)
        self.market = SimpleNamespace(source='yahoo', cost_bps=25, calendar='XNYS')
        dates = pd.date_range(end='2026-12-07', periods=405)
        price = 100 + np.sin(np.arange(len(dates)) / 15) * 4
        self.bars = pd.DataFrame(dict(open=price, high=price*1.01, low=price*.99,
                                      close=price, volume=10000), index=dates)

    def add(self, asset, *, reason=REASON, source='yahoo', state='queued'):
        coverage_forward.enqueue(self.db, asset, '1d', 0)
        row = self.row(asset)
        self.db.execute("""INSERT INTO native_paper_candidates
            (asset,version,id,source,family,asof,initial,status,reason)
            VALUES (?,?,?,?,?,?,?,?,?)""", (asset,row['version'],row['id'],source,'indicator',
                '2026-12-01','{}','waiting_source',reason))
        self.db.execute('UPDATE independent_forward_trials SET status=? WHERE asset=?', (state,asset))

    def row(self, asset):
        return self.db.execute('SELECT * FROM independent_forward_trials WHERE asset=?',(asset,)).fetchone()

    def cycle(self, assets):
        return forward_priority.run(self.db, dict.fromkeys(assets,self.bars),
                                    dict.fromkeys(assets,self.market), {}, {}, NOW)

    def test_exact_registration_is_future_only_and_does_not_change_paper_queue(self):
        asset='US:BKDV'
        self.add(asset)
        before=tuple(self.db.execute('SELECT * FROM native_paper_candidates').fetchone())
        with patch.dict('os.environ', {'GITHUB_ACTIONS':'false'}):
            self.assertEqual(self.cycle([asset]), {'active':1})
            self.assertEqual(self.cycle([asset]), {})
        row=self.row(asset); state=json.loads(row['state'])
        self.assertEqual(state['registered_date'],'2026-12-08')
        self.assertEqual(state['data_through'],'2026-12-07')
        self.assertEqual(state['observed_bars'],0)
        self.assertTrue(state['research_only'])
        self.assertFalse(state['paper_approved'])
        self.assertFalse(state['live_allowed'])
        self.assertEqual(tuple(self.db.execute('SELECT * FROM native_paper_candidates').fetchone()),before)

    def test_unrelated_provider_missing_and_terminal_rows_are_untouched(self):
        self.add('US:TRANSPORT', reason='Yahoo returned no history')
        self.add('US:OTHER_SOURCE',source='coinbase')
        self.add('US:FINISHED',state='positive')
        self.add('US:NO_BARS')
        self.assertEqual(self.cycle(['US:TRANSPORT','US:OTHER_SOURCE','US:FINISHED']),{})
        self.assertIsNone(self.row('US:NO_BARS')['checked'])

    def test_bounded_attempts_and_no_repeat_for_a_waiting_row_on_same_day(self):
        assets=[f'US:TEST{i}' for i in range(5)]
        for asset in assets:
            self.add(asset)
        with patch.object(coverage_forward,'prepared',
                          side_effect=conditional_paper.Waiting('waiting_history','undefined')):
            self.assertEqual(self.cycle(assets),{'waiting_history':4})
            self.assertEqual(self.cycle(assets),{'waiting_history':1})
            self.assertEqual(self.cycle(assets),{})
        self.assertEqual(self.db.execute('SELECT count(*) FROM independent_forward_trials').fetchone()[0],5)
