"""Order-free 1× shadow of the frozen coverage daily technical long adapter.

Pass half the normal one-way input into each unchanged coverage executor:
they apply 2 * input / 10,000 to turnover. Financing is a separate fixed
5% APR short-borrow term, not multiplied or divided. This lane is long-only,
so it never incurs that term. Weekly, short and event rules are out of scope.
"""
from __future__ import annotations

from dataclasses import replace
from functools import lru_cache
import hashlib
import inspect
import json
import os
from pathlib import Path
import time

import pandas as pd

from . import base_cost_forward as calendar, conditional_paper as native, coverage, data, recovery_risk, research, storage_codec

VERSION = "coverage-base-cost-daily-long-v1"
TARGET = 90
MAX_ACTIVE = 2
MAX_SCREEN = 24
SCREEN_SECONDS = 12
ACTIVE = ("awaiting_first_market_bar", "observing")
PENDING = ("awaiting_1x_review", "waiting_original_source", "waiting_central_evidence")
SCHEMA = """
CREATE TABLE IF NOT EXISTS native_base_cost(
    asset TEXT NOT NULL, id TEXT NOT NULL, source TEXT NOT NULL, calendar TEXT,
    cost REAL NOT NULL, created TEXT NOT NULL, anchor TEXT NOT NULL, cutoff TEXT NOT NULL,
    origin_sha TEXT NOT NULL, record TEXT NOT NULL, status TEXT NOT NULL,
    result TEXT, start TEXT, cursor TEXT, prefix TEXT, executor TEXT, checked TEXT,
    PRIMARY KEY(asset,id,source)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_native_base_cost_active
  ON native_base_cost(asset) WHERE status IN ('awaiting_first_market_bar','observing');
CREATE INDEX IF NOT EXISTS native_base_cost_status ON native_base_cost(status,asset,created);
CREATE TABLE IF NOT EXISTS native_base_cost_marks(
    asset TEXT NOT NULL,id TEXT NOT NULL,source TEXT NOT NULL,session TEXT NOT NULL,
    first_seen TEXT NOT NULL,price_prefix TEXT NOT NULL,candle TEXT NOT NULL,
    PRIMARY KEY(asset,id,source,session)
);
"""


def key(row):
    return row["asset"],row["id"],row["source"]


def supported(spec):
    return (spec.get("frame") == "1d" and spec.get("direction") == "long"
            and spec.get("lane") in {"single","pair","synthesis"} and spec.get("event") is None)


@lru_cache(maxsize=1)
def executor_sha():
    h=hashlib.sha256()
    for module in (coverage,data,research,recovery_risk):
        h.update(Path(module.__file__).read_bytes())
    for fn in (calendar.next_session,calendar.future_start,native.prepare,native.fold,
               native.coverage_reference,measure,advance):
        h.update(inspect.getsource(fn).encode())
    h.update(VERSION.encode())
    return h.hexdigest()


def measure(bars,target,a,b,cost,stress=False):
    executable_input = cost if stress else cost/2
    # Conditional fold checks the vectorized simulator against independent
    # scalar open-to-open/exposure replay, retaining its adverse risk rules.
    strategy=native.fold(coverage.VERSION,bars,target,a,b,{},executable_input)
    hold=native.fold(coverage.VERSION,bars,pd.Series(1.,index=bars.index),a,b,{},executable_input)
    return {**strategy, "benchmark_net":hold["net"],
            "beats_control":bool(hold["status"]=="evaluated" and strategy["net"]>max(0.,hold["net"]))}


