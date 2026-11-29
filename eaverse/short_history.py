"""Prospective-only research for valid listings that lack long historical evidence.

Registration is frozen before the first observed open; never put these trials in
the historical qualification or PAPER tables. Existing trials continue even
after the listing crosses the usual historical threshold.
"""
from __future__ import annotations

import hashlib
import itertools
import json
import os
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd

from . import data, evidence_policy, foundry, mechanism_research as mechanisms, recovery_risk, research

VERSION="short-history-prospective-v1"
MIN_START=30
TARGET=90
MAX_TARGET=270
PAIR_MIN_START=60
PAIR_QUOTA=2
CATALOG=len(mechanisms.NAMES)+len(tuple(itertools.combinations(mechanisms.NAMES,2)))
ACTIVE=("observing","integrity_hold")
SCHEMA="""
CREATE TABLE IF NOT EXISTS short_history_assets(
 asset TEXT PRIMARY KEY,source TEXT NOT NULL,checked TEXT NOT NULL,bars INTEGER NOT NULL,
 first_day TEXT NOT NULL,last_day TEXT NOT NULL,status TEXT NOT NULL,reason TEXT,snapshot TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS short_history_trials(
 asset TEXT NOT NULL,id TEXT NOT NULL,spec TEXT NOT NULL,state TEXT NOT NULL,
 status TEXT NOT NULL,reason TEXT,checked TEXT NOT NULL,PRIMARY KEY(asset,id));
CREATE INDEX IF NOT EXISTS short_history_due ON short_history_trials(status,checked,asset);
CREATE TABLE IF NOT EXISTS short_history_restarts(
 asset TEXT NOT NULL,id TEXT NOT NULL,stamp TEXT NOT NULL,previous TEXT NOT NULL,reason TEXT NOT NULL,
 PRIMARY KEY(asset,id,stamp));
"""


# The multi-frame addition is outside the existing mechanism signal path.
PRE_JOINT_CATALOG_EXECUTOR_HASH="1d27b8913defb5e2c132ae68ce25d307b843fb2ec4ebd8589c9a2b58a32245a1"
PRE_EXACT_CATALOG_EXECUTOR_HASH="ac419ec4d7fa81f34496b731fbfff7926a427d2ea66a03cc7ed27e0d467d3f6a"
PRE_MULTIFRAME_EXECUTOR_HASH="9cf1ca0e3462e0db7eacb9afe280fb3d02ef26e920215412ce9e181654ae7877"

@lru_cache(maxsize=1)
def executor_hash():
    h=hashlib.sha256()
    for module in (mechanisms,foundry,recovery_risk,evidence_policy,data,mechanisms.roles,mechanisms.roles.coverage):
        h.update(Path(module.__file__).read_bytes())
    h.update(Path(__file__).read_bytes())
    return h.hexdigest()


def registration(bars,market,now):
    stamp=max(now,datetime.now(UTC)) if os.getenv("GITHUB_ACTIONS")=="true" else now
    return {"version":VERSION,"registered_utc":stamp.isoformat(),"registered_date":stamp.date().isoformat(),
            "anchor":str(bars.index[0].date()),"through":str(bars.index[-1].date()),
            "prefix_sha256":data.fingerprint(bars),"source":market.source,"cost_bps":market.cost_bps,
            "executor_sha256":executor_hash(),"observed_bars":0,"target_bars":TARGET,
            "research_only":True,"paper_approved":False,"live_allowed":False}


def save_trial(db,row,state,status,reason,now):
    db.execute("UPDATE short_history_trials SET state=?,status=?,reason=?,checked=? WHERE asset=? AND id=?",
               (research.canonical(state),status,reason,now.isoformat(),row["asset"],row["id"]))


