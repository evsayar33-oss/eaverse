import os
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from eaverse import base_cost, checkpoint, data, delivery, engine, research


def market_frame(size=800):
    rng = np.random.default_rng(847)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.017, size)))
    return pd.DataFrame({
        "open": close * 0.999, "high": close * 1.02, "low": close * 0.98,
        "close": close, "volume": rng.integers(10, 5000, size),
    }, index=pd.date_range("2023-01-01", periods=size))


class ResearchTests(unittest.TestCase):
    def test_adjusted_ohlc_roundoff_is_accepted_without_changing_prices(self):
        bars = market_frame()
        bars.loc[bars.index[0], "high"] = bars.loc[bars.index[0], "open"] * (1 - 2e-16)
        bars.loc[bars.index[1], "low"] = bars.loc[bars.index[1], "close"] * (1 + 2e-16)
        bars.loc[bars.index[0], "high"] = bars.loc[bars.index[0], ["open", "close", "low"]].max() * (1 - 2e-16)
        bars.loc[bars.index[1], "low"] = bars.loc[bars.index[1], ["open", "close", "high"]].min() * (1 + 2e-16)
        original = bars.copy()
        pd.testing.assert_frame_equal(data.validate(bars, bars.index), original.astype(float))
        bad = bars.copy()
        bad.loc[bad.index[0], "high"] *= 0.99
        with self.assertRaisesRegex(ValueError, "inconsistent candle high"):
            data.validate(bad, bad.index)

    def test_directional_returns_use_next_eligible_open(self):
        bars = market_frame(6)
        bars["open"] = [100., 200., 200., 180., 180., 180.]
        bars["high"] = bars.open
        spec = {"rules": [["ema", 5]], "vote": 1, "sizing": "full", "confirmation": 1}
        signal = pd.Series(False, index=bars.index)
        result = research.direction_check(bars, signal.astype(float), spec, {("ema", 5): signal},
                                          bars.index[:4], bars.index[3:], 0, 365)
        for mode in ("short", "long_short"):
            self.assertAlmostEqual(result[mode]["discovery"]["net"], .1 - .05 / 365)
        self.assertEqual(result["long"]["discovery"]["net"], 0)

    def test_catalog_has_unique_strategy_combinations(self):
        specs = list(research.catalog())
        self.assertEqual(len(specs), 34_636)
        self.assertEqual(len({research.digest(spec) for spec in specs}), len(specs))
        initial = research.choose("CRYPTO:BTC-USD", set(), {}, 12)
        self.assertEqual({len(spec["rules"]) for _, spec in initial}, {1, 2, 3})
        old = {key for key, _ in initial}
        self.assertTrue(old.isdisjoint(key for key, _ in research.choose("CRYPTO:BTC-USD", old, {}, 12)))

    def test_signals_do_not_change_when_future_closes_change(self):
        bars = market_frame()
        changed = bars.copy()
        changed.iloc[-200:, :4] *= 4
        start = research.features(bars)
        end = research.features(changed)
        for key in start:
            pd.testing.assert_series_equal(start[key].iloc[:-200], end[key].iloc[:-200])

    def test_simulation_executes_after_signal_and_charges_round_trip(self):
        bars = market_frame(5)
        bars["open"] = [100.0, 200.0, 220.0, 220.0, 220.0]
        desired = pd.Series([1.0, 0.0, 0.0, 0.0, 0.0], index=bars.index)
        net, trades, _ = research.simulation(bars, desired, bars.index[0], bars.index[-1], 100)
        self.assertAlmostEqual((1 + net).prod(), 1.1 * 0.99 ** 2)
        self.assertEqual(trades, 1)
        self.assertEqual(net.iloc[0], 0.0)

    def test_baseline_paper_observes_same_cost_case_without_changing_original_gate(self):
        bars = market_frame(8)
        bars["open"] = [100.0] * len(bars)
        desired = pd.Series(1.0, index=bars.index)
        start, stop = bars.index[0], bars.index[-1]
        baseline = base_cost.baseline_paper_review(bars, desired, start, stop, 100)
        stressed, _, _ = research.paper_metrics(bars, desired, start, stop, 100, 1, final=False)
        self.assertAlmostEqual(baseline["baseline_1x"]["net"], .99 ** 2 - 1)
        self.assertAlmostEqual(stressed["net"], .98 ** 2 - 1)
        self.assertFalse(baseline["trade_authorized"])
        self.assertNotIn("pass", baseline)

    def test_discovery_records_1x_lead_even_when_existing_2x_gate_rejects(self):
        bars = market_frame()
        market = data.MARKETS[0]
        now = datetime.now(UTC)
        measured = {"pass": True, "net": .04, "drawdown": .07}
        with engine.connect(":memory:") as db, patch.object(
            research, "history_metrics", return_value={"pass": False}
        ), patch.object(base_cost, "baseline_history_review", return_value=measured), patch.object(
            base_cost, "independent_audit", return_value="no_trades"
        ):
            result = engine.discover(db, "CRYPTO:BTC-USD", market, bars, now, 3)
            self.assertIsNone(result["candidate"])
            self.assertEqual(result["research_cost_review"]["validation_measured"], 3)
            review = result["research_cost_review"]["candidate"]
            self.assertEqual(review["status"], "BASE_COST_DISCOVERY_VALIDATION_LEAD_NOT_VERIFIED")
            self.assertFalse(review["stress_2x_validation_pass"])
            self.assertFalse(review["trade_authorized"])
            self.assertIsNone(db.execute("SELECT validated FROM attempts WHERE id=?", (review["id"],)).fetchone()[0])
            self.assertEqual(db.execute("SELECT count(*) FROM paper").fetchone()[0], 0)

    def test_missing_or_invalid_completed_bar_fails_source_validation(self):
        bars = market_frame()
        self.assertEqual(len(data.validate(bars, bars.index)), 800)
        with self.assertRaisesRegex(ValueError, "1 missing"):
            data.validate(bars.drop(bars.index[4]), bars.index)

    def test_two_failures_are_one_event_until_recovery(self):
        with engine.connect(":memory:") as db:
            for error in ["first", "second", "third", None, "first", "second"]:
                engine.health(db, "asset", error)
            self.assertEqual([row["id"] for row in db.execute("SELECT id FROM outbox ORDER BY id")],
                             ["data:asset:1", "data:asset:2"])

    def test_restored_sqlite_does_not_retest_the_same_spec(self):
        bars = market_frame()
        market = data.MARKETS[0]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.sqlite"
            with engine.connect(path) as db, db:
                first = engine.discover(db, "BTC", market, bars, datetime.now(UTC), 3)
                self.assertEqual(first["total_trials"], 3)
            with engine.connect(path) as db, db:
                engine.discover(db, "BTC", market, bars, datetime.now(UTC), 3)
                rows = list(db.execute("SELECT DISTINCT id FROM attempts"))
            self.assertEqual(len(rows), 6)

    def test_paper_freeze_cursor_and_revisions(self):
        bars = market_frame()
        spec = next(research.catalog())
        anchor, cutoff, start = (engine.date(bars.index[i]) for i in (0, 399, 401))
        with engine.connect(":memory:") as db:
            db.execute(
                """INSERT INTO paper(asset,spec,cost,start,anchor,cutoff,digest,version,policy,origin,status)
                   VALUES (?,?,?,?,?,?,?,?,?,?,'active')""",
                ("BTC", research.canonical(spec), 35, start, anchor, cutoff,
                 data.fingerprint(bars.iloc[:400]), research.VERSION, research.canonical(research.POLICY),
                 research.canonical({"id": "test"})),
            )
            self.assertEqual(engine.advance_paper(db, "BTC", bars.iloc[:400])["status"], "waiting_for_next_open")
            self.assertEqual(engine.advance_paper(db, "BTC", bars.iloc[:450])["bars"], 48)
            revised = bars.copy()
            revised.iloc[410, 0] *= 1.01
            with self.assertRaisesRegex(ValueError, "previously observed"):
                engine.advance_paper(db, "BTC", revised)
            result = engine.advance_paper(db, "BTC", bars)
            self.assertEqual(result["bars"], research.PAPER_BARS)
            self.assertEqual(result["status"], "paper_gate_failed")
            self.assertIsNone(engine.advance_paper(db, "BTC", bars))

    def test_delivery_preserves_order_across_bounded_batches(self):
        with engine.connect(":memory:") as db:
            for idx in range(25):
                engine.enqueue(db, f"event-{idx}", "market observation")
            with patch.object(delivery, "telegram", return_value="telegram:42") as send:
                delivery.deliver(db)
                self.assertEqual(send.call_count, 20)
                self.assertEqual(
                    [row["id"] for row in db.execute("SELECT id FROM outbox WHERE receipt IS NULL ORDER BY rowid")],
                    [f"event-{idx}" for idx in range(20, 25)],
                )
                delivery.deliver(db)
            self.assertEqual(send.call_count, 25)

    def test_checkpoint_and_receipts_do_not_reset_after_retry(self):
        with engine.connect(":memory:") as db:
            engine.enqueue(db, "incident", "actionable")
            with patch.object(delivery, "telegram", return_value="telegram:42") as send:
                delivery.deliver(db)
                delivery.deliver(db)
            self.assertEqual(send.call_count, 1)
            self.assertEqual(db.execute("SELECT receipt FROM outbox").fetchone()[0], "telegram:42")
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(checkpoint, "assets", return_value=[]), patch.dict(os.environ, {"EAVERSE_BOOTSTRAP": "false"}):
                with self.assertRaisesRegex(RuntimeError, "checkpoint is missing"):
                    checkpoint.restore(Path(directory) / "state.sqlite")


if __name__ == "__main__":
    unittest.main()