def seed(db,first_rowid,markets,bars_by_asset,now):
    added=0
    args=(first_rowid,coverage.VERSION)
    for row in db.execute("""SELECT * FROM attempts WHERE rowid>? AND version=?
                             AND family LIKE 'coverage:1d:%' ORDER BY rowid""",args):
        spec=json.loads(row["spec"])
        if not supported(spec) or row["asset"] not in markets:
            continue
        market=markets[row["asset"]]; bars=bars_by_asset[row["asset"]]
        if market.source not in ("coinbase","yahoo") or market.source!=row["source"]:
            continue
        added+=db.execute("""INSERT OR IGNORE INTO native_base_cost
             (asset,id,source,calendar,cost,created,anchor,cutoff,origin_sha,record,status)
             VALUES (?,?,?,?,?,?,?,?,?,?,'awaiting_1x_review')""",
             (row["asset"],row["id"],row["source"],market.calendar,market.cost_bps,now.isoformat(),
              str(bars.index[0].date()),row["asof"],row["snapshot"],storage_codec.pack(research.canonical(dict(row))))).rowcount
    return added


def update(db,row,status,result):
    db.execute("UPDATE native_base_cost SET status=?,result=? WHERE asset=? AND id=? AND source=?",
               (status,research.canonical({**result,"trade_authorized":False}),*key(row)))
    return status


def review(db,row,bars,market,now):
    if (market.source,market.calendar,market.cost_bps)!=(row["source"],row["calendar"],row["cost"]):
        return update(db,row,"waiting_original_source",{"reason":"source_calendar_or_baseline_cost_changed"})
    original=bars.loc[row["anchor"]:row["cutoff"]]
    if original.empty or data.fingerprint(original)!=row["origin_sha"]:
        return update(db,row,"waiting_original_source",{"reason":"exact_original_history_missing_or_revised"})
    record=json.loads(row["record"])
    receipt=json.loads(record["discovered"]).get("superlab_receipt") or {}
    if os.getenv("GITHUB_ACTIONS")=="true" and not receipt:
        try:
            from research.portfolio_qualification.eaverse_coverage import audit_record
        except ImportError:
            return update(db,row,"waiting_central_evidence",{"reason":"pinned_central_contract_unavailable"})
        receipt=audit_record(record,"technical")
    if receipt.get("status")=="INVALID_EVIDENCE":
        return update(db,row,"rejected",{"reason":"central_evidence_rejected"})
    spec=native.verify_record(record)
    if not supported(spec):
        return update(db,row,"rejected",{"reason":"outside_daily_technical_long_scope"})
    native_row={"record":row["record"],"version":coverage.VERSION,"asof":row["cutoff"]}
    # Native evaluate preserves entries, risk, defined-signal, and
    # chronological robustness requirements. Both fees are still modelled.
    _, current, q, _=native.evaluate(native_row,original,replace(market,cost_bps=market.cost_bps/2),{},{})
    current,target,_,warm,_=native.prepare(coverage.VERSION,spec,current,market,{},{})
    boundary=warm+(len(current)-warm)*3//4
    ranges=((warm,boundary),(boundary,len(current)))
    one=[measure(current,target,a,b,row["cost"]) for a,b in ranges]
    two=[measure(current,target,a,b,row["cost"],True) for a,b in ranges]
    passes=not q["reason"] and all(x["beats_control"] for x in one)
    reason=q["reason"] or (None if passes else "matched_cost_control_not_beaten")
    result={"scope":VERSION,"baseline_one_way_bps":row["cost"],"stress_one_way_bps":2*row["cost"],
            "historical_1x":one,"historical_2x":two,"reason":reason,
            "modelled_cost_not_observed_fills":True}
    return update(db,row,"queued_capacity" if passes else "historical_screen_not_passed",result)


def priority(db,market,now):
    return [r[0].split(":",1)[1] for r in db.execute(
        """SELECT asset FROM native_base_cost WHERE asset LIKE ? AND status IN
           ('awaiting_first_market_bar','observing','queued_capacity','awaiting_1x_review','waiting_original_source','waiting_central_evidence')
           AND (status IN ('awaiting_first_market_bar','observing','queued_capacity')
                OR checked IS NULL OR substr(checked,1,10)<?)
           GROUP BY asset ORDER BY max(status IN ('awaiting_first_market_bar','observing')) DESC,
           max(status='queued_capacity') DESC,min(created),asset LIMIT ?""",
        (market+":%",now.date().isoformat(),MAX_ACTIVE))]


