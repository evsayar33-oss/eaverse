"""Prospective evidence lane for already dual-positive, data/trade-starved candidates.

The original decision and immutable identity survive handoff. Never call this a
PAPER acceptance. A passed independent forward experiment can subsequently
enter conditional PAPER only after a current historical capital/recovery check.
"""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import UTC, datetime
import hashlib
import inspect
import json
import math
import os
import time
from functools import lru_cache

import numpy as np

from . import conditional_paper as native, data, evidence_policy, recovery_risk, research
from .forward_prefix_recovery import PrefixRecovery

VERSION="positive-prospective-evidence-v1"
PREFIX="forward_research_"
QUEUED=PREFIX+"queued"
ARCHIVE=PREFIX+"awaiting_archive"
ACTIVE=PREFIX+"active"
HOLD=PREFIX+"integrity_hold"
POSITIVE=PREFIX+"positive"
RECHECK_FAILED=PREFIX+"positive_recheck_failed"
FAILED=PREFIX+"failed"
INSUFFICIENT=PREFIX+"insufficient"
EXCLUDED=PREFIX+"excluded"
WAITING=(QUEUED,PREFIX+"waiting_source",PREFIX+"waiting_history",PREFIX+"waiting_calendar")
PRE_JOINT_CATALOG_EXECUTOR_HASH="27f4795eea6b1542c1791642c59ef44cc66262d1fbe6d2536b6fa2340e0e7a3b"
PRE_ADAPTIVE_DISCOVERY_EXECUTOR_HASH="6d54111cc1e8c0ad0c77fa1c48d45cf44244de51c00a53f96c4a8be33c59fa61"
PRE_COMPAT_FIX_EXECUTOR_HASH="e5a303fd69c26854c21da284bb735d1e0de3bd5f9b6a4b292cd0e049c6a890bc"
PRE_EXACT_CATALOG_EXECUTOR_HASH="b24309ade278f2c953d46c6b415ca63b0a03b48cd4c4dbf5c022797bc239ad40"
PRE_MULTIFRAME_EXECUTOR_HASH="696034cdd315fb109202a960bf3e9e6f5efd9edffd23bd0c27f7362f84bdb383"
TARGET=90
MAX_TARGET=270
SCHEMA="""
CREATE TABLE IF NOT EXISTS positive_forward_origin(
 version TEXT NOT NULL,asset TEXT NOT NULL,id TEXT NOT NULL,
 original_status TEXT NOT NULL,original_reason TEXT,original_qualification TEXT,
 handed_off TEXT NOT NULL, completed TEXT, result TEXT,
 PRIMARY KEY(version,asset,id));
CREATE TABLE IF NOT EXISTS positive_forward_restarts(
 version TEXT NOT NULL,asset TEXT NOT NULL,id TEXT NOT NULL,stamp TEXT NOT NULL,
 previous TEXT NOT NULL,reason TEXT NOT NULL, PRIMARY KEY(version,asset,id,stamp));
CREATE TABLE IF NOT EXISTS positive_forward_compatibility_rechecks(
 version TEXT NOT NULL,asset TEXT NOT NULL,id TEXT NOT NULL,
 repair_sha TEXT NOT NULL,previous_checked TEXT,scheduled TEXT NOT NULL,
 PRIMARY KEY(version,asset,id,repair_sha));
"""


def key(row):
    return row["version"],row["asset"],row["id"]


def metrics_ok(row):
    d,v,train,test=native.metrics_pair(row)
    if not native.positive(train,test):
        raise ValueError("original historical discovery and validation must both be positive")
    if (d.get("superlab_receipt") or {}).get("status")=="INVALID_EVIDENCE" or d.get("outcome")=="invalid_evidence" or (v.get("execution_audit") or {}).get("status")=="mismatch":
        raise ValueError("original evidence audit rejected")
    gate=native.initial_gate(train,test)
    if gate not in (None,"insufficient_trade_evidence"):
        raise ValueError("original historical risk/return gate: "+gate)
    return train,test


def known_risk(metrics,asset,frame):
    for m in metrics:
        if m.get("status") in ("ruin","ruin_stress") or m.get("ruin") is True or m.get("net",0)<=-1 or m.get("drawdown",0)>=1:
            return "capital_ruin"
        if isinstance(m.get("max_recovery_days"),int) and m["max_recovery_days"]>recovery_risk.MAX_RECOVERY_DAYS:
            return "recovery_time_exceeded"
    return None


