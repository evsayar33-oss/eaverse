"""Cross-market causal lead/lag diagnostics using strictly earlier session dates.

No current-date foreign close, filled missing return, or PAPER authorization.
Select only on discovery; validate the frozen choice on the later matched dates.
"""
from __future__ import annotations
import itertools
import numpy as np
import pandas as pd
from . import data, research

VERSION="cross-market-lead-lag-v1"
LAGS=(1,2,3,5)
MIN_MATCH=240
MAX_ASSETS=18
MAX_STALENESS=pd.Timedelta(days=4)


def session_series(bars):
    dates=pd.DatetimeIndex(bars.index)
    if dates.tz is not None:dates=dates.tz_localize(None)
    dates=dates.normalize()
    if dates.has_duplicates or not dates.is_monotonic_increasing:
        raise ValueError("nonunique session dates")
    return pd.DataFrame({"close":bars.close.to_numpy(float),"open":bars.open.to_numpy(float)},index=dates)


def matched(source,target):
    s,t=session_series(source),session_series(target)
    # A source of date D may only be used on target dates strictly after D.
    # 1,2,3,5-bar cumulative changes are observed at the source close.
    x=pd.DataFrame({f"lag{n}":np.log(s.close/s.close.shift(n)) for n in LAGS},index=s.index)
    x["source_date"]=x.index
    y=pd.DataFrame({"future":t.open.shift(-2)/t.open.shift(-1)-1,
                    "control":np.sign(np.log(t.close/t.close.shift(3))),"target_date":t.index},index=t.index)
    daily=np.log(t.close/t.close.shift(1))
    vol20=daily.rolling(20,min_periods=20).std(ddof=0)
    vol60=daily.rolling(60,min_periods=60).std(ddof=0)
    y["target_vol_ratio"]=vol20/vol60.where(vol60>0)
    joined=pd.merge_asof(y.reset_index(drop=True),x.reset_index(drop=True),left_on="target_date",
                         right_on="source_date",direction="backward",allow_exact_matches=False,tolerance=MAX_STALENESS)
    return joined.replace([np.inf,-np.inf],np.nan).dropna(subset=[
        "future","control","target_date","source_date",*(f"lag{n}" for n in LAGS)])


def regime_validation(frame, a, b, lag):
    """Fixed, target-local volatility buckets, no new search or promotion."""
    ratio=frame.target_vol_ratio.to_numpy()
    buckets={"low":ratio<.8,"normal":(ratio>=.8)&(ratio<=1.25),
             "high":ratio>1.25,"unavailable":~np.isfinite(ratio)}
    return {name:{"n":int(mask.sum()),"active":int(np.count_nonzero(frame[f"lag{lag}"].to_numpy()[mask])),
                  "mean_costed":float(a[mask].mean()) if mask.any() else None,
                  "control_mean":float(b[mask].mean()) if mask.any() else None,
                  "paired_excess":float((a-b)[mask].mean()) if mask.any() else None}
            for name,mask in buckets.items()}


def score(frame,lag,sign,cost_bps):
    weight=np.sign(frame[f"lag{lag}"].to_numpy())*sign
    base=frame.control.to_numpy();ret=frame.future.to_numpy()
    # Independent single-session marks: charge every round trip, including
    # flat-to-flat re-entry, rather than pretend overlapping positions are free.
    cost=cost_bps/10000*2
    a=weight*ret-np.abs(weight)*cost
    b=base*ret-np.abs(base)*cost
    return a,b


def inspect_pair(source,target,cost):
    frame=matched(source,target)
    if len(frame)<MIN_MATCH:return None
    boundary=int(.65*len(frame))
    # Two next-open labels near the boundary are excluded from selection.
    train=frame.iloc[:boundary-2];validation=frame.iloc[boundary:]
    if len(train)<120 or len(validation)<60:return None
    trials=[]
    for lag,sign in itertools.product(LAGS,(1,-1)):
        a,b=score(train,lag,sign,cost)
        trials.append((float(np.mean(a-b)),lag,sign))
    excess,lag,sign=max(trials,key=lambda x:(x[0],-x[1],x[2]))
    a,b=score(validation,lag,sign,cost)
    return {"lag":lag,"sign":sign,"train_trials":len(trials),"train_n":len(train),"validation_n":len(validation),
            "train_end":str(train.target_date.iloc[-1].date()),"validation_start":str(validation.target_date.iloc[0].date()),
            "train_excess":excess,"validation_mean_costed":float(a.mean()),"validation_control_mean":float(b.mean()),
            "validation_regimes":{"definition":"20/60 target daily log-return volatility; fixed thresholds 0.8/1.25",
                                  "groups":regime_validation(validation,a,b,lag),"selection_unchanged":True},
            "validation_excess":float((a-b).mean()),"validation_active_marks":int(np.count_nonzero(validation[f"lag{lag}"])),
            "source_fingerprint":data.fingerprint(source),"target_fingerprint":data.fingerprint(target),
            "first_validation_source_date":str(validation.source_date.iloc[0].date()),
            "no_trade_authority":True}


def run(db,panel):
    eligible=sorted(k for k,v in panel.items() if len(v)>=MIN_MATCH+10)
    # Deterministic rotation across the currently available panel, no outcome rank.
    if len(eligible)>MAX_ASSETS:
        day=max(str(panel[k].index[-1]) for k in eligible)
        offset=int(research.digest(day),16)%len(eligible)
        eligible=(eligible[offset:]+eligible[:offset])[:MAX_ASSETS]
    identities={k:data.fingerprint(panel[k]) for k in eligible}
    identity=research.digest([VERSION,identities])
    if db.execute("SELECT 1 FROM attempts WHERE version=? AND asset=? AND id=?",(VERSION,"CROSS_MARKET_PANEL",identity)).fetchone():
        return {"status":"duplicate_not_counted","id":identity}
    costs={m.name:m.cost_bps for m in data.MARKETS}
    rows=[];blocked=0
    for s,t in itertools.permutations(eligible,2):
        if s.split(":")[0]==t.split(":")[0]:continue
        # Only known market costs; cannot fabricate an execution assumption.
        cost=costs.get(t.split(":")[0])
        if cost is None:blocked+=1;continue
        item=inspect_pair(panel[s],panel[t],cost)
        if item is None:blocked+=1;continue
        rows.append({"source":s,"target":t,**item})
    result={"status":"RETROSPECTIVE_DIAGNOSTIC" if rows else "INSUFFICIENT_MATCHED_CROSS_MARKET_DATA",
            "id":identity,"selected_assets":eligible,"panel_assets":len(panel),"evaluated_pairs":len(rows),"blocked_pairs":blocked,
            "matches":rows,"validation_not_used_for_selection":True,"paper_eligible":False,"live_allowed":False}
    if rows:
        db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (VERSION,"CROSS_MARKET_PANEL",identity,"lead_lag",research.canonical({"lags":LAGS,"assets":eligible}),
                    "strict_prior_session_date",identity,max(r["train_end"] for r in rows),"local",
                    research.canonical({"embargo":2,"max_source_staleness_days":4,"roundtrip_cost_multiplier":2}),
                    research.canonical({"pass":False,"paper_eligible":False}),research.canonical(result)))
    # Detailed results are recorded once; summary remains bounded in dashboard.
    return {k:v for k,v in result.items() if k!="matches"}