def activate(db,row,bars,market,now):
    if (market.source,market.calendar,market.cost_bps)!=(row["source"],row["calendar"],row["cost"]):
        return None
    anchored=bars.loc[row["anchor"]:]
    origin=anchored.loc[:row["cutoff"]]
    if origin.empty or data.fingerprint(origin)!=row["origin_sha"]:
        return None
    latest=str(anchored.index[-1].date())
    digest=data.fingerprint(anchored)
    start=calendar.future_start(market,now,latest)
    previous=json.loads(row["result"])
    result={**previous,"registered_utc":now.isoformat(),"observed_market_bars":0,"trade_authorized":False}
    db.execute("""UPDATE native_base_cost SET status=?,result=?,start=?,cursor=?,prefix=?,executor=?
                  WHERE asset=? AND id=? AND source=?""",
        (ACTIVE[0],research.canonical(result),start,latest,digest,executor_sha(),*key(row)))
    return ACTIVE[0]


def advance(db,row,bars,market,now):
    outcome=json.loads(row["result"])
    if (market.source,market.calendar,market.cost_bps)!=(row["source"],row["calendar"],row["cost"]) or row["executor"]!=executor_sha():
        return update(db,row,"integrity_hold",{**outcome,"reason":"frozen_source_calendar_cost_or_executor_changed"})
    anchored=bars.loc[row["anchor"]:]
    old=anchored.loc[:row["cursor"]]
    if old.empty or data.fingerprint(old)!=row["prefix"]:
        return update(db,row,"integrity_hold",{**outcome,"reason":"price_prefix_missing_or_revised"})
    latest=str(anchored.index[-1].date())
    if latest<=row["cursor"]:
        return row["status"]
    digest=data.fingerprint(anchored)
    if latest<row["start"]:
        db.execute("""UPDATE native_base_cost SET cursor=?,prefix=?
                      WHERE asset=? AND id=? AND source=?""",(latest,digest,*key(row)))
        return row["status"]
    expected=row["start"] if row["status"]==ACTIVE[0] else calendar.next_session(row["cursor"],market.calendar)
    if latest!=expected:
        return update(db,row,"integrity_hold",{**outcome,"reason":"missed_first_seen_market_session_no_backfill"})
    candle={c:float(anchored[c].iloc[-1]) for c in data.COLUMNS}
    db.execute("INSERT INTO native_base_cost_marks VALUES(?,?,?,?,?,?,?)",
               (*key(row),latest,now.isoformat(),digest,research.canonical(candle)))
    count=db.execute("SELECT COUNT(*) FROM native_base_cost_marks WHERE asset=? AND id=? AND source=?",key(row)).fetchone()[0]
    state="observing"
    outcome.update(observed_market_bars=count,observed_intervals=count-1,latest_session=latest,
                   latest_first_seen_utc=now.isoformat())
    if count>1:
        spec=native.verify_record(json.loads(row["record"]))
        current,target,valid,_,_=native.prepare(coverage.VERSION,spec,anchored,market,{},{})
        start=int(current.index.get_loc(row["start"]))
        if valid.iloc[start-1:len(current)-1].mean()<.8:
            state="integrity_hold"
            outcome["reason"]="insufficient_defined_forward_signals"
        else:
            one=measure(current,target,start,len(current),row["cost"])
            two=measure(current,target,start,len(current),row["cost"],True)
            risk=recovery_risk.reason(one)
            outcome.update(forward_1x=one,forward_2x=two,risk_reason=risk)
            if count-1==TARGET:
                passed=one["beats_control"] and (native.entries(one) or 0)>=native.MIN_ENTRIES and risk is None
                state="forward_1x_positive_research_only" if passed else "forward_1x_unconfirmed"
    db.execute("""UPDATE native_base_cost SET status=?,result=?,cursor=?,prefix=?
                  WHERE asset=? AND id=? AND source=?""",
        (state,research.canonical(outcome),latest,digest,*key(row)))
    return state


