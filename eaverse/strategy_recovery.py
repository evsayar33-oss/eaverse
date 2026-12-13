"""Versioned bounded recovery of original native technical strategies.
Never changes the frozen original attempt, PAPER or acceptance evidence.
"""
import hashlib,json,time
from pathlib import Path
import pandas as pd
from . import archive,data,mechanism_research as mech,foundry,coverage,recovery_archive,storage_codec

VERSION="historical-native-recovery-v2"
SOURCES=(mech.VERSION,foundry.VERSION)
SCHEMA="""
CREATE TABLE IF NOT EXISTS strategy_recovery_receipts(
 version TEXT,asset TEXT,original_id TEXT,original_version TEXT,
 original_snapshot TEXT,original_asof TEXT,archive_sha TEXT,
 status TEXT NOT NULL,receipt TEXT NOT NULL,
 PRIMARY KEY(version,asset,original_id,original_version));
CREATE TABLE IF NOT EXISTS strategy_recovery_source_cursor(
 version TEXT,asset TEXT,source_version TEXT,last_id TEXT NOT NULL,checked TEXT NOT NULL,
 PRIMARY KEY(version,asset,source_version));
CREATE TABLE IF NOT EXISTS strategy_recovery_retry(
 version TEXT,asset TEXT,original_id TEXT,original_version TEXT,attempts INTEGER NOT NULL,next_due INTEGER NOT NULL,
 PRIMARY KEY(version,asset,original_id,original_version));
"""

def capability():
    root=Path(__file__).parent
    h=hashlib.sha256()
    for name in ("strategy_recovery.py","exit_discovery.py","exit_policy_research.py","mechanism_research.py",
                 "foundry.py","coverage.py","surface.py","data.py","recovery_archive.py"):
        h.update(name.encode());h.update((root/name).read_bytes());h.update(b"\0")
    return VERSION+":"+h.hexdigest()

def evaluate_foundry(daily,spec,cost_bps):
    """Same native targets and sizing; change only exit/risk policy.
    This is current-vintage retrospective portfolio replay, not matched fills.
    """
    if spec["frame"] not in ("1d","1w"):raise ValueError("unrecognized foundry timeframe")
    b=daily if spec["frame"]=="1d" else coverage.weekly(daily)
    warm=foundry.warmup(spec)
    if len(b)<warm+120:return {"groups":{},"reason":"BLOCKED_HISTORY"}
    target=foundry.desired(b,spec)
    split=warm+(len(b)-warm)*3//4
    risk=dict(spec["risk"])
    policies={"original":risk,"hold_10":{**risk,"max_hold":10},
              "atr_bracket":{**risk,"stop":2.,"tp":3.},
              "atr_trail":{**risk,"trail":1.5}}
    groups={};seen=set()
    for name,policy in policies.items():
        key=json.dumps(policy,sort_keys=True)
        if key in seen:continue
        seen.add(key);stages={}
        for label,start,stop in (("early",warm,split),("late_seen",split,len(b))):
            a,_=foundry.execute(b,target,start,stop,policy,cost_bps)
            z,_=foundry.execute(b,target,start,stop,policy,2*cost_bps)
            stages[label]={"net_1x":a,"net_2x":z}
        groups[name]={"risk":policy,"stages":stages}
    valid=any(v["stages"][k]["net_1x"]["entries"]>0 for v in groups.values() for k in ("early","late_seen"))
    return {"groups":groups if valid else {},"same_entry_intent_not_same_fills":True,
            "native_executor":"foundry.execute","untouched_oos":False,"original_risk":risk}

