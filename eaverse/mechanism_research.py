"""Causal economic mechanisms and discovery-only adaptive hypothesis mutation."""
from __future__ import annotations

import itertools
import json
import math
import os
import random
import time

import numpy as np
import pandas as pd

from . import coverage, data, evidence_policy, foundry, confluence_research as roles, recovery_risk, research

VERSION="coverage-mechanism-v1"
METHODS={
    "liquidity_sweep":(.1,.25,.5,1.),
    "compression_break":(.55,.7,.85,1.),
    "volume_absorption":(1.2,1.5,2.,2.5),
    "robust_reversion":(1.,1.5,2.,2.5),
    "risk_momentum":(.35,.6,1.,1.5),
    "efficiency_trend":(.2,.35,.5,.65),
    "cost_reclaim":(.25,.5,1.,1.5),
    "signed_volume_flow":(.05,.15,.25,.4),
    "semivol_asymmetry":(1.1,1.25,1.5,2.),
    "gap_reversal":(.25,.5,1.,1.5),
    "breakout_retest":(.1,.25,.5,1.),
    "range_expansion":(1.2,1.5,2.,2.5),
}
NAMES=tuple(METHODS)  # frozen original cursor mapping
EXPANDED={
    "parkinson_compression":(.55,.7,.85,1.),
    "dollar_volume_shock":(1.,1.5,2.,3.),
    "percentile_cross":(.1,.2,.3,.4),
    "weighted_cost_reclaim":(.25,.5,1.,1.5),
    "return_acceleration":(.25,.5,1.,1.5),
    "gap_continuation":(.25,.5,1.,1.5),
}
EXPANDED_NAMES=tuple(EXPANDED)
METHODS.update(EXPANDED)
DIRECTIONS=("long_short","long","short")
LANES=("base","synthesis","indicator","higher","adaptive","math_base","math_pair","math_indicator","adaptive_exposure")
POLICY={**foundry.POLICY,"version":VERSION,"mechanism_semantics":"closed-bar_past-baseline_role-synthesis-v1",
        "learning":"discovery_only_frozen_parent_and_mutation_no_validation_feedback",
        "path":"compounded_calendar_week_returns"}
SCHEMA="""
CREATE TABLE IF NOT EXISTS mechanism_cursor(
 asset TEXT,frame TEXT,lane TEXT,position INTEGER NOT NULL,PRIMARY KEY(asset,frame,lane));
CREATE TABLE IF NOT EXISTS mechanism_plan(
 asset TEXT,frame TEXT,lane TEXT,position INTEGER,spec TEXT NOT NULL,parent_id TEXT,
 mutation TEXT,status TEXT NOT NULL,required INTEGER NOT NULL,snapshot TEXT NOT NULL,child_id TEXT NOT NULL,
 PRIMARY KEY(asset,frame,lane,position));
CREATE INDEX IF NOT EXISTS mechanism_plan_pending ON mechanism_plan(asset,frame,lane,status,position);
"""
MIN_BARS=120


def divide(a,b):return a/b.where(b.abs()>1e-12)


