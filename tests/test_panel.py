import gzip
import hashlib
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from streamlit.testing.v1 import AppTest

from eaverse import data, engine, indicator_research, metrics, panel, panel_codec, research
from scripts import paper_incident_audit
from test_research import market_frame


class PanelTests(unittest.TestCase):
    @staticmethod
    def asset_name(run, content, suffix):
        return f"paper-panel-{run:012}-0001-{hashlib.sha256(content).hexdigest()}{suffix}"

    def test_large_snapshot_is_lossless_and_small_snapshot_stays_legacy(self):
        small = {"schema": 1, "entries": [], "research": {}}
        raw, suffix = panel.encode_snapshot(small)
        self.assertEqual(suffix, ".json")
        self.assertEqual(panel.decode_snapshot(self.asset_name(1, raw, suffix), raw), small)
        large = {
            "schema": 1,
            "entries": [{"sequence": 91, "status": "active", "result": {"memo": "önceki" * 1000}}],
            "research": {
                "conditional_paper": {"decisions": [{"id": "kept"}]},
                "combination_coverage": [{"asset": "BIST:DMRGD.IS"}],
            },
        }
        with patch.object(panel_codec, "MAX_BYTES", 1024):
            packed, suffix = panel.encode_snapshot(large)
            self.assertEqual(suffix, ".json.gz")
            self.assertLessEqual(len(packed), 1024)
            self.assertEqual(panel.encode_snapshot(large), (packed, suffix))
            self.assertEqual(panel.decode_snapshot(self.asset_name(2, packed, suffix), packed), large)

    def test_bad_new_snapshots_fall_back_to_last_valid_legacy_panel(self):
        good, old_suffix = panel.encode_snapshot({"schema": 1, "entries": [{"sequence": 90}]})
        old = self.asset_name(80, good, old_suffix)
        truncated = gzip.compress(b"{}")[:-3]
        corrupt = self.asset_name(82, truncated, ".json.gz")
        oversize = gzip.compress(b"x" * 4096)
        huge = self.asset_name(81, oversize, ".json.gz")
        assets = [{"name": n, "state": "uploaded"} for n in (old, huge, corrupt)]
        content = {corrupt: truncated, huge: oversize, old: good}
        def reader(url):
            return json.dumps({"assets": assets}).encode() if url == panel.API else content[url.rsplit("/", 1)[1]]
        with patch.object(panel_codec, "MAX_DECODED_BYTES", 256), patch.object(panel, "read_url", side_effect=reader):
            self.assertEqual(panel.read_public()["entries"], [{"sequence": 90}])
        with self.assertRaisesRegex(ValueError, "checksum"):
            panel.decode_snapshot(old, good + b" ")

    def test_incident_audit_reads_latest_compressed_snapshot(self):
        old, suffix = panel.encode_snapshot({"schema": 1, "entries": []})
        old_name = self.asset_name(80, old, suffix)
        obj = {"schema": 1, "entries": [{"sequence": 91, "asset": "US:TEST", "status": "active",
                                         "data_paused": True, "progress": {"bars": 3}}],
               "run_url": "newest"}
        new = gzip.compress(json.dumps(obj).encode(), mtime=0)
        new_name = self.asset_name(81, new, ".json.gz")
        meta = {"assets": [{"name": old_name, "size": len(old)}, {"name": new_name, "size": len(new)}]}
        def download(args, check):
            self.assertTrue(check)
            self.assertEqual(args[args.index("--pattern") + 1], new_name)
            (Path(args[args.index("--dir") + 1]) / new_name).write_bytes(new)
        output = StringIO()
        with patch.dict("os.environ", {"GITHUB_REPOSITORY": "test/repo"}), \
             patch.object(paper_incident_audit.subprocess, "check_output", return_value=json.dumps(meta)), \
             patch.object(paper_incident_audit.subprocess, "run", side_effect=download), redirect_stdout(output):
            paper_incident_audit.main()
        self.assertIn('"run_url": "newest"', output.getvalue())
        self.assertIn('"active_issues": 1', output.getvalue())
        self.assertIn('"sequence": 91', output.getvalue())

    def test_panel_publication_preserves_history_and_verifies_remote_size(self):
        payload={"schema":1,"entries":[]}
        encoded,suffix=panel.encode_snapshot(payload)
        name=self.asset_name(128,encoded,suffix)
        items=[{"name":name,"size":len(encoded),"digest":"sha256:"+hashlib.sha256(encoded).hexdigest()}]
        items.extend({"name":self.asset_name(i,encoded,suffix),"size":len(encoded)} for i in range(120,124))
        with tempfile.TemporaryDirectory() as work:
            report=Path(work)/"report.json";report.write_text("{}")
            with patch.dict("os.environ",{"GITHUB_RUN_NUMBER":"128","GITHUB_RUN_ATTEMPT":"1","EAVERSE_EVIDENCE_URL":"run"}),patch.object(panel,"projection",return_value=payload),patch.object(panel.checkpoint,"repository",return_value="owner/repo"),patch.object(panel.checkpoint,"release",return_value={"assets":items}),patch.object(panel,"gh") as gh:
                panel.publish("unused",report)
                gh.assert_not_called()
                items[0]["size"]+=1
                with self.assertRaisesRegex(ValueError,"size mismatch"):
                    panel.publish("unused",report)
                gh.assert_not_called()

    def test_encode_rejects_oversize_decoded_or_transfer(self):
        large = {"schema": 1, "entries": ["x" * 4096]}
        with patch.object(panel_codec, "MAX_DECODED_BYTES", 512):
            with self.assertRaisesRegex(ValueError, "decoded"):
                panel.encode_snapshot(large)
        with patch.object(panel_codec, "MAX_BYTES", 16):
            with self.assertRaisesRegex(ValueError, "transfer"):
                panel.encode_snapshot(large)

    def test_counters_include_archived_keys_and_render_without_paper(self):
        with tempfile.TemporaryDirectory() as work:
            db_path = Path(work) / "test.sqlite"
            with engine.connect(db_path) as db:
                for asset, key in [("US:A", "one"), ("US:B", "one"), ("US:B", "two")]:
                    db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                               ("v1", asset, key, "sma", "", "", "", "", "", "", "{}"))
            snapshot = panel.projection(db_path, {
                "time": datetime.now(UTC).isoformat(),
                "assets": {"US:B": {"new_trials": 2, "events": {"new_trials": 0}}},
            }, "https://example.org/run")
            counters = snapshot["research"]
            self.assertEqual((counters["total_trials"], counters["unique_strategies"],
                              counters["tested_assets"], counters["new_trials"]), (3, 2, 2, 2))
            feed = Path(work) / "panel.json"
            feed.write_text(json.dumps(snapshot))
            with patch.dict("os.environ", {"EAVERSE_DASHBOARD_FILE": str(feed)}):
                app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
                self.assertFalse(app.exception)
                self.assertEqual(app.radio[0].value, "Özet")
                app.radio[0].set_value("Ayrıntılı araştırma").run()
                self.assertFalse(app.exception)
                self.assertEqual(app.metric[0].value, "3")
                self.assertIn("2 teknik", app.success[0].value)

    def test_capital_usage_is_signed_and_does_not_infer_from_returns(self):
        result = metrics.capital_usage([1., 0., -.5, -2.])
        self.assertEqual(result["time_in_market"], .75)
        self.assertEqual(result["mean_gross_exposure"], .875)
        self.assertEqual(result["mean_unallocated_notional_proxy"], .375)
        self.assertEqual(result["long_fraction"], .25)
        self.assertEqual(result["short_fraction"], .5)
        self.assertIsNone(metrics.capital_usage([float("nan")])["time_in_market"])
        self.assertIsNone(metrics.capital_usage([])["time_in_market"])

    def test_trade_statistics_include_explicit_exit_fees(self):
        returns = pd.Series([0.10, -0.02, -0.05, -0.01, 0.0])
        weights = pd.Series([1.0, 0.0, 1.0, 0.0, 0.0])
        result = metrics.describe(returns, weights, 365)
        win, loss = 1.10 * 0.98 - 1, 0.95 * 0.99 - 1
        self.assertAlmostEqual(result["trade_win_rate"], 0.5)
        self.assertAlmostEqual(result["trade_expectancy"], (win + loss) / 2)
        self.assertAlmostEqual(result["profit_factor"], win / -loss)
        self.assertIsNone(result["sharpe"])

    def test_dashboard_reads_partial_progress_and_frozen_legacy_backtest(self):
        bars = market_frame()
        spec = next(research.catalog())
        anchor, cutoff, start = (engine.date(bars.index[i]) for i in (0, 399, 401))
        with tempfile.TemporaryDirectory() as work:
            db_path = Path(work) / "test.sqlite"
            with engine.connect(db_path) as db:
                db.execute(
                    """INSERT INTO paper(asset,spec,cost,start,anchor,cutoff,digest,version,policy,origin,status)
                       VALUES (?,?,?,?,?,?,?,?,?,?,'active')""",
                    ("CRYPTO:BTC-USD", research.canonical(spec), 35, start, anchor, cutoff,
                     data.fingerprint(bars.iloc[:400]), research.VERSION, research.canonical(research.POLICY),
                     json.dumps({"id": "test", "discovery": {"net": 0.12,
                                 "start": "2024-01-01", "end": "2025-01-01"},
                                 "validation": {"net": 0.20}})),
                )
                engine.advance_paper(db, "CRYPTO:BTC-USD", bars.iloc[:403])
            snapshot = panel.projection(
                db_path, {"time": datetime.now(UTC).isoformat(), "assets": {}}, "https://example.org/run"
            )
            paper = snapshot["entries"][0]
            self.assertEqual(paper["progress"]["bars"], 1)
            self.assertEqual(len(paper["progress"]["curve"]), 2)
            self.assertEqual(paper["progress"]["curve"][-1]["date"], paper["cursor"])
            self.assertNotIn("pass", paper["progress"]["stats"])
            self.assertEqual(paper["origin"]["discovery"]["net"], 0.12)
            feed = Path(work) / "paper.json"
            feed.write_text(json.dumps(snapshot))
            with patch.dict("os.environ", {"EAVERSE_DASHBOARD_FILE": str(feed)}):
                app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
                self.assertFalse(app.exception)
                self.assertEqual(app.radio[0].value, "Özet")
                self.assertEqual(app.metric[0].label, "Yeni gerçek test")
                self.assertEqual(app.metric[4].label, "Aktif PAPER")
                self.assertEqual(app.metric[4].value, "1")
                app.radio[0].set_value("Ayrıntılı araştırma").run()
                self.assertFalse(app.exception)
                self.assertEqual([tab.label for tab in app.tabs], ["Güncel PAPER", "İzleme öncesi backtest"])
                discovery = next(d.value for d in app.dataframe if "Keşif net" in d.value.columns)
                self.assertIn("+12,00%", discovery["Keşif net"].values)
                history = next(d.value for d in app.dataframe if "Süre" in d.value.columns and
                               any("366 takvim günü" in str(v) for v in d.value["Süre"]))
                self.assertIn("366 takvim günü", history.iloc[0]["Süre"])
                self.assertEqual(history.iloc[1]["Süre"], "Kayıt yok")
                self.assertEqual(paper["execution_model"]["max_leverage"], 1)
                self.assertTrue(any("Kaldıraç: en fazla 1×" in item.value for item in app.info))
                self.assertIn("Net getiri", [item.label for item in app.metric])
                self.assertEqual(snapshot["research"]["total_trials"], 0)
                self.assertEqual(app.metric[0].value, "0")

    def test_advanced_trials_and_persistent_error_are_visible(self):
        with tempfile.TemporaryDirectory() as work:
            db_path = Path(work) / "test.sqlite"
            with engine.connect(db_path) as db:
                for version in ("1", "coverage-1", "coverage-2"):
                    db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                               (version, "US:A", "one", "sma", "", "", "", "", "", "", "{}"))
                db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
                           (indicator_research.VERSION, "US:A", "two", "indicator:1d:ichimoku",
                            "", "", "", "", "", "", "{}"))
                db.execute("""INSERT INTO paper(asset,spec,cost,start,anchor,cutoff,digest,version,policy,origin,status)
                              VALUES(?,?,?,?,?,?,?,?,?,?,'active')""",
                           ("US:A", "{}", 10, "2026-11-23", "2025-01-01", "2026-11-20", "digest",
                            research.VERSION, research.canonical(research.POLICY), "{}"))
                db.execute("INSERT INTO paper_data_issues VALUES (?,?)", ("US:A", "frozen history mismatch"))
            snapshot = panel.projection(db_path, {"time": datetime.now(UTC).isoformat(), "assets": {},
                                                   "new_coverage_debt_trials": 1, "new_foundry_trials": 1,
                                                   "new_indicator_trials": 1},
                                        "https://example.org/run")
            counters = snapshot["research"]
            self.assertEqual(counters["total_trials"], 1)
            self.assertEqual(counters["all_technical_trials"], 4)
            self.assertEqual(counters["indicator_trials"], 1)
            self.assertEqual(counters["indicator_counts"][0], {"indicator":"ichimoku","daily":1,"weekly":0,"total":1})
            self.assertEqual(counters["coverage_debt_trials"], 1)
            self.assertEqual(counters["foundry_trials"], 1)
            self.assertTrue(snapshot["entries"][0]["data_paused"])
            self.assertEqual(snapshot["entries"][0]["data_error"], "frozen history mismatch")
