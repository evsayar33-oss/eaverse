"""Bounded recovery queue for historical mechanism experiments.
Read-only against attempts, PAPER and archives; current-vintage replay only.
"""
import json
import time
import pandas as pd
from . import archive,data,mechanism_research as mech, recovery_archive, storage_codec

VERSION="historical-mechanism-recovery-v1"
SCHEMA="""
CREATE TABLE IF NOT EXISTS strategy_recovery_cursor(
 version TEXT,asset TEXT,last_id TEXT NOT NULL,checked TEXT NOT NULL,
 PRIMARY KEY(version,asset));
CREATE TABLE IF NOT EXISTS strategy_recovery_receipts(
 version TEXT,asset TEXT,original_id TEXT,original_version TEXT,
 original_snapshot TEXT,original_asof TEXT,archive_sha TEXT,
 status TEXT NOT NULL,receipt TEXT NOT NULL,
 PRIMARY KEY(version,asset,original_id,original_version));
"""

def run(db,panel,markets,now,evaluate,*,seconds=8,max_assets=4,scan=24,max_tests=4):
    # Avoid executescript: it implicitly commits the surrounding transaction.
    for stmt in SCHEMA.strip().split(";"):
        if stmt.strip():db.execute(stmt)
    last=dict(db.execute("SELECT asset,checked FROM strategy_recovery_cursor WHERE version=?",(VERSION,)))
    deadline=time.monotonic()+seconds
    stats={"scanned":0,"measured":0,"blocked_archive":0,"blocked_data":0,"no_trade":0}
    tests=0; archive_attempted=False
    for asset in sorted(panel,key=lambda a:(last.get(a,""),a))[:max_assets]:
        if time.monotonic()>=deadline or tests>=max_tests:break
        row=db.execute("SELECT last_id FROM strategy_recovery_cursor WHERE version=? AND asset=?",(VERSION,asset)).fetchone()
        cursor=row[0] if row else ""
        rows=list(db.execute("SELECT * FROM attempts WHERE version=? AND asset=? AND id>? ORDER BY id LIMIT ?",(mech.VERSION,asset,cursor,scan)))
        if not rows:
            cursor="" # rescan for new keys; existing receipts prevent repeated measured work
        for r in rows:
            if time.monotonic()>=deadline or tests>=max_tests:break
            cursor=r["id"];stats["scanned"]+=1
            prev=db.execute("SELECT status FROM strategy_recovery_receipts WHERE version=? AND asset=? AND original_id=? AND original_version=?",(VERSION,asset,r["id"],r["version"])).fetchone()
            if prev and prev[0] in ("MEASURED_EXPLORATORY","NO_ENTRY_PATH"):continue
            summary=archive.technical_summary(r) if r["policy"] else json.loads(r["discovered"])
            outcome=summary.get("outcome")
            if outcome not in archive.NEGATIVE+("no_trade_evidence",):continue
            arc=summary.get("archive")
            result={"original_outcome":outcome,"research_only":True,"untouched_oos":False}
            spec_text=r["spec"]
            if not spec_text and arc and outcome!="no_trade_evidence" and not archive_attempted:
                archive_attempted=True
                try:
                    restored=recovery_archive.restore(db,arc,(r["version"],asset,r["id"]))
                    if any(restored[k]!=r[k] for k in ("snapshot","asof","code")):
                        raise ValueError("archive provenance mismatch")
                    spec_text=restored["spec"]
                    result["verified_archive_spec"]=True
                except Exception as exc:
                    result["archive_error"]=f"{type(exc).__name__}: {exc}"[:250]
            if outcome=="no_trade_evidence":
                stats["no_trade"]+=1
                status="NO_ENTRY_PATH"
            elif not spec_text:
                status="BLOCKED_ARCHIVE_SPEC"
                stats["blocked_archive"]+=1
            else:
                spec=json.loads(spec_text)
                bars=panel[asset]
                cutoff=pd.Timestamp(r["asof"])
                if bars.index.tz is not None and cutoff.tzinfo is None:cutoff=cutoff.tz_localize(bars.index.tz)
                if bars.index.tz is None and cutoff.tzinfo is not None:cutoff=cutoff.tz_localize(None)
                bars=bars.loc[bars.index<=cutoff]
                if len(bars)<600:
                    status="BLOCKED_HISTORY";stats["blocked_data"]+=1
                else:
                    tests+=1
                    try:
                        measurement=evaluate(bars,spec,markets[asset].cost_bps)
                        result["measurement"]=measurement
                        result["replay_snapshot"]=data.fingerprint(bars)
                        status="MEASURED_EXPLORATORY" if measurement.get("groups") else "BLOCKED_NO_COMPLETE_PATH"
                        stats["measured"]+=int(status=="MEASURED_EXPLORATORY")
                    except Exception as exc:
                        status="BLOCKED_EXECUTION"
                        result["error"]=f"{type(exc).__name__}: {exc}"[:250]
            db.execute("INSERT OR REPLACE INTO strategy_recovery_receipts VALUES(?,?,?,?,?,?,?,?,?)",
                (VERSION,asset,r["id"],r["version"],r["snapshot"],r["asof"],arc,status,storage_codec.pack(json.dumps(result,sort_keys=True,allow_nan=False))))
        db.execute("INSERT OR REPLACE INTO strategy_recovery_cursor VALUES(?,?,?,?)",(VERSION,asset,cursor,now.isoformat()))
    return {"version":VERSION,"scope":"native mechanism historical negatives; verified archived specs restored on demand; other engines not yet integrated",
            "this_run":stats,"total_receipts":db.execute("SELECT count(*) FROM strategy_recovery_receipts WHERE version=?",(VERSION,)).fetchone()[0],
            "research_only":True,"original_records_changed":False}