def flags(b,rule):
    """Each method returns independent LONG/SHORT flags and exact validity."""
    name=rule["name"];n=rule["n"];k=rule["threshold"]
    c,h,l,o,v=b.close,b.high,b.low,b.open,b.volume
    r=np.log(c).diff()
    tr=foundry.true_range(b)
    atr=tr.shift().rolling(n).mean()
    hi=h.shift().rolling(n).max();lo=l.shift().rolling(n).min()
    clv=divide(2*c-h-l,h-l).mask(h.eq(l),0.)
    if name=="liquidity_sweep":
        a=divide(lo-l,atr);z=divide(h-hi,atr)
        bull=(a>=k)&(c>lo);bear=(z>=k)&(c<hi);valid=a.notna()&z.notna()
    elif name=="compression_break":
        short=r.rolling(max(3,n//2)).std().shift()
        long=r.shift(1).rolling(n).std()
        ratio=divide(short,long)
        bull=(ratio<=k)&(c>hi);bear=(ratio<=k)&(c<lo);valid=ratio.notna()&hi.notna()&lo.notna()
    elif name=="volume_absorption":
        ratio=divide(v,v.shift().rolling(n).mean())
        bull=(ratio>=k)&(clv>.5)&(l<c.shift())
        bear=(ratio>=k)&(clv<-.5)&(h>c.shift())
        valid=ratio.notna()&clv.notna()&c.shift().notna()
    elif name=="robust_reversion":
        past=np.log(c).shift()
        center=past.rolling(n).median()
        mad=past.rolling(n).apply(lambda x:np.median(np.abs(x-np.median(x))),raw=True)
        z=divide(np.log(c)-center,1.4826*mad)
        bull=(z<=-k)&(z>z.shift());bear=(z>=k)&(z<z.shift());valid=z.notna()&z.shift().notna()
    elif name=="risk_momentum":
        score=divide(np.log(c/c.shift(n)),r.shift().rolling(n).std()*math.sqrt(n))
        bull=score>k;bear=score<-k;valid=score.notna()
    elif name=="efficiency_trend":
        score=divide(c-c.shift(n),c.diff().abs().rolling(n).sum())
        bull=score>k;bear=score<-k;valid=score.notna()
    elif name=="cost_reclaim":
        basis=divide((((h+l+c)/3)*v).shift().rolling(n).sum(),v.shift().rolling(n).sum())
        z=divide(c-basis,atr)
        bull=(z>0)&(z.shift()<=0)&(z.shift().rolling(3).min()<=-k)
        bear=(z<0)&(z.shift()>=0)&(z.shift().rolling(3).max()>=k)
        valid=z.notna()&z.shift().rolling(3).min().notna()
    elif name=="signed_volume_flow":
        flow=divide((clv*v).rolling(n).sum(),v.rolling(n).sum())
        bull=(flow>k)&(flow>flow.shift());bear=(flow<-k)&(flow<flow.shift())
        valid=flow.notna()&flow.shift().notna()
    elif name=="semivol_asymmetry":
        up=r.clip(lower=0).pow(2).rolling(n).mean()
        down=r.clip(upper=0).pow(2).rolling(n).mean()
        total=up+down
        # Bounded ratio of semivariances, including one-sided histories.
        skew=divide(up-down,total);bound=(k-1)/(k+1)
        bull=(skew>bound)&(c>c.shift(n));bear=(skew<-bound)&(c<c.shift(n))
        valid=skew.notna()&c.shift(n).notna()
    elif name=="gap_reversal":
        gap=divide(o-c.shift(),atr)
        bull=(gap<=-k)&(c>o)&(clv>.25);bear=(gap>=k)&(c<o)&(clv<-.25)
        valid=gap.notna()&clv.notna()
    elif name=="breakout_retest":
        prior_up=hi.where(c>hi).shift().ffill(limit=3)
        prior_down=lo.where(c<lo).shift().ffill(limit=3)
        bull=(l<=prior_up+k*atr)&(c>prior_up)&prior_up.notna()
        bear=(h>=prior_down-k*atr)&(c<prior_down)&prior_down.notna()
        # No recent breakout is a valid absence, not missing data.
        valid=hi.notna()&lo.notna()&atr.notna()
    elif name=="range_expansion":
        z=divide(tr,tr.shift().rolling(n).median())
        bull=(z>=k)&(clv>.5)&(c>c.shift());bear=(z>=k)&(clv<-.5)&(c<c.shift())
        valid=z.notna()&clv.notna()&c.shift().notna()
    elif name=="parkinson_compression":
        vol=np.log(h/l).pow(2)
        ratio=divide(vol.shift().rolling(max(3,n//2)).mean(),vol.shift().rolling(n).mean())
        bull=(ratio<=k)&(c>hi);bear=(ratio<=k)&(c<lo);valid=ratio.notna()&hi.notna()&lo.notna()
    elif name=="dollar_volume_shock":
        value=np.log((c*v).where(v>0))
        prior=value.shift();med=prior.rolling(n).median()
        mad=prior.rolling(n).apply(lambda q:np.median(np.abs(q-np.median(q))),raw=True)
        shock=divide(value-med,1.4826*mad)
        bull=(shock>=k)&(clv>.5)&(c>c.shift());bear=(shock>=k)&(clv<-.5)&(c<c.shift())
        valid=shock.notna()&clv.notna()&c.shift().notna()
    elif name=="percentile_cross":
        # Compare current close with an entirely prior range quantile.
        low=c.shift().rolling(n).quantile(k);high=c.shift().rolling(n).quantile(1-k)
        bull=(c>low)&(c.shift()<=low.shift());bear=(c<high)&(c.shift()>=high.shift())
        valid=low.notna()&high.notna()&low.shift().notna()&high.shift().notna()
    elif name=="weighted_cost_reclaim":
        # Recent bars have linearly greater weight. This is an OHLCV proxy,
        # not a broker's actual acquisition cost.
        weights=np.arange(1,n+1,dtype=float)
        f=lambda x:x.shift().rolling(n).apply(lambda a:np.dot(a,weights),raw=True)
        basis=divide(f((h+l+c)/3*v),f(v));spread=divide(c-basis,atr)
        bull=(spread>=k)&(spread.shift()<0);bear=(spread<=-k)&(spread.shift()>0)
        valid=spread.notna()&spread.shift().notna()
    elif name=="return_acceleration":
        half=max(3,n//2);recent=np.log(c/c.shift(half))
        previous=recent.shift(half)
        scale=r.shift().rolling(n).std()*math.sqrt(half)
        change=divide(recent-previous,scale)
        bull=(change>k)&(recent>0);bear=(change<-k)&(recent<0);valid=change.notna()
    elif name=="gap_continuation":
        gap=divide(o-c.shift(),atr)
        bull=(gap>=k)&(c>=o)&(clv>.25);bear=(gap<=-k)&(c<=o)&(clv<-.25)
        valid=gap.notna()&clv.notna()
    else:raise ValueError("unknown mechanism")
    valid=valid.fillna(False)
    return bull.fillna(False)&valid,bear.fillna(False)&valid,valid


def rule(name,n=20,variant=1):
    return {"name":name,"n":n,"threshold":METHODS[name][variant%len(METHODS[name])]}


def base_spec(frame,position,short=False):
    cycle,i=divmod(position,len(NAMES));name=NAMES[i]
    windows=(10,14,20,30,50,80) if frame=="1d" else (10,14,20,30,40)
    n=10 if short else windows[(cycle//(len(DIRECTIONS)*4))%len(windows)]
    variant=(1+cycle//len(DIRECTIONS))%4
    return {"frame":frame,"rules":[rule(name,n,variant)],"logic":"all","indicators":[],
            "direction":DIRECTIONS[cycle%len(DIRECTIONS)],"volume_ratio":None,
            "regime":"any","timing":3,"hold":10 if short else 20,"exit":"opposite","size":.5 if short else 1.,
            "risk":{**roles.RISK,"atr_window":10 if short else 14,"stop":2.,"trail":2.5,"tp":None}}


def synthesis(asset,frame,position,lane="synthesis"):
    rng=random.Random(research.digest([VERSION,asset,frame,lane,position]))
    if lane=="indicator":
        variant,i=divmod(position,len(NAMES)*len(roles.FAMILIES))
        method,family=divmod(i,len(roles.FAMILIES))
        names=(NAMES[method],)
        confirmation=roles.FAMILIES[family]
    elif lane=="higher":
        sizes=tuple(math.comb(len(NAMES),n) for n in range(3,len(NAMES)+1))
        variant,i=divmod(position,sum(sizes))
        for size,count in enumerate(sizes,3):
            if i<count:break
            i-=count
        names=roles.combo.unrank(NAMES,size,i);confirmation=None
    else:
        pairs=tuple(itertools.combinations(NAMES,2))
        variant,i=divmod(position,len(pairs));names=pairs[i];confirmation=None
    s=base_spec(frame,position)
    s["rules"]=[rule(n,rng.choice((7,10,14,20,30,50)),rng.randrange(4)) for n in names]
    s["logic"]=("all","any","sequence","majority")[variant%4]
    s["direction"]=DIRECTIONS[(variant//4)%3]
    s["volume_ratio"]=rng.choice((None,1.2,1.5,2.))
    s["regime"]=rng.choice(("any","trend","range","low_vol","high_vol"))
    if confirmation:
        s["indicators"]=[roles.confirmation_rule(confirmation,rng,frame,"state",variant>0)]
    if lane!="indicator" and variant%3==2:
        s["indicators"]=[roles.confirmation_rule(rng.choice(roles.FAMILIES),rng,frame,"state",True)]
    s["hold"]=rng.choice((5,10,20,40));s["exit"]=rng.choice(("opposite","decay","fixed"))
    return s


def original_execution_spec(spec):
    return "adaptive_exposure" not in spec and all(r.get("name") in NAMES for r in spec.get("rules",[]))


def expanded_plan(asset,frame,lane,position):
    """Separate lanes do not remap any previous research identity."""
    rng=random.Random(research.digest([VERSION,"expanded-v1",asset,frame,lane,position]))
    if lane=="math_pair":
        pairs=tuple((a,b) for a in EXPANDED_NAMES for b in NAMES)+tuple(itertools.combinations(EXPANDED_NAMES,2))
        cycle,i=divmod(position,len(pairs));names=pairs[i]
        indicator=None
    elif lane=="math_indicator":
        pairs=tuple(itertools.product(EXPANDED_NAMES,roles.FAMILIES))
        cycle,i=divmod(position,len(pairs));name,indicator=pairs[i];names=(name,)
    else:
        cycle,i=divmod(position,len(EXPANDED_NAMES));names=(EXPANDED_NAMES[i],);indicator=None
    s=base_spec(frame,position)
    windows=(10,14,20,30,50,80) if frame=="1d" else (10,14,20,30,40)
    s["rules"]=[rule(n,windows[(cycle//12)%len(windows)],(cycle//3)%4) for n in names]
    s["direction"]=DIRECTIONS[cycle%3]
    if len(names)>1:s["logic"]=("all","any","sequence","majority")[(cycle//3)%4]
    if indicator:s["indicators"]=[roles.confirmation_rule(indicator,rng,frame,"state",cycle>0)]
    if lane=="adaptive_exposure":
        s["adaptive_exposure"]={"window":rng.choice((10,20,30)),"baseline":rng.choice((30,60,90)),
                               "cap":rng.choice((.5,.75,1.)),"floor":.25}
        s["regime"]=rng.choice(("any","trend","range","low_vol","high_vol"))
        s["risk"].update(stop=rng.choice((1.,1.5,2.,3.)),tp=rng.choice((None,2.,3.,4.)),
                         trail=rng.choice((1.,2.,3.)),staged=rng.choice((True,False)))
        s["hold"]=rng.choice((5,10,20))
    return s


def parent_selection(db,asset,frame,position):
    """No validation column is read. Rotate failure modes and useful parents."""
    buckets={"no_entries":[],"slow_recovery":[],"negative":[],"positive":[]}
    for row in db.execute("""SELECT id,spec,discovered FROM attempts
             WHERE version=? AND asset=? AND family LIKE ? AND spec<>'' ORDER BY rowid DESC LIMIT 240""",
             (VERSION,asset,"mechanism:"+frame+":%")):
        m=json.loads(row["discovered"]).get("metrics",{})
        if not m or not isinstance(m.get("net"),(int,float)):continue
        if m.get("entries",0)<2:bucket="no_entries"
        elif m.get("ruin") or m.get("max_recovery_days") is None or m["max_recovery_days"]>evidence_policy.recovery_limit_days(asset,frame):bucket="slow_recovery"
        elif m["net"]<=0:bucket="negative"
        else:bucket="positive"
        score=m["net"]-max(0,m.get("drawdown",0))
        buckets[bucket].append((score,row["id"],json.loads(row["spec"])))
    order=("slow_recovery","no_entries","negative","positive")
    for offset in range(len(order)):
        reason=order[(position+offset)%len(order)]
        if buckets[reason]:
            candidates=sorted(buckets[reason],key=lambda x:(-x[0],x[1]))
            _,ident,spec=candidates[(position//4)%min(12,len(candidates))]
            return ident,spec,reason
    return None,synthesis(asset,frame,position),"exploration_no_parent"


def adaptive_plan(db,asset,frame,position):
    parent,s,reason=parent_selection(db,asset,frame,position)
    if parent is None:return s,parent,reason
    rng=random.Random(research.digest([VERSION,asset,frame,position,parent,reason]))
    if reason=="no_entries":
        # Less restrictive entry, shorter window or broader confirmation, never
        # downgrade the PAPER proof requirements.
        slot=rng.randrange(len(s["rules"]));r=s["rules"][slot]
        r["threshold"]=METHODS[r["name"]][-1 if r["name"]=="compression_break" else 0];r["n"]=max(5,r["n"]//2)
        s["volume_ratio"]=None;s["regime"]="any";s["logic"]="any" if len(s["rules"])>1 else "all"
        s["timing"]=rng.choice((3,5,7))
    elif reason=="slow_recovery":
        s["risk"].update(stop=rng.choice((1.,1.5,2.)),trail=rng.choice((1.,1.5,2.)),
                         tp=rng.choice((2.,3.,4.)),partial=False,staged=False)
        s["size"]=rng.choice((.25,.5,.75));s["hold"]=rng.choice((5,10,15))
        s["exit"]="fixed";s["regime"]=rng.choice(("any","trend","low_vol"))
    elif reason=="negative":
        # Test a genuinely different hypothesis, including inversion and regime.
        s["reverse"]=not s.get("reverse",False) if rng.choice((True,False)) else s.get("reverse",False)
        s["direction"]=rng.choice(DIRECTIONS);s["regime"]=rng.choice(("range","trend","high_vol","low_vol"))
        if rng.choice((True,False)):
            s["rules"]=[rule(rng.choice(NAMES),rng.choice((10,20,30)),rng.randrange(4))]
            s["logic"]="all"
        s["exit"]=rng.choice(("decay","fixed","opposite"));s["hold"]=rng.choice((5,10,20))
    else:
        slot=rng.randrange(len(s["rules"]));r=s["rules"][slot]
        r["n"]=rng.choice((5,7,10,14,20,30,40,60))
        r["threshold"]=rng.choice(METHODS[r["name"]])
        s["indicators"]=[roles.confirmation_rule(rng.choice(roles.FAMILIES),rng,frame,"state",True)]
        s["volume_ratio"]=rng.choice((None,1.2,1.5))
        s["exit"]=rng.choice(("decay","fixed","opposite"))
    return s,parent,reason


def warmup(spec):
    vals=[2*r["n"]+5 for r in spec["rules"]]+[spec["risk"]["atr_window"]+3]
    for r in spec["indicators"]:
        val=r["bull"]
        vals.append(roles.bank.warmup(val) if r["family"].startswith("bank:") else
                    foundry.warmup({"rules":[val],"risk":{"atr_window":1}}))
    if spec["volume_ratio"] is not None or spec["regime"]!="any":vals.append(45)
    if "adaptive_exposure" in spec:
        a=spec["adaptive_exposure"];vals.append(a["window"]+a["baseline"]+5)
    return max(vals)+spec["timing"]


def targets(daily,spec):
    b=daily if spec["frame"]=="1d" else coverage.weekly(daily)
    pairs=[flags(b,r) for r in spec["rules"]]
    valid=pd.concat([p[2] for p in pairs],axis=1).all(axis=1)
    def combined(side):
        values=[p[side] for p in pairs];logic=spec["logic"]
        if logic=="sequence" and len(values)>1:
            # Earlier triggers can precede the last rule within a frozen window.
            recent=[x.shift(1,fill_value=False).rolling(spec["timing"],min_periods=1).max().eq(1) for x in values[:-1]]
            return values[-1]&pd.concat(recent,axis=1).all(axis=1)
        count=sum(x.astype(int) for x in values)
        return count>= (len(values) if logic=="all" else len(values)//2+1 if logic=="majority" else 1)
    bull,bear=combined(0),combined(1)
    for entry in spec["indicators"]:
        u,d,ok=roles.rule_pair(b,entry);valid &= ok;bull &= u;bear &= d
    if spec["volume_ratio"] is not None:
        vol=divide(b.volume,b.volume.shift().rolling(20).mean())
        valid &= vol.notna();bull &= vol>=spec["volume_ratio"];bear &= vol>=spec["volume_ratio"]
    if spec["regime"]!="any":
        c=b.close;eff=divide((c-c.shift(20)).abs(),c.diff().abs().rolling(20).sum())
        vol=np.log(c).diff().rolling(10).std()
        rel=divide(vol,vol.shift().rolling(20).median())
        if spec["regime"] in ("trend","range"):
            ok=eff>.35 if spec["regime"]=="trend" else eff<=.35;valid &= eff.notna()
        else:
            ok=rel<1 if spec["regime"]=="low_vol" else rel>=1;valid &= rel.notna()
        bull &= ok;bear &= ok
    if spec.get("reverse",False):bull,bear=bear,bull
    conflict=bull&bear;bull &= ~conflict;bear &= ~conflict
    position=0;age=0;path=[]
    for ok,up,dn in zip(valid,bull,bear,strict=True):
        if not ok:position=0;age=0
        elif position:
            age+=1
            opposite=dn if position>0 else up
            continuing=up if position>0 else dn
            if (opposite and spec["exit"]!="fixed") or age>=spec["hold"] or (spec["exit"]=="decay" and not continuing):
                position=0;age=0
        elif up and spec["direction"]!="short":position=1;age=0
        elif dn and spec["direction"]!="long":position=-1;age=0
        path.append(position*spec["size"])
    target=pd.Series(path,index=b.index,dtype=float)
    if "adaptive_exposure" in spec:
        a=spec["adaptive_exposure"]
        vol=np.log(b.close).diff().rolling(a["window"]).std()
        baseline=vol.shift().rolling(a["baseline"]).median()
        scale=divide(baseline,vol).clip(a["floor"],a["cap"])
        valid=valid&scale.notna()
        target=(target*scale).where(valid,0.)
    return b,target,valid


def execute(b,target,start,stop,spec,cost):
    return roles._execute(b,target,start,stop,spec,cost)


def evaluate(db,asset,market,daily,spec,lane):
    identity=research.digest([VERSION,spec])
    if db.execute("SELECT 1 FROM attempts WHERE version=? AND asset=? AND id=?",(VERSION,asset,identity)).fetchone():return "covered_existing",identity
    b=daily if spec["frame"]=="1d" else coverage.weekly(daily)
    warm=warmup(spec)
    if len(b)<warm+MIN_BARS:return "blocked_history",identity
    b,t,valid=targets(daily,spec);boundary=warm+(len(b)-warm)*3//4
    if any(valid.iloc[a:z].mean()<.8 for a,z in ((warm,boundary),(boundary,len(b)))):return "blocked_undefined",identity
    train,p=execute(b,t,warm,boundary,spec,market.cost_bps);test,q=execute(b,t,boundary,len(b),spec,market.cost_bps)
    evidence={"discovery":p,"validation":q};evidence["sha256"]=research.digest(evidence)
    d={"pass":False,"metrics":train,"return_evidence":evidence,"paper_eligible":False}
    v={"metrics":test,"retrospective_only":True,"paper_eligible":False}
    db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
      (VERSION,asset,identity,"mechanism:"+spec["frame"]+":"+lane,research.canonical(spec),market.source,
       data.fingerprint(b),str(b.index[-1].date()),os.getenv("GITHUB_SHA","local"),research.canonical(POLICY),
       research.canonical(d),research.canonical(v)))
    return "evaluated",identity


def run_asset(db,asset,market,bars,deadline=None):
    counts={}
    for frame in ("1d","1w"):
        current=bars if frame=="1d" else coverage.weekly(bars)
        stamp=data.fingerprint(current) if len(current) else "empty"
        for lane in LANES:
            key=(asset,frame,lane)
            row=db.execute("SELECT position FROM mechanism_cursor WHERE asset=? AND frame=? AND lane=?",key).fetchone()
            pos=row[0] if row else 0
            debt=db.execute("""SELECT * FROM mechanism_plan WHERE asset=? AND frame=? AND lane=?
                AND status LIKE 'blocked_%' AND required<=? AND snapshot<>? ORDER BY position LIMIT 1""",
                (*key,len(current),stamp)).fetchone()
            count=len(NAMES) if lane=="base" and frame=="1d" and pos==0 else 3 if frame=="1d" and lane in ("base","synthesis","adaptive") else 1
            base_total=len(NAMES)*len(DIRECTIONS)*4*(6 if frame=="1d" else 5)
            jobs=([(debt["position"],debt)] if debt else [])+[(pos+i,None) for i in range(count) if lane!="base" or pos+i<base_total]
            for rank,frozen in jobs:
                if deadline is not None and time.monotonic()>=deadline:return counts
                if frozen:
                    spec=json.loads(frozen["spec"]);parent=frozen["parent_id"];mutation=frozen["mutation"]
                elif lane=="adaptive":
                    spec,parent,mutation=adaptive_plan(db,asset,frame,rank)
                elif lane.startswith("math_") or lane=="adaptive_exposure":
                    spec=expanded_plan(asset,frame,lane,rank);parent=None;mutation=lane
                else:
                    spec=base_spec(frame,rank) if lane=="base" else synthesis(asset,frame,rank,lane)
                    parent=None;mutation=lane
                status,ident=evaluate(db,asset,market,bars,spec,lane)
                db.execute("INSERT OR REPLACE INTO mechanism_plan VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                           (*key,rank,research.canonical(spec) if status.startswith("blocked_") else "",parent,mutation,status,warmup(spec)+MIN_BARS,stamp,ident))
                if frozen is None:db.execute("INSERT OR REPLACE INTO mechanism_cursor VALUES (?,?,?,?)",(*key,rank+1))
                counts[status]=counts.get(status,0)+1
    return counts


def summary(db):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mechanism_plan'").fetchone()
    rows=[{"market":r[0],"frame":r[1],"assets":r[2],"tests":r[3]} for r in db.execute(
      "SELECT substr(asset,1,instr(asset,':')-1),substr(family,11,2),count(DISTINCT asset),count(*) FROM attempts WHERE version=? GROUP BY 1,2",(VERSION,))]
    return {"version":VERSION,"families":list(NAMES)+list(EXPANDED_NAMES),"tests":sum(x["tests"] for x in rows),"by_market_frame":rows,
            "catalog":{"mechanism_pairs":math.comb(len(NAMES),2),"mechanism_indicator_pairs":len(NAMES)*len(roles.FAMILIES),
                       "higher_mechanism_subsets":2**len(NAMES)-1-len(NAMES)-math.comb(len(NAMES),2),
                       "base_daily":len(NAMES)*12*6,"base_weekly":len(NAMES)*12*5,
                       "expanded_families":len(EXPANDED_NAMES),"expanded_mechanism_pairs":len(EXPANDED_NAMES)*len(NAMES)+math.comb(len(EXPANDED_NAMES),2),
                       "expanded_indicator_pairs":len(EXPANDED_NAMES)*len(roles.FAMILIES)},
            "adaptive_mutations":[{"reason":r[0],"status":r[1],"count":r[2]} for r in db.execute(
              "SELECT mutation,status,count(*) FROM mechanism_plan WHERE lane='adaptive' GROUP BY 1,2")] if exists else [],
            "pending":db.execute("SELECT count(*) FROM mechanism_plan WHERE status LIKE 'blocked_%'").fetchone()[0] if exists else 0}
