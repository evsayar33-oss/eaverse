"""Research-only daily prospective observations, isolated from the PAPER ledger."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from functools import lru_cache
from pathlib import Path

from . import base_cost, data, recovery_risk, research

VERSION = "daily-base-cost-forward-v1"
TARGET = 90
MAX_ACTIVE_PER_MARKET = 2
QUEUE = "queued_capacity"
SCHEMA = """
CREATE TABLE IF NOT EXISTS base_cost_shadow(
    asset TEXT NOT NULL, rule TEXT NOT NULL, source TEXT NOT NULL,
    registered TEXT NOT NULL, start TEXT NOT NULL, anchor TEXT NOT NULL,
    cutoff TEXT NOT NULL, cursor TEXT NOT NULL, prefix TEXT NOT NULL,
    cost REAL NOT NULL, equity_calendar TEXT, spec TEXT NOT NULL, executor TEXT NOT NULL,
    origin TEXT NOT NULL, status TEXT NOT NULL, result TEXT,
    PRIMARY KEY(asset,rule,source)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_baseline_shadow_per_asset
    ON base_cost_shadow(asset) WHERE status='awaiting_first_market_bar' OR status='observing';
CREATE TABLE IF NOT EXISTS base_cost_shadow_mark(
    asset TEXT NOT NULL, rule TEXT NOT NULL, source TEXT NOT NULL, session TEXT NOT NULL,
    first_seen TEXT NOT NULL, price_prefix TEXT NOT NULL,
    PRIMARY KEY(asset,rule,source,session)
);
"""
ACTIVE = ("awaiting_first_market_bar", "observing")


@lru_cache(maxsize=1)
def executor_sha():
    h = hashlib.sha256(Path(__file__).read_bytes())
    for module in (base_cost, data, recovery_risk, research):
        h.update(Path(module.__file__).read_bytes())
    return h.hexdigest()


def key(row):
    return row["asset"], row["rule"], row["source"]


def next_session(day, calendar):
    day = str(day)
    if calendar:
        import exchange_calendars as xcals
        import pandas as pd
        return xcals.get_calendar(calendar).date_to_session(
            pd.Timestamp(day) + pd.Timedelta(days=1), direction="next"
        ).date().isoformat()
    from datetime import date
    return (date.fromisoformat(day) + timedelta(days=1)).isoformat()


def higher_lane(db, asset, rule):
    return db.execute("""
        SELECT 1 FROM paper WHERE asset=? AND version=? AND json_extract(origin,'$.id')=?
        AND status IN ('active','verified_paper') LIMIT 1
        """, (asset,research.VERSION,rule)).fetchone() is not None


def priority(db, market):
    return [r[0].split(":",1)[1] for r in db.execute(
        """SELECT asset FROM base_cost_shadow WHERE asset LIKE ? AND status IN (?,?,?)
           GROUP BY asset ORDER BY max(status IN (?,?)) DESC,min(registered),asset LIMIT ?""",
        (market+":%", *ACTIVE, QUEUE, *ACTIVE, MAX_ACTIVE_PER_MARKET))]


def has_slot(db, asset, market):
    if db.execute("SELECT 1 FROM base_cost_shadow WHERE asset=? AND status IN (?,?)",
                  (asset,*ACTIVE)).fetchone():
        return False
    active = db.execute("SELECT count(*) FROM base_cost_shadow WHERE asset LIKE ? AND status IN (?,?)",
                        (market.name+":%",*ACTIVE)).fetchone()[0]
    return active < MAX_ACTIVE_PER_MARKET


def future_start(market, now, cutoff):
    if market.calendar:
        import exchange_calendars as xcals
        local_day = now.astimezone(xcals.get_calendar(market.calendar).tz).date()
    else:
        local_day = now.date()
    return next_session(max(local_day.isoformat(), cutoff), market.calendar)


def register(db, asset, market, bars, now, spec, rule, review):
    validation = review["baseline_1x"].get("validation", {})
    if not (validation.get("pass") is True and validation.get("execution_audit") == "matched"):
        return "not_eligible"
    if market.source not in ("coinbase", "yahoo"):
        return "not_eligible_source"
    if higher_lane(db, asset, rule):
        return "tracked_in_existing_paper"
    if db.execute("SELECT 1 FROM base_cost_shadow WHERE asset=? AND rule=? AND source=?",
                  (asset,rule,market.source)).fetchone():
        return "already_registered"
    anchor, cutoff = bars.index[0].date().isoformat(), bars.index[-1].date().isoformat()
    can_start = has_slot(db,asset,market) and not db.execute(
        "SELECT 1 FROM base_cost_shadow WHERE asset=? AND status=?", (asset,QUEUE)).fetchone()
    state = ACTIVE[0] if can_start else QUEUE
    start = future_start(market,now,cutoff) if can_start else ""
    prefix = data.fingerprint(bars)
    origin = {"policy":VERSION, "target_intervals":TARGET, "baseline_1x":review["baseline_1x"],
              "stress_2x_discovery_pass":review["stress_2x_discovery_pass"],
              "stress_2x_validation_pass":review["stress_2x_validation_pass"],
              "price_sha256":prefix, "modelled_cost_not_observed_fills":True, "trade_authorized":False}
    db.execute("""INSERT INTO base_cost_shadow VALUES
        (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)""",
        (asset,rule,market.source,now.isoformat(),start,anchor,cutoff,cutoff,prefix,
         market.cost_bps,market.calendar,research.canonical(spec),executor_sha(),research.canonical(origin),state))
    return "registered_waiting_for_new_data" if can_start else QUEUE


def finish(db, row, state, reason, now):
    result = {"reason":reason, "checked_at":now.isoformat(), "trade_authorized":False}
    db.execute("UPDATE base_cost_shadow SET status=?,result=? WHERE asset=? AND rule=? AND source=?",
               (state,research.canonical(result),*key(row)))
    return state


def advance(db, asset, market, bars, now):
    row = db.execute("SELECT * FROM base_cost_shadow WHERE asset=? AND status IN (?,?)",
                     (asset,*ACTIVE)).fetchone()
    if row is None:
        if not has_slot(db,asset,market):
            return None
        row = db.execute("""SELECT * FROM base_cost_shadow WHERE asset=? AND status=?
                            ORDER BY registered,rule LIMIT 1""",(asset,QUEUE)).fetchone()
        if row is None:
            return None
    if row["source"] != market.source or row["equity_calendar"] != market.calendar or row["cost"] != market.cost_bps:
        return finish(db,row,"integrity_hold","source_calendar_or_cost_changed",now)
    if row["executor"] != executor_sha():
        return finish(db,row,"integrity_hold","frozen_executor_changed",now)
    if higher_lane(db,asset,row["rule"]):
        return finish(db,row,"tracked_in_existing_paper","identical_active_paper_experiment",now)
    anchored = bars.loc[row["anchor"]:]
    old = anchored.loc[:row["cursor"]]
    if old.empty or data.fingerprint(old) != row["prefix"]:
        return finish(db,row,"integrity_hold","price_prefix_missing_or_revised",now)
    latest = anchored.index[-1].date().isoformat()
    if row["status"] == QUEUE:
        start = future_start(market,now,latest)
        result = {"activated_utc":now.isoformat(), "trade_authorized":False}
        db.execute("""UPDATE base_cost_shadow SET status=?,start=?,cursor=?,prefix=?,result=?
                      WHERE asset=? AND rule=? AND source=?""",
                   (ACTIVE[0],start,latest,data.fingerprint(anchored),research.canonical(result),*key(row)))
        return ACTIVE[0]
    if latest <= row["cursor"]:
        return row["status"]
    # Update the integrity watermark for genuinely available pre-start dates
    # without creating a forward sample or trying to backfill any evidence.
    digest = data.fingerprint(anchored)
    if latest < row["start"]:
        db.execute("UPDATE base_cost_shadow SET cursor=?,prefix=? WHERE asset=? AND rule=? AND source=?",
                   (latest,digest,*key(row)))
        return row["status"]
    expected = row["start"] if row["status"] == ACTIVE[0] else next_session(row["cursor"],market.calendar)
    if latest != expected:
        return finish(db,row,"integrity_hold","missed_first_seen_market_session_no_backfill",now)
    db.execute("INSERT INTO base_cost_shadow_mark VALUES(?,?,?,?,?,?)",
               (*key(row),latest,now.isoformat(),digest))
    count = db.execute("SELECT count(*) FROM base_cost_shadow_mark WHERE asset=? AND rule=? AND source=?",
                       key(row)).fetchone()[0]
    state = "observing"
    result = {"observed_intervals":count-1, "observed_market_bars":count,
              "latest_session":latest, "first_seen_utc":now.isoformat(), "trade_authorized":False}
    if count > 1:
        spec = json.loads(row["spec"])
        periods = 252 if market.calendar else 365
        desired = research.target(anchored,research.features(anchored,[spec]),spec,periods)
        start = row["start"]
        stop = anchored.index[-1]
        baseline = base_cost.baseline_paper_review(anchored, desired, start, stop, row["cost"])["baseline_1x"]
        stressed, _, _ = research.paper_metrics(anchored,desired,start,stop,row["cost"],1,final=False,periods=periods)
        result.update(baseline_1x=baseline,stress_2x={k:stressed[k] for k in ("net","benchmark_net","trades","drawdown")})
        if count-1 == TARGET:
            returns, _, _ = research.simulation(anchored, desired, start, stop, row["cost"], delay=research.PAPER_EXECUTION_DELAY)
            risk=recovery_risk.reason(recovery_risk.measure(returns.to_numpy(),anchored.loc[start:stop].index[1:],start))
            result.update(risk_reason=risk)
            state = ("forward_baseline_positive_research_only"
                     if baseline["net"] > max(0,baseline["benchmark_net"]) and
                     baseline["trades"] >= research.PAPER_TRADES and risk is None
                     else "forward_baseline_unconfirmed")
    db.execute("""UPDATE base_cost_shadow SET status=?,result=?,cursor=?,prefix=?
                  WHERE asset=? AND rule=? AND source=?""",
               (state,research.canonical(result),latest,digest,*key(row)))
    return state


def summary(db):
    summary = {"policy":VERSION, "trade_authorized":False, "enrolled":0, "queued":0, "rows":[]}
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='base_cost_shadow'").fetchone():
        return summary
    summary["queued"]=db.execute("SELECT count(*) FROM base_cost_shadow WHERE status=?",(QUEUE,)).fetchone()[0]
    summary["enrolled"]=db.execute("SELECT count(*) FROM base_cost_shadow WHERE start<>\x27\x27").fetchone()[0]
    summary["rows"]=[{"asset":r["asset"],"id":r["rule"],"status":r["status"],"start":r["start"],
                     "registered":r["registered"],"result":json.loads(r["result"]) if r["result"] else None}
                    for r in db.execute("""SELECT * FROM base_cost_shadow ORDER BY
                        status IN ('observing','awaiting_first_market_bar') DESC,registered DESC LIMIT 20""")]
    return summary
