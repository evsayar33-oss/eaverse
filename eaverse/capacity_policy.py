"""Evidence-based bounded capacity control for autonomous research runs."""
from __future__ import annotations
import statistics

SCHEMA = """CREATE TABLE IF NOT EXISTS run_capacity(
 stamp TEXT PRIMARY KEY, elapsed_seconds REAL NOT NULL, scheduled INTEGER NOT NULL,
 screened INTEGER NOT NULL, deferred INTEGER NOT NULL, new_trials INTEGER NOT NULL,
 budget INTEGER NOT NULL, event_budget INTEGER NOT NULL, assets_per_market INTEGER NOT NULL,
 screen_seconds REAL)"""
TARGET_SECONDS = 12 * 60

def initialize(db):
    db.execute(SCHEMA)
    if "screen_seconds" not in {r[1] for r in db.execute("PRAGMA table_info(run_capacity)")}:
        db.execute("ALTER TABLE run_capacity ADD COLUMN screen_seconds REAL")


def choose(db, budget_ceiling, event_ceiling, asset_ceiling):
    initialize(db)
    # Earlier total-cycle durations include conditional/forward candidate
    # processing and cannot measure the bounded primary screening phase.
    rows=list(db.execute("""SELECT * FROM run_capacity WHERE screen_seconds IS NOT NULL
        AND screen_seconds>=0 AND scheduled>0 AND deferred>=0 AND deferred<=scheduled
        ORDER BY stamp DESC LIMIT 5"""))
    if len(rows)<3:
        return {"budget":min(48,budget_ceiling),"event_budget":min(12,event_ceiling),
                "assets_per_market":min(50,asset_ceiling),"mode":"warmup","samples":len(rows)}
    elapsed=statistics.median(float(r["screen_seconds"]) for r in rows)
    completion=statistics.median((r["scheduled"]-r["deferred"])/max(1,r["scheduled"]) for r in rows)
    # A quiet historical median can conceal sudden resource pressure.
    # Require two recent overloaded screens or a severe single overrun with
    # actual deferred work. Provider outages without deferred work are not
    # a reason to shrink a fast screening budget.
    recent=rows[:2]
    def pressure(r):
        return r["screen_seconds"]>TARGET_SECONDS or (r["scheduled"]-r["deferred"])/r["scheduled"]<.7
    severe=rows[0]["screen_seconds"]>1.5*TARGET_SECONDS and rows[0]["deferred"]>0
    sustained=all(pressure(r) for r in recent)
    if severe or sustained or elapsed>TARGET_SECONDS or completion<.7:
        factor=.75;reason="recent_pressure" if severe or sustained else "median_pressure"
    elif elapsed<TARGET_SECONDS*.72 and completion>=.9 and not any(pressure(r) for r in recent):
        factor=1.15;reason="measured_headroom"
    else:
        factor=1.;reason="await_stable_headroom"
    last=rows[0]
    # A minimum automatic target is never permission to override an explicit
    # caller ceiling (notably event_budget=0 for technical-only runs).
    clamp=lambda value,low,high,ceiling:min(ceiling,max(low,min(high,int(round(value)))))
    return {"budget":clamp(last["budget"]*factor,24,96,budget_ceiling),
            "event_budget":clamp(last["event_budget"]*factor,6,18,event_ceiling),
            "assets_per_market":clamp(last["assets_per_market"]*factor,24,72,asset_ceiling),
            "mode":"increase" if factor>1 else "backoff" if factor<1 else "hold","samples":len(rows),
            "median_elapsed_seconds":round(elapsed,1),"median_completion_ratio":round(completion,3),
            "capacity_reason":reason,"recent_pressure_count":sum(pressure(r) for r in recent)}

def record(db,stamp,elapsed,markets,deferred,new_trials,settings,*,screen_seconds=None):
    scheduled=sum(x.get("scheduled",0) for x in markets.values());screened=sum(x.get("screened",0)+x.get("short_history",0) for x in markets.values())
    initialize(db)
    screen_seconds=elapsed if screen_seconds is None else screen_seconds
    db.execute("INSERT OR REPLACE INTO run_capacity VALUES (?,?,?,?,?,?,?,?,?,?)",
        (stamp,elapsed,scheduled,screened,deferred,new_trials,settings["budget"],settings["event_budget"],
         settings["assets_per_market"],screen_seconds))
    return {**settings,"elapsed_seconds":round(elapsed,1),"screen_seconds":round(screen_seconds,1),
            "scheduled":scheduled,"screened":screened,"deferred":deferred,
            "completion_ratio":round(screened/max(1,scheduled),3),
            "processed_ratio":round((scheduled-deferred)/max(1,scheduled),3)}
