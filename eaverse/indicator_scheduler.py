"""Research scheduling only; frozen indicator execution remains byte-identical."""
import os
import time
from . import coverage, data, foundry, research
from .indicator_research import VERSION, FRAMES, MIN_EVALUATION_BARS, PENDING, plan, warmup, targets, counts, POLICY

def run_asset(db,asset,market,bars,deadline=None):
    db.execute(coverage.SCHEMA)
    db.execute(PENDING)
    result={}
    for frame in FRAMES:
        if deadline is not None and time.monotonic()>=deadline:
            result[frame]={"status":"deferred_runtime"}
            continue
        current=bars if frame=="1d" else coverage.weekly(bars)
        args=(asset,frame,VERSION)
        key=(asset,frame,"indicator_bank",VERSION)
        row=db.execute("SELECT next_trial FROM coverage_cursor WHERE asset=? AND timeframe=? AND lane=? AND version=?",key).fetchone()
        next_position=row[0] if row else 0
        # A separate scheduler grants alternate visits to new ranks and debt.
        # Rotate the retry rank as well: one forever-undefined feature cannot
        # monopolize all retries, even when its warmup is satisfied.
        schedule_key=(asset,frame,"indicator_scheduler",VERSION)
        retry_key=(asset,frame,"indicator_retry_cursor",VERSION)
        def cursor(k):
            row=db.execute("SELECT next_trial FROM coverage_cursor WHERE asset=? AND timeframe=? AND lane=? AND version=?",k).fetchone()
            return row[0] if row else 0
        visit=cursor(schedule_key); retry_after=cursor(retry_key)
        pending=None
        if visit%2:
            pending=db.execute("""SELECT position FROM indicator_pending WHERE asset=? AND frame=? AND version=?
                                 AND required_bars<=? ORDER BY (position<?),position LIMIT 1""",(*args,len(current),retry_after)).fetchone()
        db.execute("INSERT OR REPLACE INTO coverage_cursor VALUES (?,?,?,?,?)",(*schedule_key,visit+1))
        if pending:
            db.execute("INSERT OR REPLACE INTO coverage_cursor VALUES (?,?,?,?,?)",(*retry_key,pending[0]+1))
        position=pending[0] if pending else next_position
        spec=plan(asset,frame,position)
        required=warmup(spec)+MIN_EVALUATION_BARS
        identity=research.digest([VERSION,spec])
        family=spec["rules"][0]["name"] if len(spec["rules"])==1 else "combination"
        outcome={"position":position,"id":identity,"family":family,
                 "indicators":[r["name"] for r in spec["rules"]]}
        if len(current)<required:
            db.execute("INSERT OR REPLACE INTO indicator_pending VALUES (?,?,?,?,?)",(*args,position,required))
            status="blocked_history"
        elif db.execute("SELECT 1 FROM attempts WHERE version=? AND asset=? AND id=?",(VERSION,asset,identity)).fetchone():
            status="duplicate_not_counted"
        else:
            start=warmup(spec)
            boundary=start+(len(current)-start)*3//4
            target,valid=targets(current,spec)
            if not valid.iloc[start:boundary].all() or not valid.iloc[boundary:].all():
                # Occasional zero-range or zero-volume windows are treated as
                # unavailable; do not count mostly undefined strategies as tests.
                enough=valid.iloc[start:boundary].mean()>=.8 and valid.iloc[boundary:].mean()>=.8
            else:
                enough=True
            if not enough:
                db.execute("INSERT OR REPLACE INTO indicator_pending VALUES (?,?,?,?,?)",(*args,position,required))
                status="blocked_undefined_indicator"
            else:
                train,train_path=foundry.execute(current,target,start,boundary,spec["risk"],market.cost_bps)
                validation,valid_path=foundry.execute(current,target,boundary,len(current),spec["risk"],market.cost_bps)
                evidence={"discovery":train_path,"validation":valid_path}
                evidence["sha256"]=research.digest(evidence)
                discovered={"pass":False,"metrics":train,"return_evidence":evidence,"paper_eligible":False,
                            "valid_signal_fraction":float(valid.iloc[start:boundary].mean())}
                verified={"metrics":validation,"retrospective_only":True,"paper_eligible":False,
                          "valid_signal_fraction":float(valid.iloc[boundary:].mean())}
                db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                           (VERSION,asset,identity,"indicator:"+frame+":"+family,research.canonical(spec),market.source,
                            data.fingerprint(current),current.index[-1].date().isoformat(),os.getenv("GITHUB_SHA","local"),
                            research.canonical(POLICY),research.canonical(discovered),research.canonical(verified)))
                status="evaluated"
        if pending and status not in ("blocked_history","blocked_undefined_indicator"):
            db.execute("DELETE FROM indicator_pending WHERE asset=? AND frame=? AND version=? AND position=?",(*args,position))
        if not pending:
            db.execute("INSERT OR REPLACE INTO coverage_cursor VALUES (?,?,?,?,?)",(*key,next_position+1))
        result[frame]={**outcome,"status":status,"available_bars":len(current),"required_bars":required,
                       "pending_count":db.execute("SELECT COUNT(*) FROM indicator_pending WHERE asset=? AND frame=? AND version=?",args).fetchone()[0]}
    return result