def advance(db,row,bars,market,now):
    state=json.loads(row["state"]);spec=json.loads(row["spec"])
    allowed=(executor_hash(),PRE_JOINT_CATALOG_EXECUTOR_HASH)
    if mechanisms.original_execution_spec(spec):allowed+=(PRE_MULTIFRAME_EXECUTOR_HASH,PRE_EXACT_CATALOG_EXECUTOR_HASH)
    if state["source"]!=market.source or state["cost_bps"]!=market.cost_bps or state["executor_sha256"] not in allowed:
        save_trial(db,row,state,"integrity_hold","frozen source, cost or executor changed",now);return
    base=bars.loc[state["anchor"]:]
    prefix=base.loc[:state["through"]]
    if prefix.empty or data.fingerprint(prefix)!=state["prefix_sha256"]:
        if state["observed_bars"]==0 and len(bars)>=MIN_START:
            reason="zero-observation prefix revision; new prospective registration"
            db.execute("INSERT OR IGNORE INTO short_history_restarts VALUES (?,?,?,?,?)",
                       (row["asset"],row["id"],now.isoformat(),research.canonical(state),reason))
            save_trial(db,row,registration(bars,market,now),"observing",reason,now)
        else:
            save_trial(db,row,state,"integrity_hold","observed price prefix revised or absent",now)
        return
    b,t,valid=mechanisms.targets(base,spec)
    future=np.flatnonzero(b.index>pd.Timestamp(state["registered_date"]))
    target=state["target_bars"]
    observed=min(target,len(future))
    if observed<state["observed_bars"]:
        save_trial(db,row,state,"integrity_hold","observation window moved backward",now);return
    if observed and valid.iloc[future[:observed]].mean()<.8:
        save_trial(db,row,state,"integrity_hold","insufficient defined forward signals",now);return
    state.update(through=str(base.index[-1].date()),prefix_sha256=data.fingerprint(base),observed_bars=observed)
    status="observing";reason=None
    if observed>=2:
        first=int(future[0]);stop=first+observed
        metrics,path=mechanisms.execute(b,t,first,stop,spec,market.cost_bps)
        required=evidence_policy.minimum_forward_entries("1d")
        limit=evidence_policy.recovery_limit_days(row["asset"],"1d")
        risk=recovery_risk.reason(metrics,limit)
        state.update(metrics=metrics,return_path=path,return_sha256=research.digest(path),
                     first_observed=str(b.index[first].date()),observed_through=str(b.index[stop-1].date()),
                     required_entries=required,recovery_limit_days=limit,provisional=observed<target)
        if risk in ("capital_ruin","recovery_time_exceeded"):
            status="prospective_failed";reason=risk
        elif observed==target:
            if metrics.get("entries",0)<required:
                if target<MAX_TARGET:
                    state.update(target_bars=min(MAX_TARGET,target+TARGET),provisional=True)
                    reason="extend preregistered observation for insufficient entries"
                else:
                    status="prospective_insufficient_evidence";reason="too few independently executed entries"
            elif metrics.get("net",0)>0 and risk is None:
                status="prospective_positive_research"
            else:
                status="prospective_failed";reason=risk or "nonpositive prospective return"
    save_trial(db,row,state,status,reason,now)


def observe(db,asset,market,bars,now):
    existing=db.execute("SELECT * FROM short_history_assets WHERE asset=?",(asset,)).fetchone()
    if len(bars)>=600 and not existing:return {}
    active=list(db.execute("SELECT * FROM short_history_trials WHERE asset=? AND status IN (?,?)",(asset,*ACTIVE)))
    for row in active:
        advance(db,row,bars,market,now)
    if len(bars)<600 and len(bars)>=MIN_START:
        state=registration(bars,market,now)
        for rank in range(len(mechanisms.NAMES)):
            spec=mechanisms.base_spec("1d",rank,short=True)
            if len(bars)<mechanisms.warmup(spec)+1:continue
            _,_,defined=mechanisms.targets(bars,spec)
            if not defined.iloc[-1]:continue
            ident=research.digest([VERSION,spec])
            db.execute("INSERT OR IGNORE INTO short_history_trials VALUES (?,?,?,?,?,?,?)",
                       (asset,ident,research.canonical(spec),research.canonical(state),"observing",None,now.isoformat()))
        # Add two genuinely new, preregistered compact pairs per new data
        # boundary. No historical winner selection, no duplicate identity.
        if len(bars)>=PAIR_MIN_START and (existing is None or existing["last_day"]!=str(bars.index[-1].date())):
            known={r[0] for r in db.execute("SELECT id FROM short_history_trials WHERE asset=?",(asset,))}
            added=0
            for rank,names in enumerate(itertools.combinations(mechanisms.NAMES,2)):
                spec=mechanisms.base_spec("1d",rank,short=True)
                spec.update(rules=[mechanisms.rule(n,10,1) for n in names],
                            logic=("all","any","sequence")[rank%3],direction="long_short")
                ident=research.digest([VERSION,spec])
                if ident in known:continue
                _,_,defined=mechanisms.targets(bars,spec)
                if len(bars)<mechanisms.warmup(spec)+1 or not defined.iloc[-1]:continue
                db.execute("INSERT INTO short_history_trials VALUES (?,?,?,?,?,?,?)",
                           (asset,ident,research.canonical(spec),research.canonical(state),"observing",None,now.isoformat()))
                added+=1
                if added>=PAIR_QUOTA:break
    status="full_history_available" if len(bars)>=600 else "waiting_warmup" if len(bars)<MIN_START else "short_history_research"
    counts={r[0]:r[1] for r in db.execute("SELECT status,count(*) FROM short_history_trials WHERE asset=? GROUP BY status",(asset,))}
    db.execute("INSERT OR REPLACE INTO short_history_assets VALUES (?,?,?,?,?,?,?,?,?)",
               (asset,market.source,now.isoformat(),len(bars),str(bars.index[0].date()),str(bars.index[-1].date()),
                status,None,data.fingerprint(bars)))
    return {"status":status,"bars":len(bars),"trials":counts,"research_only":True}