def cycle(db,first_rowid,markets,bars_by_asset,now):
    seeded=seed(db,first_rowid,markets,bars_by_asset,now)
    # Existing forward observations get the first pass, before new risk screens.
    for row in db.execute("SELECT * FROM native_base_cost WHERE status IN (?,?)",ACTIVE).fetchall():
        if row["asset"] in markets:
            _isolated(db,row,advance,bars_by_asset[row["asset"]],markets[row["asset"]],now)
    deadline=time.monotonic()+SCREEN_SECONDS
    reviewed=0
    # Oldest-first across available markets and at most one retry per day
    # per rule. New pending exact receipts cannot be starved by source waits.
    available=sorted(markets)
    if available:
        placeholders=",".join("?" for _ in available)
        rows=db.execute(f"""SELECT * FROM native_base_cost WHERE status IN (?,?,?)
              AND (checked IS NULL OR substr(checked,1,10)<?) AND asset IN ({placeholders})
              ORDER BY status='awaiting_1x_review' DESC,created,asset,id LIMIT ?""",
              (*PENDING,now.date().isoformat(),*available,MAX_SCREEN)).fetchall()
        for picked in rows:
            if time.monotonic()>=deadline:
                break
            asset=picked["asset"]
            _isolated(db,picked,review,bars_by_asset[asset],markets[asset],now)
            db.execute("UPDATE native_base_cost SET checked=? WHERE asset=? AND id=? AND source=?",
                       (now.isoformat(),*key(picked)))
            reviewed+=1
    for market_name in sorted({m.name for m in markets.values()}):
        active=db.execute("SELECT count(*) FROM native_base_cost WHERE asset LIKE ? AND status IN (?,?)",
                         (market_name+":%",*ACTIVE)).fetchone()[0]
        if active>=MAX_ACTIVE:
            continue
        waiting=db.execute("""SELECT q.* FROM native_base_cost q WHERE q.asset LIKE ? AND q.status='queued_capacity'
            AND NOT EXISTS(SELECT 1 FROM native_base_cost a WHERE a.asset=q.asset AND a.status IN (?,?))
            ORDER BY q.created,q.asset,q.id LIMIT 30""",(market_name+":%",*ACTIVE)).fetchall()
        activated=set()
        for row in waiting:
            asset=row["asset"]
            if asset in markets and asset not in activated and active<MAX_ACTIVE:
                if _isolated(db,row,activate,bars_by_asset[asset],markets[asset],now)==ACTIVE[0]:
                    active+=1
                    activated.add(asset)
    return {**summary(db),"seeded_this_run":seeded,"reviewed_this_run":reviewed}


def _isolated(db,row,fn,*args):
    db.execute("SAVEPOINT coverage_cost_one")
    try:
        return fn(db,row,*args)
    except (ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:
        db.execute("ROLLBACK TO coverage_cost_one")
        previous=json.loads(row["result"] or "{}")
        return update(db,row,"integrity_hold" if row["status"] in ACTIVE else "audit_blocked",
                      {**previous,"reason":str(exc)[:160]})
    finally:
        db.execute("RELEASE coverage_cost_one")


def summary(db):
    result={"scope":VERSION,"trade_authorized":False,"counts":{},"examples":[]}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='native_base_cost' AND type='table'").fetchone():
        return result
    result["counts"]=dict(db.execute("SELECT status,count(*) FROM native_base_cost GROUP BY status"))
    result["examples"]=[{"asset":row["asset"],"id":row["id"],"state":row["status"],"start":row["start"],
                          "result":json.loads(row["result"] or "{}")}
       for row in db.execute("""SELECT * FROM native_base_cost WHERE status IN
           ('awaiting_first_market_bar','observing','forward_1x_positive_research_only','integrity_hold')
           ORDER BY status IN ('awaiting_first_market_bar','observing') DESC,created DESC LIMIT 20""")]
    return result
