"""Publish and read a small public projection of the committed PAPER ledger."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import tempfile
import time
import zlib
from pathlib import Path
from urllib.request import Request, urlopen

from . import base_cost_forward, native_base_cost, storage_codec, archive, checkpoint, combination_focus, combination_research, confluence_research, mechanism_research, short_history, positive_forward, conditional_paper, coverage, foundry, indicator_research, paper_admission, research as research_engine
from . import source_incidents, return_objective
from .delivery import gh
from .panel_codec import MAX_BYTES, decode_snapshot, encode_snapshot, panel_assets


REPO = "evsayar33-oss/eaverse"
RELEASE_URL = f"https://github.com/{REPO}/releases/tag/{checkpoint.TAG}"
API = f"https://api.github.com/repos/{REPO}/releases/tags/{checkpoint.TAG}"
def short_monitor_summary(db):
    """Publish all active short-history experiments, with bounded old results."""
    current=short_history.summary(db)
    if not current.get("trials"):return current
    rows=[]
    query="""SELECT * FROM short_history_trials WHERE status IN ('observing','integrity_hold')
             UNION ALL SELECT * FROM (SELECT * FROM short_history_trials WHERE status NOT IN ('observing','integrity_hold')
                                      ORDER BY checked DESC LIMIT 500)"""
    for r in db.execute(query):
        s=json.loads(r["state"]);spec=json.loads(r["spec"]);m=s.get("metrics") or {}
        rows.append({"asset":r["asset"],"id":r["id"],"source":s["source"],"method":" + ".join(x["name"] for x in spec["rules"]),
                     "frame":spec.get("frame"),"direction":spec.get("direction"),"status":r["status"],"reason":r["reason"],
                     "registered":s["registered_date"],"observed_bars":s["observed_bars"],"target_bars":s["target_bars"],
                     "forward_net":m.get("net"),"forward_entries":m.get("entries"),"required_entries":s.get("required_entries"),
                     "forward_drawdown":m.get("drawdown"),"forward_recovery_days":m.get("max_recovery_days"),
                     "observed_through":s.get("observed_through"),"last_checked":r["checked"],"strategy":spec,
                     "research_only":True})
    current["records"]=rows
    return current


def projection(db_path, report, run_url):
    assets = report.get("assets", {})
    entries = []
    with sqlite3.connect(f"{Path(db_path).resolve().as_uri()}?mode=ro", uri=True) as db:
        db.row_factory = storage_codec.row_factory
        research = {
            "total_trials": db.execute("SELECT COUNT(*) FROM attempts WHERE version NOT LIKE 'coverage-%'").fetchone()[0],
            "coverage_debt_trials": db.execute("SELECT COUNT(*) FROM attempts WHERE version=?", (coverage.VERSION,)).fetchone()[0],
            "foundry_trials": db.execute("SELECT COUNT(*) FROM attempts WHERE version=?", (foundry.VERSION,)).fetchone()[0],
            "combination_trials": db.execute("SELECT COUNT(*) FROM attempts WHERE version=?", (combination_research.VERSION,)).fetchone()[0],
            "new_combination_trials": report.get("new_combination_trials"),
            "indicator_trials": db.execute("SELECT COUNT(*) FROM attempts WHERE version=?", (indicator_research.VERSION,)).fetchone()[0],
            "new_indicator_trials": report.get("new_indicator_trials"),
            "indicator_counts": indicator_research.counts(db),
            "all_technical_trials": db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0],
            "new_coverage_debt_trials": report.get("new_coverage_debt_trials"),
            "new_foundry_trials": report.get("new_foundry_trials"),
            "unique_strategies": db.execute("SELECT COUNT(DISTINCT id) FROM attempts WHERE version NOT LIKE 'coverage-%'").fetchone()[0],
            "total_event_trials": db.execute("SELECT COUNT(*) FROM event_trials").fetchone()[0],
            "tested_assets": db.execute("SELECT COUNT(DISTINCT asset) FROM attempts WHERE version NOT LIKE 'coverage-%'").fetchone()[0],
            "new_trials": sum(item.get("new_trials", 0) for item in assets.values()),
            "new_event_trials": sum(item.get("events", {}).get("new_trials", 0) for item in assets.values()),
            "assets": [{"asset": row[0], "total_trials": row[1],
                        "new_trials": assets.get(row[0], {}).get("new_trials", 0)}
                       for row in db.execute("SELECT asset,COUNT(*) FROM attempts WHERE version NOT LIKE 'coverage-%' GROUP BY asset ORDER BY asset")],
        }
        research["mechanism_research"]=mechanism_research.summary(db)
        research["new_mechanism_trials"]=report.get("new_mechanism_trials")
        research["short_history"]=short_monitor_summary(db)
        research["base_cost_forward"]=report.get("base_cost_forward") or base_cost_forward.summary(db)
        research["native_base_cost"]=report.get("native_base_cost") or native_base_cost.summary(db)
        research["positive_forward"]=report.get("positive_forward") or positive_forward.summary(db)
        research["role_confluence"] = confluence_research.summary(db)
        research["new_role_confluence_trials"] = report.get("new_role_confluence_trials")
        research["markets"] = report.get("markets",{})
        research["source_incidents"] = source_incidents.snapshot(db)
        research["capacity"] = report.get("capacity",{})
        research["history_summary"] = report.get("history_summary",{})
        research["paper_admission"] = report.get("paper_admission") or paper_admission.summary(db)
        research["conditional_paper"] = report.get("conditional_paper") or conditional_paper.summary(db)
        research["archived_outcomes"] = archive.outcome_counts(db)
        research["combination_focus"] = combination_focus.dashboard(db)
        research["combination_focus_slice"] = report.get("combination_focus_slice",{})
        combo_coverage = combination_research.summary(db)
        research["combination_coverage_rows"] = len(combo_coverage)
        research["combination_external_sources"] = combination_research.external_scope()
        # Keep the release projection bounded; the Actions report has the full ledger summary.
        active_assets = set(assets)
        research["combination_coverage"] = sorted(combo_coverage,
            key=lambda row: (row["asset"] not in active_assets, row["asset"], row["frame"]))[:2000]
        research["direction_count"] = db.execute("SELECT count(*) FROM direction_checks").fetchone()[0]
        comparisons = []
        for asset, key, raw in db.execute("SELECT asset,id,result FROM direction_checks ORDER BY rowid DESC LIMIT 40"):
            check = json.loads(raw)
            comparisons.append({"Varlık": asset, "Strateji": key[:12], "Aktarılan varlık": check.get("source_asset"),
                                **{mode: round(100 * check[mode]["validation"]["net"], 2)
                                   for mode in ("long", "short", "long_short")}})
        research["comparisons"] = comparisons
        for row in db.execute("""
            SELECT paper.*, paper_progress.metrics
            FROM paper LEFT JOIN paper_progress USING(sequence)
            ORDER BY paper.sequence DESC
        """):
            entry = {key: row[key] for key in ("sequence", "asset", "status", "start", "cursor", "cutoff", "cost")}
            issue = db.execute("SELECT error FROM paper_data_issues WHERE asset=?", (row["asset"],)).fetchone()
            error = assets.get(row["asset"], {}).get("paper_error") or assets.get(row["asset"], {}).get("error") or (issue[0] if issue else None)
            entry.update({
                "execution_model": ({"max_leverage": 1, "direction": "long_only", "bar": "1d"}
                                    if row["version"] == research_engine.VERSION else None),
                "spec": json.loads(row["spec"]), "policy": json.loads(row["policy"]),
                "origin": json.loads(row["origin"]), "progress": json.loads(row["metrics"]) if row["metrics"] else None,
                "result": json.loads(row["result"]) if row["result"] else None,
                "data_paused": row["status"] == "paused_integrity" or (row["status"] == "active" and bool(error)),
                "data_error": (json.loads(row["result"] or "{}").get("error") or json.loads(row["result"] or "{}").get("reason")) if row["status"]=="paused_integrity" else error if row["status"] == "active" else None,
            })
            longer = db.execute("SELECT result FROM extended_checks WHERE sequence=?", (row["sequence"],)).fetchone()
            entry["extended"] = json.loads(longer[0]) if longer else None
            entries.append(entry)
        research["return_objective"]=return_objective.summarize(db,entries)
    return {
        "schema": 1, "published_at": report["time"], "run_url": run_url,
        "entries": entries, "research": research,
    }


def publish(db, report_path):
    report = json.loads(Path(report_path).read_text())
    payload = projection(db, report, os.environ["EAVERSE_EVIDENCE_URL"])
    encoded, suffix = encode_snapshot(payload)
    digest = hashlib.sha256(encoded).hexdigest()
    name = f"paper-panel-{int(os.environ['GITHUB_RUN_NUMBER']):012}-{int(os.environ['GITHUB_RUN_ATTEMPT']):04}-{digest}{suffix}"
    print(f"PAPER_PANEL_SNAPSHOT {suffix} bytes={len(encoded)} sha256={digest}", flush=True)
    repo = checkpoint.repository()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_bytes(encoded)
        items = panel_assets(checkpoint.release())
        for attempt in range(4):
            current = next((item for item in items if item["name"] == name), None)
            if current:
                if current.get("size")!=len(encoded):
                    raise ValueError("PAPER panel size mismatch")
                if current.get("digest") and current["digest"] != f"sha256:{digest}":
                    raise ValueError("PAPER panel checksum mismatch")
                if not current.get("digest"):
                    readback=Path(tmp)/"readback"
                    readback.mkdir()
                    gh("release","download",checkpoint.TAG,"-R",repo,"--pattern",name,"--dir",str(readback))
                    remote=readback/name
                    if remote.stat().st_size!=len(encoded) or checkpoint.file_digest(remote)!=digest:
                        raise ValueError("PAPER panel readback mismatch")
                break
            if attempt == 3:
                raise RuntimeError("PAPER panel upload could not be confirmed")
            try:
                gh("release", "upload", checkpoint.TAG, str(path), "-R", repo)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                time.sleep(2 ** attempt)
            items = panel_assets(checkpoint.release())
    # All published panels remain addressable by their original name and hash.
    checkpoint.report_retention_inventory()


def read_url(url):
    request = Request(url, headers={"User-Agent": "eaverse-paper-panel/1.0", "Accept": "application/json, application/gzip"})
    with urlopen(request, timeout=12) as response:
        body = response.read(MAX_BYTES + 1)
    if len(body) > MAX_BYTES:
        raise ValueError("PAPER panel data exceeds its size limit")
    return body


def read_public():
    available = panel_assets(json.loads(read_url(API)))
    if not available:
        raise ValueError("no PAPER panel has been published")
    for item in available[:3]:
        name = item["name"]
        url = f"https://github.com/{REPO}/releases/download/{checkpoint.TAG}/{name}"
        try:
            return decode_snapshot(name, read_url(url))
        except (OSError, ValueError, EOFError, zlib.error):
            continue
    raise ValueError("PAPER snapshot could not be downloaded or validated")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="runtime/research.sqlite")
    parser.add_argument("--report", default="runtime/report.json")
    args = parser.parse_args()
    publish(args.db, args.report)
