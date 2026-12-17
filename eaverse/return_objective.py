"""Descriptive annual net USD return objective; never an admission or trading rule.

Only explicit evaluation windows with at least one elapsed year are annualized.
Do not annualize short forward observations or a validation return over the
entire discovery history. No risk/position sizing change, no strategy pruning.
"""
from datetime import date
import math
from collections import Counter

TARGET=0.25
MIN_DAYS=365
VERSION="net-usd-cagr-observation-v1"

def number(x):
    return type(x) in (float,int) and math.isfinite(x)

def observation(metrics,start,end,*,usd_proven=False):
    m=metrics if isinstance(metrics,dict) else {}
    row={"target":TARGET,"status":"UNMEASURABLE","net":m.get("net") if number(m.get("net")) else None,
         "annual_net_usd":None,"days":None,"drawdown":m.get("drawdown") if number(m.get("drawdown")) else None,
         "sharpe_zero_rf_proxy":m.get("sharpe") if number(m.get("sharpe")) else None,
         "sortino_zero_rf_proxy":m.get("sortino") if number(m.get("sortino")) else None,
         "entries":m.get("entries",m.get("trades")) if number(m.get("entries",m.get("trades"))) else None,
         "risk_adjusted_qualification":False,"admission_effect":False}
    if not usd_proven:
        row["status"]="USD_BASIS_UNVERIFIED";return row
    if row["net"] is None:
        row["status"]="MISSING_NET";return row
    try:
        # Date-only evidence; do not silently infer dates from another window.
        a=date.fromisoformat(start);b=date.fromisoformat(end)
        days=(b-a).days
        if days<=0:raise ValueError("nonpositive span")
    except (ValueError,TypeError):
        row["status"]="EXACT_WINDOW_UNAVAILABLE";return row
    row["days"]=days
    if row["net"]<=-1 or m.get("ruin") is True or m.get("status") in ("ruin","ruin_stress"):
        row["status"]="CAPITAL_RUIN";return row
    if days<MIN_DAYS:
        row["status"]="SHORT_WINDOW_NO_ANNUALIZATION";return row
    if not number(row["entries"]) or row["entries"]<=0:
        row["status"]="TRADE_EVIDENCE_UNAVAILABLE";return row
    try:cagr=math.expm1(math.log1p(row["net"])*365.25/days)
    except (OverflowError,ValueError):
        row["status"]="INVALID_COMPOUNDING";return row
    if not math.isfinite(cagr):
        row["status"]="INVALID_COMPOUNDING";return row
    row["annual_net_usd"]=cagr
    row["status"]="TARGET_OBSERVED" if cagr>=TARGET else "BELOW_TARGET_OBSERVED"
    return row

def usd_asset(asset,source=None):
    # The existing direct USD Coinbase/legacy US-dollar model only.
    # Do NOT infer USD accounting for TRY, cross FX, synthetic metals,
    # stablecoin quote or unspecified future providers.
    return isinstance(asset,str) and asset.startswith("CRYPTO:") and asset.endswith("-USD") and source=="coinbase"

def historical(item,block):
    m=(item.get("origin") or {}).get(block) or {}
    origin=item.get("origin") or {}
    return observation(m,m.get("start"),m.get("end"),usd_proven=usd_asset(item.get("asset"),origin.get("source")))

def forward_state(asset,source,state):
    state=state or {};metrics=state.get("metrics") or {}
    # Only the actual frozen forward observation endpoints, not registration.
    return observation(metrics,state.get("first_observed"),state.get("observed_through"),usd_proven=usd_asset(asset,source))

def summarize(db,entries):
    """Bounded aggregation of existing records; no new tests or ledger changes."""
    groups={"legacy_discovery":Counter(),"legacy_validation":Counter(),"native_forward":Counter()}
    for item in entries:
        for block in ("discovery","validation"):
            groups["legacy_"+block][historical(item,block)["status"]]+=1
    # Native candidates with a forward state only, streamed; no row duplication
    # in the dashboard and no read of past test outcomes as a selection filter.
    import json
    for asset,source,raw in db.execute("SELECT asset,source,forward FROM native_paper_candidates WHERE forward IS NOT NULL AND forward<>''"):
        state=json.loads(raw)
        groups["native_forward"][forward_state(asset,source,state)["status"]]+=1
    return {"version":VERSION,"annual_target":TARGET,"minimum_days":MIN_DAYS,
            "status_counts":{k:dict(v) for k,v in groups.items()},
            "research_only":True,"admission_effect":False,"live_allowed":False,
            "note":"Observed CAGR, not expected return; short and missing-evidence windows remain visible. Sharpe fields, if present, use the existing zero-risk-free proxy. No gate change."}
