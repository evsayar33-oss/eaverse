"""Source-verified historical spot research on complete intraday OHLCV bars.

The source is the existing Binance V7 signed archive. No cross-venue fills,
unconfirmed bars, daily-to-intraday interpolation, or historical PAPER entry.
Persist exact lane cursors in a small hash chain; unchanged evidence never
replays an already covered rank. Source revisions use new evidence identities.
"""
from collections import Counter
from pathlib import Path
from functools import lru_cache
import json
import pandas as pd
import numpy as np
from . import combination_research as combo, joint_grid as joint, research, foundry

VERSION="eaverse.intraday_joint.v1"
FRAMES=(1,2,3,4,6,8,12)
LANES=joint.TECH+joint.EVENT
COST_BPS=35 # same conservative crypto research cost; foundry doubles it per side
MIN_BARS=120
SLOTS_PER_FRAME=2

def aggregate(hourly,hours):
    """Strict UTC groups. Keep the longest recent contiguous complete segment;
    the before-halt segment is reported, never bridged by a synthetic bar.
    """
    if not isinstance(hourly.index,pd.DatetimeIndex) or not hourly.index.is_unique or not hourly.index.is_monotonic_increasing or hourly.index.tz is None:
        raise ValueError("intraday source clock")
    index=hourly.index.tz_convert("UTC").tz_localize(None)
    if not (index==index.floor("h")).all():raise ValueError("source not hourly")
    bars=hourly[["open","high","low","close","volume"]].copy();bars.index=index
    groups=bars.resample(f"{hours}h",origin="epoch",label="left",closed="left")
    agg=groups.agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"})
    completed=agg.loc[groups.size().eq(hours)]
    if completed.empty:return completed,{"complete_groups":0,"retained_groups":0,"discarded_partial_or_pre_gap_groups":len(agg)}
    gaps=np.flatnonzero(completed.index.to_series().diff().iloc[1:].ne(pd.Timedelta(hours=hours)).to_numpy())
    recent=completed.iloc[int(gaps[-1])+1:] if len(gaps) else completed
    return recent,{"complete_groups":len(completed),"retained_groups":len(recent),
                   "discarded_partial_or_pre_gap_groups":len(agg)-len(recent)}

@lru_cache(maxsize=1)
def events():
    # No macro publication date stamped as an intraday release.
    return tuple(e for e in combo.event_parameter_catalog("1d") if e["name"] in combo.MARKET_EVENTS)

def plan(symbol,hours,lane,rank):
    # Daily grid axis values are interpreted as counts of the actual
    # intraday bars, not as numbers of days. IDs include exact timeframe.
    spec=joint.plan(f"BINANCE_SPOT:{symbol}:{hours}h","1d",lane,rank,events(),len(combo.MARKET_EVENTS),long_only=True)
    return {**spec,"frame":f"{hours}h"}

def total(lane):
    return joint.total("1d",lane,len(events()),len(combo.MARKET_EVENTS),long_only=True)

def evaluate(bars,spec):
    warm=max([spec["risk"]["atr_window"]+3]+[combo.rule_warmup(r) for r in spec["rules"]]+
             [2*e.get("window",1)+e["lookback"]+3 for e in spec["events"]])+spec["confirmation"]+(len(spec["rules"]) if spec["logic"]=="sequence" else 1)
    if len(bars)<warm+MIN_BARS:return {"status":"blocked_history","bars":len(bars),"required":warm+MIN_BARS}
    boundary=warm+(len(bars)-warm)*3//4
    target,valid=combo.technical_target(bars,spec)
    raw,ok=combo.event_gate(bars,spec,{})
    ready=valid&ok
    folds=((warm,boundary),(boundary,len(bars)))
    if any(ready.iloc[a:b].mean()<.8 for a,b in folds):return {"status":"blocked_undefined_signal"}
    control=target.where(ready,0.)
    if spec["events"]:
        starts=(raw&~raw.shift(fill_value=False)).shift(1,fill_value=False)
        if any(starts.iloc[a:b-1].sum()<3 or (~raw&ready).iloc[a:b-1].sum()<3 for a,b in folds):
            return {"status":"blocked_event_occurrences"}
        target=control.where(raw if spec["event_mode"]=="only" else ~raw,0.)
    else:target=control
    result={"status":"evaluated_descriptive","folds":{}}
    for name,(a,b) in zip(("discovery","validation"),folds):
        metrics,path=foundry.execute(bars,target,a,b,spec["risk"],COST_BPS)
        cm,cp=foundry.execute(bars,control if spec["events"] else pd.Series(float(spec["size"]),index=bars.index),
                              a,b,spec["risk"],COST_BPS)
        result["folds"][name]={"metrics":metrics,"returns":path,"matched_control_metrics":cm,"matched_control_returns":cp,
            "from_utc":bars.index[a].isoformat()+"Z","through_utc":bars.index[b-1].isoformat()+"Z",
            "excess_net":metrics["net"]-cm["net"]}
    return result