def run(db,panel,markets,now,evaluate,*,seconds=8,max_assets=4,scan=24,max_tests=4):
    for stmt in SCHEMA.strip().split(";"):
        if stmt.strip():db.execute(stmt)
    version=capability()
    last={(a,v):c for a,v,c in db.execute("SELECT asset,source_version,checked FROM strategy_recovery_source_cursor WHERE version=?",(version,))}
    work=sorted(((a,v) for a in panel for v in SOURCES),key=lambda p:(last.get(p,""),p))
    deadline=time.monotonic()+seconds;epoch=int(now.timestamp())
    stats={"scanned":0,"measured":0,"blocked_archive":0,"blocked_data":0,"no_trade":0,"retry_deferred":0}
    tests=0;archive_attempted=False
    for asset,source_version in work[:max_assets]:
        if time.monotonic()>=deadline or tests>=max_tests:break
        row=db.execute("SELECT last_id FROM strategy_recovery_source_cursor WHERE version=? AND asset=? AND source_version=?",(version,asset,source_version)).fetchone()
        cursor=row[0] if row else ""
        rows=list(db.execute("SELECT * FROM attempts WHERE version=? AND asset=? AND id>? ORDER BY id LIMIT ?",(source_version,asset,cursor,scan)))
        if not rows:cursor=""
        for r in rows:
            if time.monotonic()>=deadline or tests>=max_tests:break
            previous_cursor=cursor;cursor=r["id"];stats["scanned"]+=1
            key=(version,asset,r["id"],r["version"])
            prev=db.execute("SELECT status FROM strategy_recovery_receipts WHERE version=? AND asset=? AND original_id=? AND original_version=?",key).fetchone()
            if prev and prev[0] in ("MEASURED_EXPLORATORY","NO_ENTRY_PATH"):continue
            retry=db.execute("SELECT attempts,next_due FROM strategy_recovery_retry WHERE version=? AND asset=? AND original_id=? AND original_version=?",key).fetchone()
            if retry and retry[1]>epoch:stats["retry_deferred"]+=1;continue
            summary=archive.technical_summary(r) if r["policy"] else json.loads(r["discovered"])
            outcome=summary.get("outcome")
            if outcome not in archive.NEGATIVE+("no_trade_evidence",):continue
            arc=summary.get("archive")
            result={"original_outcome":outcome,"source_version":source_version,"capability":version,
                    "research_only":True,"untouched_oos":False}
            spec_text=r["spec"]
            if not spec_text and arc and outcome!="no_trade_evidence":
                if archive_attempted:
                    cursor=previous_cursor;break
                archive_attempted=True
                try:
                    restored=recovery_archive.restore(db,arc,(r["version"],asset,r["id"]))
                    if any(restored[k]!=r[k] for k in ("snapshot","asof","code")):raise ValueError("archive provenance mismatch")
                    spec_text=restored["spec"];result["verified_archive_spec"]=True
                except Exception as exc:result["archive_error"]=f"{type(exc).__name__}: {exc}"[:250]
            if outcome=="no_trade_evidence":
                stats["no_trade"]+=1;status="NO_ENTRY_PATH"
            elif not spec_text:
                status="BLOCKED_ARCHIVE_SPEC";stats["blocked_archive"]+=1
            else:
                spec=json.loads(spec_text);bars=panel[asset];cutoff=pd.Timestamp(r["asof"])
                if bars.index.tz is not None and cutoff.tzinfo is None:cutoff=cutoff.tz_localize(bars.index.tz)
                if bars.index.tz is None and cutoff.tzinfo is not None:cutoff=cutoff.tz_localize(None)
                bars=bars.loc[bars.index<=cutoff]
                if len(bars)<600:
                    status="BLOCKED_HISTORY";stats["blocked_data"]+=1
                else:
                    tests+=1
                    try:
                        adapter=evaluate_foundry if source_version==foundry.VERSION else evaluate
                        measurement=adapter(bars,spec,markets[asset].cost_bps)
                        result["measurement"]=measurement;result["replay_snapshot"]=data.fingerprint(bars)
                        status="MEASURED_EXPLORATORY" if measurement.get("groups") else "BLOCKED_NO_COMPLETE_PATH"
                        stats["measured"]+=int(status=="MEASURED_EXPLORATORY")
                    except Exception as exc:
                        status="BLOCKED_EXECUTION";result["error"]=f"{type(exc).__name__}: {exc}"[:250]
            db.execute("INSERT OR REPLACE INTO strategy_recovery_receipts VALUES(?,?,?,?,?,?,?,?,?)",
                (*key,r["snapshot"],r["asof"],arc,status,storage_codec.pack(json.dumps(result,sort_keys=True,allow_nan=False))))
            attempts=(retry[0] if retry else 0)+1
            delay=min(30,2**min(attempts-1,5))*86400
            db.execute("INSERT OR REPLACE INTO strategy_recovery_retry VALUES(?,?,?,?,?,?)",(*key,attempts,epoch+delay))
        db.execute("INSERT OR REPLACE INTO strategy_recovery_source_cursor VALUES(?,?,?,?,?)",(version,asset,source_version,cursor,now.isoformat()))
    return {"version":version,"scope":"native mechanism and foundry negatives; other engines require original adapters",
            "this_run":stats,"total_receipts":db.execute("SELECT count(*) FROM strategy_recovery_receipts WHERE version=?",(version,)).fetchone()[0],
            "all_version_receipts":db.execute("SELECT count(*) FROM strategy_recovery_receipts").fetchone()[0],
            "research_only":True,"original_records_changed":False}