def note_unavailable(db,asset,error,now):
    db.execute("UPDATE short_history_assets SET checked=?,reason=? WHERE asset=?",
               (now.isoformat(),error,asset))
    db.execute("UPDATE short_history_trials SET checked=?,reason=? WHERE asset=? AND status IN (?,?)",
               (now.isoformat(),error,asset,*ACTIVE))


def priority_assets(db,market,today):
    return [r[0].split(":",1)[1] for r in db.execute("""
      SELECT asset,min(checked) AS checked FROM (
        SELECT a.asset,a.checked FROM short_history_assets a WHERE a.status='waiting_warmup' OR (a.status='short_history_research' AND (SELECT count(*) FROM short_history_trials t WHERE t.asset=a.asset)<?)
        UNION ALL SELECT asset,checked FROM short_history_trials WHERE status IN ('observing','integrity_hold')
      ) WHERE asset LIKE ? AND substr(checked,1,10)<? GROUP BY asset ORDER BY checked,asset
      """,(CATALOG,market+":%",str(today)))]


def summary(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='short_history_assets'").fetchone():
        return {"version":VERSION,"assets":0,"trials":0,"counts":{},"by_market":[],"records":[],"research_only":True}
    counts={r[0]:r[1] for r in db.execute("SELECT status,count(*) FROM short_history_trials GROUP BY status")}
    assets=[dict(r) for r in db.execute("SELECT substr(asset,1,instr(asset,':')-1) AS market,status,count(*) AS assets FROM short_history_assets GROUP BY 1,2")]
    records=[]
    for r in db.execute("SELECT * FROM short_history_trials ORDER BY CASE status WHEN 'observing' THEN 0 ELSE 1 END,checked DESC,asset,id LIMIT 500"):
        s=json.loads(r["state"]);spec=json.loads(r["spec"])
        records.append({"asset":r["asset"],"method":" + ".join(x["name"] for x in spec["rules"]),"status":r["status"],"reason":r["reason"],
                        "registered":s["registered_date"],"observed_bars":s["observed_bars"],"target_bars":s["target_bars"],
                        "net":s.get("metrics",{}).get("net"),"entries":s.get("metrics",{}).get("entries"),
                        "source":s["source"],"research_only":True})
    return {"version":VERSION,"assets":sum(r["assets"] for r in assets),"trials":sum(counts.values()),"counts":counts,
            "by_market":assets,"records":records,"target_bars":TARGET,"maximum_bars":MAX_TARGET,"catalog_per_asset":CATALOG,"minimum_warmup":MIN_START,
            "research_only":True,"paper_approved":False,"live_allowed":False}


def record_coverage(db,asset,market,bars,now):
    db.execute("INSERT OR REPLACE INTO history_coverage VALUES (?,?,?,?,?,?,?,?)",
               (asset,market.source,now.isoformat(),str(bars.index[0].date()),str(bars.index[-1].date()),len(bars),
                bars.attrs.get("history_status","validated_short_history"),data.fingerprint(bars)))