def restore_record(db,prior,original,now):
    """Called only after the verified immutable archive and ledger checks."""
    try:
        metrics_ok(original)
        spec=native.verify_record(original)
        if original["asset"]!=prior["asset"] or original["source"]!=prior["source"] or original["id"]!=prior["id"]:
            raise ValueError("candidate origin mismatch")
        risk=known_risk(native.metrics_pair(original)[2:],prior["asset"],spec["frame"])
        if risk:
            native.update(db,prior,EXCLUDED,risk,now)
            return
        db.execute("""UPDATE native_paper_candidates SET status=?,record=?,checked=NULL,reason=?
                      WHERE version=? AND asset=? AND id=?""",
                   (QUEUED,native.canonical(dict(original)),"historical evidence shortage",*key(prior)))
    except (ValueError,KeyError,TypeError,ArithmeticError,IndexError) as exc:
        native.update(db,prior,EXCLUDED,str(exc)[:220],now)


def seed(db,now):
    """Migrate previous and new insufficiency decisions once, not real failures."""
    added=0
    # Legacy discovery only supplies a validation record for its selected nominee.
    # Accept only actual dual-positive records; never infer missing returns.
    for a in db.execute("""SELECT a.* FROM attempts a WHERE a.version=?
        AND coalesce(json_extract(a.discovered,'$.net'),json_extract(a.discovered,'$.discovery_metrics.net'))>0
        AND coalesce(json_extract(a.validated,'$.net'),json_extract(a.discovered,'$.validation_metrics.net'))>0
        AND NOT EXISTS(SELECT 1 FROM native_paper_candidates n WHERE n.version=a.version AND n.asset=a.asset AND n.id=a.id)
        AND NOT EXISTS(SELECT 1 FROM paper_candidates p WHERE p.version=a.version AND p.asset=a.asset AND p.id=a.id)
        AND NOT EXISTS(SELECT 1 FROM paper p WHERE p.asset=a.asset AND p.version=a.version AND json_extract(p.origin,'$.id')=a.id)""",(research.VERSION,)):
        d,v,train,test=native.metrics_pair(a)
        if native.initial_gate(train,test)!="insufficient_trade_evidence":continue
        db.execute("""INSERT OR IGNORE INTO native_paper_candidates
           (version,asset,id,source,family,asof,archive,record,initial,status,reason)
           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
           (*key(a),a["source"],a["family"],a["asof"],d.get("archive"),
            native.canonical(dict(a)) if a["spec"] and a["policy"] and a["validated"] else None,
            native.canonical({"discovery":train,"validation":test}),"screen_rejected","insufficient_trade_evidence"))
    rows=list(db.execute("""SELECT n.* FROM native_paper_candidates n
        WHERE ((n.status IN ('screen_rejected','recheck_rejected') AND n.reason='insufficient_trade_evidence')
               OR n.status IN ('waiting_history','waiting_calendar'))
        AND NOT EXISTS(SELECT 1 FROM positive_forward_origin f WHERE f.version=n.version AND f.asset=n.asset AND f.id=n.id)
        ORDER BY n.asof,n.asset,n.id"""))
    for row in rows:
        initial=json.loads(row["initial"])
        if not native.positive(initial.get("discovery",{}),initial.get("validation",{})):continue
        db.execute("INSERT INTO positive_forward_origin VALUES (?,?,?,?,?,?,?,NULL,NULL)",
                   (*key(row),row["status"],row["reason"],row["qualification"],now.isoformat()))
        original=json.loads(row["record"]) if row["record"] else db.execute(
            "SELECT * FROM attempts WHERE version=? AND asset=? AND id=?",key(row)).fetchone()
        if original is not None and original["spec"] and original["policy"] and original["validated"]:
            restore_record(db,row,original,now)
        else:
            archive=row["archive"] or (json.loads(original["discovered"]).get("archive") if original is not None else None)
            if archive:
                db.execute("""UPDATE native_paper_candidates SET status=?,archive=?,checked=NULL
                              WHERE version=? AND asset=? AND id=?""",(ARCHIVE,archive,*key(row)))
            else:
                native.update(db,row,EXCLUDED,"immutable executable evidence unavailable",now)
        added+=1
    return added


def _executor_digest(adapter):
    return hashlib.sha256((adapter+inspect.getsource(advance)+inspect.getsource(prepare)+
                           inspect.getsource(known_risk)+VERSION+str((TARGET,MAX_TARGET))).encode()).hexdigest()


@lru_cache(maxsize=1)
def executor_hash():
    # Only the independent prospective executable is frozen here.
    return _executor_digest(native.adapter_hash())


@lru_cache(maxsize=1)
def discovery_only_predecessors():
    if native.discovery_only_predecessors()!=(native.PRE_ADAPTIVE_DISCOVERY_ADAPTER_HASH,native.PRE_COMPAT_FIX_ADAPTER_HASH):
        return ()
    old=_executor_digest(native.PRE_ADAPTIVE_DISCOVERY_ADAPTER_HASH)
    recent=_executor_digest(native.PRE_COMPAT_FIX_ADAPTER_HASH)
    if (old,recent)!=(PRE_ADAPTIVE_DISCOVERY_EXECUTOR_HASH,PRE_COMPAT_FIX_EXECUTOR_HASH):
        return ()
    return old,recent


def executor_compatible(row,state):
    if state["executor_sha256"] in (executor_hash(),PRE_JOINT_CATALOG_EXECUTOR_HASH,*discovery_only_predecessors()):
        return True
    # The old byte-exact executor is compatible only for previously supported
    # specifications; new higher-frame rules must carry a new registration.
    if state["executor_sha256"] not in (PRE_EXACT_CATALOG_EXECUTOR_HASH,PRE_MULTIFRAME_EXECUTOR_HASH):
        return False
    spec=native.verify_record(json.loads(row["record"]))
    if row["version"]==native.mechanisms.VERSION and not native.mechanisms.original_execution_spec(spec):
        return False
    if state["executor_sha256"]==PRE_EXACT_CATALOG_EXECUTOR_HASH:
        return True
    return state["executor_sha256"]==PRE_MULTIFRAME_EXECUTOR_HASH and not spec.get("higher_rule")


def prepare(row,bars,market,dates,cutoffs):
    if row["source"]!=market.source:
        raise native.Waiting("waiting_source","exact original venue/provider unavailable")
    original=json.loads(row["record"])
    metrics_ok(original)
    spec=native.verify_record(original)
    current,target,valid,warm,names=native.prepare(row["version"],spec,bars,market,dates,cutoffs,minimum_post_warm=2)
    if not valid.iloc[-1] or valid.iloc[max(warm,len(current)-30):].mean()<.8:
        raise native.Waiting("waiting_history","insufficient defined recent signals after warmup")
    return spec,current,target,valid,warm,names


def current_risk(row,spec,current,target,valid,warm,market,q=None):
    """Reject demonstrated ruin/recovery failures even when entry evidence is thin."""
    ms=[] if not q else [q.get("discovery",{}),q.get("validation",{}),*(q.get("folds") or [])]
    ms += [q["continuous"]] if q and q.get("continuous") else []
    continuous=None
    if len(current)>=warm+2 and valid.iloc[warm:].mean()>=.8:
        continuous=native.fold(row["version"],current,target,warm,len(current),spec,market.cost_bps)
        ms.append(continuous)
    return known_risk(ms,row["asset"],spec["frame"]),continuous


def register(db,row,bars,market,dates,cutoffs,now):
    spec,current,target,valid,warm,names=prepare(row,bars,market,dates,cutoffs)
    original=json.loads(row["record"]);receipt=json.loads(original["discovered"]).get("superlab_receipt")
    if os.getenv("GITHUB_ACTIONS")=="true" and not receipt:
        try:
            from research.portfolio_qualification.eaverse_coverage import audit_record
            receipt=audit_record(original,"technical")
        except ImportError:
            raise native.Waiting("waiting_source","central research contract unavailable")
    if (receipt or {}).get("status")=="INVALID_EVIDENCE":
        raise ValueError("central research receipt invalid")
    # If extra historical data already resolves the shortage, use the ordinary
    # existing conditional gate immediately (no extra test for no reason).
    q=None;shortage="insufficient historical observations"
    try:
        _,_,q,_=native.evaluate(row,bars,market,dates,cutoffs)
        shortage=q["reason"]
    except native.Waiting as exc:
        if exc.status not in ("waiting_history","waiting_calendar"):raise
        shortage=str(exc)
    if q and q["reason"] not in (None,"insufficient_trade_evidence"):
        native.update(db,row,EXCLUDED,q["reason"],now,q);return EXCLUDED
    risk,continuous=current_risk(row,spec,current,target,valid,warm,market,q)
    if risk:
        native.update(db,row,EXCLUDED,risk,now,q);return EXCLUDED
    if q and q["reason"] is None:
        return native.register_conditional(db,row,bars,market,dates,now,spec,current,q,names)
    stamp=max(now,datetime.now(UTC)) if os.getenv("GITHUB_ACTIONS")=="true" else now
    through=str(current.index[-1].date())
    state={"version":VERSION,"executor_sha256":executor_hash(),"registered_utc":stamp.isoformat(),"registered_date":stamp.date().isoformat(),
           "frame":spec["frame"],"direction":spec["direction"],"data_start":str(bars.index[0].date()),
           "data_through":str(bars.index[-1].date()),"data_sha256":data.fingerprint(bars),
           "event_through":through,"event_sha256":native.complete_event_hash(names,dates,through),
           "source":market.source,"cost_bps":market.cost_bps,"observed_bars":0,"target_bars":TARGET,
           "required_entries":evidence_policy.minimum_forward_entries(spec["frame"]),
           "recovery_limit_days":evidence_policy.recovery_limit_days(row["asset"],spec["frame"]),
           "research_only":True,"paper_approved":False,"live_allowed":False}
    q={**(q or {}),"historical_shortage":shortage,"available_history_bars":len(current),
       "available_history_from":str(current.index[0].date()),"available_history_through":through,
       "limited_continuous_replay":continuous,"superlab_receipt":receipt}
    native.update(db,row,ACTIVE,None,stamp,q,state)
    return ACTIVE


def freeze_result(db,row,state,status,reason,now):
    native.update(db,row,status,reason,now,forward=state)
    db.execute("UPDATE positive_forward_origin SET completed=?,result=? WHERE version=? AND asset=? AND id=?",
               (now.isoformat(),native.canonical({"status":status,"reason":reason,"state":state}),*key(row)))
    return status


def advance(db,row,bars,market,dates,cutoffs,now):
    state=json.loads(row["forward"])
    if not executor_compatible(row,state) or state["source"]!=market.source or state["cost_bps"]!=market.cost_bps:
        raise ValueError("frozen prospective executor/source/cost changed")
    base=bars.loc[state["data_start"]:]
    previous=base.loc[:state["data_through"]]
    if previous.empty or data.fingerprint(previous)!=state["data_sha256"]:
        raise ValueError("frozen prospective price prefix revised or absent")
    spec,current,target,valid,warm,names=prepare(row,base,market,dates,cutoffs)
    if native.complete_event_hash(names,dates,state["event_through"])!=state["event_sha256"]:
        raise ValueError("frozen prospective publication history revised")
    if str(current.index[-1].date())<state["event_through"]:
        raise native.Waiting("waiting_calendar","publication cutoff moved backward")
    future=native.forward_window(current,state["frame"],state["registered_date"])
    extra=int(row["version"] in (native.coverage.VERSION,research.VERSION))
    observed=min(state["target_bars"],max(0,len(future)-extra))
    if observed<state["observed_bars"]:
        raise ValueError("prospective observation window moved backward")
    if observed and valid.iloc[future[:observed]].mean()<.8:
        raise native.Waiting("waiting_history","insufficient defined forward signals")
    state.update(data_through=str(base.index[-1].date()),data_sha256=data.fingerprint(base),
                 event_through=str(current.index[-1].date()),
                 event_sha256=native.complete_event_hash(names,dates,str(current.index[-1].date())),
                 observed_bars=observed)
    reason=None
    if observed>=2:
        first=int(future[0]);stop=first+observed+extra
        metrics=native.fold(row["version"],current,target,first,stop,spec,market.cost_bps)
        count=native.entries(metrics) or 0;required=state["required_entries"]
        risk=recovery_risk.reason(metrics,state["recovery_limit_days"])
        state.update(metrics=metrics,first_observed=str(current.index[first].date()),
                     observed_through=str(current.index[stop-1].date()),provisional=observed<state["target_bars"],
                     evidence_grade=evidence_policy.grade(count,required))
        if risk in ("capital_ruin","recovery_time_exceeded"):
            return freeze_result(db,row,state,FAILED,risk,now)
        if observed==state["target_bars"]:
            if count<required and state["target_bars"]<MAX_TARGET:
                state.update(target_bars=min(MAX_TARGET,state["target_bars"]+TARGET),provisional=True)
                reason="extend for insufficient entries (preregistered)"
            elif count<required:
                return freeze_result(db,row,state,INSUFFICIENT,"insufficient forward entries",now)
            elif metrics.get("net",0)>0 and risk is None and metrics.get("status")=="evaluated":
                return freeze_result(db,row,state,POSITIVE,None,now)
            else:
                return freeze_result(db,row,state,FAILED,risk or "nonpositive forward return",now)
    native.update(db,row,ACTIVE,reason,now,forward=state)
    return ACTIVE


def promote(db,row,bars,market,dates,cutoffs,now):
    """A sealed positive forward test can support conditional, never normal PAPER."""
    state=json.loads(row["forward"])
    metrics=state.get("metrics",{})
    sealed=db.execute("SELECT result FROM positive_forward_origin WHERE version=? AND asset=? AND id=?",key(row)).fetchone()
    proof=json.loads(sealed[0] or "{}") if sealed else {}
    if (proof.get("status")!=POSITIVE or proof.get("state")!=state or state.get("observed_bars")!=state.get("target_bars") or
        state.get("observed_bars",0)<TARGET or metrics.get("status")!="evaluated"):
        raise ValueError("sealed prospective completion not reproduced")
    if (not executor_compatible(row,state) or state["source"]!=market.source or state["cost_bps"]!=market.cost_bps or
        metrics.get("net",0)<=0 or (native.entries(metrics) or 0)<state["required_entries"] or
        recovery_risk.reason(metrics,state["recovery_limit_days"])):
        raise ValueError("prospective acceptance evidence unavailable")
    base=bars.loc[state["data_start"]:]
    if data.fingerprint(base.loc[:state["data_through"]])!=state["data_sha256"]:
        raise ValueError("completed prospective price prefix revised or absent")
    spec,current,target,valid,warm,names=prepare(row,bars,market,dates,cutoffs)
    if native.complete_event_hash(names,dates,state["event_through"])!=state["event_sha256"]:
        raise ValueError("completed prospective publication history revised")
    # The conditional engine still needs its complete prehistory. Forward
    # evidence may replace low historical entry counts, never a known loss or risk.
    spec,current,q,names=native.evaluate(row,bars,market,dates,cutoffs)
    current,target,valid,warm,names=native.prepare(row["version"],spec,bars,market,dates,cutoffs)
    risk,continuous=current_risk(row,spec,current,target,valid,warm,market,q)
    if risk or q["reason"] not in (None,"insufficient_trade_evidence"):
        native.update(db,row,RECHECK_FAILED,"conditional recheck not passed: "+str(risk or q["reason"]),now)
        return RECHECK_FAILED
    q.update(admission_route="positive_prospective_evidence",historical_gate_reason=q["reason"],
             reason=None,continuous=continuous,forward_research_proof_sha256=research.digest(state))
    return native.register_conditional(db,row,bars,market,dates,now,spec,current,q,names)


def schedule_discovery_compatibility_recheck(db,now):
    """Retry affected held rows once for this repair, keeping the frozen state.
    No status promotion, no source/cost substitutions, no replayed past bars.
    """
    hashes=discovery_only_predecessors()
    if not hashes:return 0
    count=0
    for row in list(db.execute("""SELECT version,asset,id,checked FROM native_paper_candidates
        WHERE status=? AND reason='frozen prospective executor/source/cost changed'
          AND json_extract(forward,'$.executor_sha256') IN (?,?)""",(HOLD,*hashes))):
        args=(row["version"],row["asset"],row["id"])
        added=db.execute("INSERT OR IGNORE INTO positive_forward_compatibility_rechecks VALUES (?,?,?,?,?,?)",
                         (*args,executor_hash(),row["checked"],now.isoformat())).rowcount
        if added:
            db.execute("UPDATE native_paper_candidates SET checked=NULL WHERE version=? AND asset=? AND id=?",args)
            count+=1
    if count:print("FORWARD_COMPATIBILITY_RECHECK",count,flush=True)
    return count


def priority_assets(db,market,today):
    schedule_discovery_compatibility_recheck(db,datetime.now(UTC))
    statuses=(ACTIVE,HOLD,POSITIVE,INSUFFICIENT,*WAITING)
    slots=",".join("?" for _ in statuses)
    return [r[0].split(":",1)[1] for r in db.execute(f"""SELECT asset FROM native_paper_candidates
      WHERE status IN ({slots}) AND asset LIKE ? AND (checked IS NULL OR substr(checked,1,10)<?)
      GROUP BY asset ORDER BY min(coalesce(checked,'')),asset""",(*statuses,market+":%",today.isoformat()))]


def note_unavailable(db,asset,error,now):
    slots=",".join("?" for _ in (ACTIVE,HOLD,POSITIVE,INSUFFICIENT,*WAITING))
    db.execute(f"UPDATE native_paper_candidates SET checked=?,reason=? WHERE asset=? AND status IN ({slots})",
               (now.isoformat(),error[:220],asset,ACTIVE,HOLD,POSITIVE,INSUFFICIENT,*WAITING))
    db.execute("UPDATE native_paper_candidates SET status=? WHERE asset=? AND status IN ("+
               ",".join("?" for _ in WAITING)+")",(PREFIX+"waiting_source",asset,*WAITING))


def run(db,panel,markets,dates,cutoffs,now,seconds):
    schedule_discovery_compatibility_recheck(db,now)
    deadline=time.monotonic()+seconds;counts=defaultdict(int)
    prefix_recovery=PrefixRecovery()
    groups=((ACTIVE,HOLD),(POSITIVE,INSUFFICIENT,*WAITING))
    for i,group in enumerate(groups):
        limit=min(deadline,time.monotonic()+seconds/2) if i==0 else deadline
        qs=defaultdict(deque)
        for row in db.execute(f"""SELECT * FROM native_paper_candidates
            WHERE status IN ({','.join('?' for _ in group)}) AND (checked IS NULL OR substr(checked,1,10)<?)
            ORDER BY coalesce(checked,''),asset,id""",(*group,now.date().isoformat())):
            if row["asset"] in panel:qs[row["asset"]].append(row)
        while qs and time.monotonic()<limit:
            for asset,rows in list(qs.items()):
                if time.monotonic()>=limit:break
                row=rows.popleft()
                if not rows:del qs[asset]
                db.execute("SAVEPOINT positive_forward_trial")
                try:
                    if row["status"] in (ACTIVE,HOLD):
                        bars=panel[asset]
                        if row["status"]==HOLD and "price prefix revised" in (row["reason"] or ""):
                            state=json.loads(row["forward"])
                            if executor_compatible(row,state):
                                bars=prefix_recovery.frame(asset,markets[asset],bars,state,now,limit)
                        status=advance(db,row,bars,markets[asset],dates,cutoffs,now)
                    elif row["status"]==POSITIVE:
                        status=promote(db,row,panel[asset],markets[asset],dates,cutoffs,now)
                    elif row["status"]==INSUFFICIENT:
                        # Keep immutable old epoch sealed in the restart archive;
                        # register a new epoch on a later date, never reuse its bars.
                        origin=db.execute("SELECT completed,result FROM positive_forward_origin WHERE version=? AND asset=? AND id=?",key(row)).fetchone()
                        if not origin or not origin[1]:
                            raise ValueError("insufficient epoch has no sealed receipt")
                        db.execute("INSERT OR IGNORE INTO positive_forward_restarts VALUES (?,?,?,?,?,?)",
                                   (*key(row),now.isoformat(),native.canonical({"forward":json.loads(row["forward"]),"completed":origin[0],"result":json.loads(origin[1])}),"new independent epoch after insufficient entries"))
                        db.execute("UPDATE positive_forward_origin SET completed=NULL,result=NULL WHERE version=? AND asset=? AND id=?",key(row))
                        db.execute("UPDATE native_paper_candidates SET status=?,forward=NULL,checked=NULL,reason=? WHERE version=? AND asset=? AND id=?",
                                   (QUEUED,"new independent epoch after insufficient entries",*key(row)))
                        status=QUEUED
                    else:
                        status=register(db,row,panel[asset],markets[asset],dates,cutoffs,now)
                except native.Waiting as exc:
                    db.execute("ROLLBACK TO positive_forward_trial")
                    status=row["status"] if row["status"] in (ACTIVE,HOLD,POSITIVE) else PREFIX+exc.status
                    native.update(db,row,status,str(exc),now)
                except (ValueError,KeyError,TypeError,IndexError,ArithmeticError) as exc:
                    db.execute("ROLLBACK TO positive_forward_trial")
                    reason=str(exc)[:220];state=json.loads(row["forward"] or "{}")
                    if row["status"] in (ACTIVE,HOLD) and state.get("observed_bars")==0 and "price prefix revised" in reason:
                        db.execute("INSERT OR IGNORE INTO positive_forward_restarts VALUES (?,?,?,?,?,?)",
                                   (*key(row),now.isoformat(),row["forward"],reason))
                        # New prospective registration only; never backfill.
                        db.execute("UPDATE native_paper_candidates SET status=?,forward=NULL,checked=NULL,reason=? WHERE version=? AND asset=? AND id=?",(QUEUED,reason,*key(row)))
                        status=QUEUED
                    else:
                        status=HOLD if row["status"] in (ACTIVE,HOLD) else RECHECK_FAILED if row["status"]==POSITIVE else EXCLUDED
                        native.update(db,row,status,reason,now)
                finally:
                    db.execute("RELEASE positive_forward_trial")
                counts[status]+=1
    return dict(counts)


def summary(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='positive_forward_origin'").fetchone():
        return {"version":VERSION,"total":0,"counts":{},"records":[]}
    counts=defaultdict(int);records=[]
    for row in db.execute("""SELECT n.*,o.original_status,o.original_reason,o.handed_off,o.completed,o.result AS sealed_result
        FROM positive_forward_origin o JOIN native_paper_candidates n USING(version,asset,id)
        ORDER BY CASE WHEN n.status='forward_research_active' THEN 0 WHEN n.status='forward_research_integrity_hold' THEN 1 ELSE 2 END,n.asset,n.id"""):
        sealed=json.loads(row["sealed_result"] or "{}")
        status=row["status"] if row["status"].startswith(PREFIX) else "conditional_handoff" if row["status"].startswith("conditional_") else row["status"]
        counts[status]+=1
        s=sealed.get("state") or (json.loads(row["forward"] or "{}") if row["status"].startswith(PREFIX) else {})
        initial=json.loads(row["initial"])
        q=json.loads(row["qualification"] or "{}")
        original=json.loads(row["record"]) if row["record"] else {}
        spec=json.loads(original["spec"]) if original.get("spec") else {}
        records.append({"asset":row["asset"],"engine":row["version"],"id":row["id"],"source":row["source"],
              "frame":spec.get("frame","1d" if row["version"]==research.VERSION else None),"direction":spec.get("direction","long" if row["version"]==research.VERSION else None),
              "status":status,"original_reason":row["original_reason"],"reason":row["reason"],
              "historical_discovery_net":initial.get("discovery",{}).get("net"),"historical_net":initial.get("validation",{}).get("net"),
              "historical_discovery_entries":native.entries(initial.get("discovery",{})),"historical_validation_entries":native.entries(initial.get("validation",{})),
              "historical_asof":row["asof"],"historical_from":q.get("from") or q.get("available_history_from"),
              "historical_bars":q.get("bars") or q.get("available_history_bars"),"registered":s.get("registered_date"),
              "observed_bars":s.get("observed_bars"),"target_bars":s.get("target_bars",TARGET),"forward_net":s.get("metrics",{}).get("net"),
              "forward_entries":native.entries(s.get("metrics",{})),"required_entries":s.get("required_entries"),
              "forward_recovery_days":s.get("metrics",{}).get("max_recovery_days"),"forward_drawdown":s.get("metrics",{}).get("drawdown"),
              "observed_through":s.get("observed_through"),"last_checked":row["checked"],"completed":row["completed"],
              "research_only":True,"strategy":spec if status not in (EXCLUDED,FAILED,INSUFFICIENT) else {}})
    return {"version":VERSION,"total":sum(counts.values()),"counts":dict(counts),"records":records,
            "initial_target_bars":TARGET,"maximum_bars":MAX_TARGET,"research_only":True,"live_allowed":False}