def restore(path,symbol):
    ranks={};identities={};counts={};previous="";records=0
    if path and Path(path).exists():
        with Path(path).open() as f:
            for line in f:
                r=json.loads(line)
                if r["symbol"]!=symbol or r["schema"]!=VERSION or r["previous_sha256"]!=previous or r["sha256"]!=research.digest({k:v for k,v in r.items() if k!="sha256"}):
                    raise ValueError("intraday evidence chain")
                for x in r["attempts"]:
                    key=(r["source_sha256"],x["frame"],x["lane"])
                    expected=ranks.get(key,0)
                    if str(expected)!=x["rank"]:raise ValueError("intraday rank gap")
                    ranks[key]=expected+1
                    status=x["status"]
                    counts.setdefault(key,Counter())[status]+=1
                    identity=(r["source_sha256"],x["id"])
                    if status not in ("covered_existing","blocked_existing"):
                        identities[identity]=status
                previous=r["sha256"];records+=1
    return ranks,identities,counts,previous,records

def run(hourly,manifests,symbol,ledger=None):
    # Caller has already verified the signed archive, manifest coverage and
    # exact hourly calendar. Include the full manifest & timestamped bars in
    # the input identity so source corrections cannot masquerade as old data.
    from . import extended_flow
    if not hourly.index.equals(extended_flow.expected_hours()) or len(manifests)!=len(extended_flow.MONTHS) or any(
            not m.get("checksum_verified") or m.get("asset")!=symbol or m.get("month")!=month or m.get("venue")!="BINANCE_SPOT"
            for m,month in zip(manifests,extended_flow.MONTHS,strict=True)):
        raise ValueError("unverified intraday source")
    source=research.digest([manifests,hourly[["open","high","low","close","volume"]].to_csv(float_format="%.17g")])
    ranks,identities,counts,prev,records=restore(ledger,symbol)
    attempts=[];coverage={}
    for h in FRAMES:
        frame=f"{h}h";bars,quality=aggregate(hourly,h)
        # Each timeframe has independent lane progress. Favor near-neighbor
        # research and advance deep exact lanes independently every cycle.
        visits=sum(ranks.get((source,frame,l),0) for l in LANES)
        for offset in range(SLOTS_PER_FRAME):
            lane=LANES[(visits+offset)%len(LANES)]
            key=(source,frame,lane);r=ranks.get(key,0)
            if r>=total(lane):continue
            spec=plan(symbol,h,lane,r)
            identity=research.digest([VERSION,spec])
            prior=identities.get((source,identity))
            if prior is not None:
                result={"status":"covered_existing" if prior=="evaluated_descriptive" else "blocked_existing"}
            else:
                result=evaluate(bars,spec)
                identities[(source,identity)]=result["status"]
            counts.setdefault(key,Counter())[result["status"]]+=1
            attempts.append({"frame":frame,"lane":lane,"rank":str(r),"id":identity,"spec":spec,**result})
            ranks[key]=r+1
        coverage[frame]={"source_quality":quality,"lanes":{l:{"registered":str(total(l)),"visited":str(ranks.get((source,frame,l),0)),
             "statuses":dict(counts.get((source,frame,l),{}))} for l in LANES}}
    report={"schema":VERSION,"symbol":symbol,"venue":"BINANCE_SPOT","source_sha256":source,
            "source_months":len(manifests),"previous_sha256":prev,"attempts":attempts,"coverage":coverage,
            "counts":dict(Counter(x["status"] for x in attempts)),"historical_only":True,"spot_long_only":True,
            "paper_approved":False,"live_allowed":False}
    report["sha256"]=research.digest(report)
    if ledger and attempts:
        path=Path(ledger);path.parent.mkdir(parents=True,exist_ok=True)
        with path.open("a") as f:f.write(json.dumps(report,sort_keys=True,allow_nan=False)+"\n")
    return report
