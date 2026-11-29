"""Role-aware strategy synthesis: trend, trigger, confirmation, holding and exit.

Immutable, per-asset catalog. Existing generic combination and PAPER hypotheses
are never rewritten. All decisions use completed bars; executions are next-open.
"""
from __future__ import annotations

import itertools
import math
import os
import random
import time
from functools import lru_cache

import numpy as np
import pandas as pd

from . import combination_research as combo, coverage, data, foundry, indicator_bank as bank, recovery_risk, research, surface

VERSION = "coverage-role-confluence-v1"
FRAMES = ("1d", "1w")
BASE_STACK = (9, 21, 50, 100)
STACK_WINDOWS = (5, 8, 9, 12, 13, 20, 21, 26, 34, 50, 55, 100, 150, 200)
STACK_PRESETS = (BASE_STACK, (5,13,34,89), (8,21,55,100), (9,21,50,200), (5,12,26,50), (5,9,21,50))
STACKS = STACK_PRESETS + tuple(x for x in itertools.combinations(STACK_WINDOWS, 4) if x not in STACK_PRESETS)
ENTRIES = ("alignment", "fast_cross", "pullback", "breakout", "state")
EXITS = ("stack_break", "fast_cross", "price_fast", "slow_cross", "opposite_stack")
DIRECTIONS = ("long", "short", "long_short")
VOLUME = (1.5, None, 1.2, 2.)
CONFIRM = ("all", "any", "majority", "balanced")
CONTEXT = ("off", "aligned", "weighted")
FAMILIES = combo.BANK + combo.LEGACY
CURATED = (("bank:supertrend","bank:rsi"), ("bank:wavetrend","bank:stochastic_rsi"),
           ("bank:ichimoku","bank:cmf","bank:adx"), ("bank:bollinger","bank:cci","bank:rsi"),
           tuple("bank:"+x for x in bank.REQUESTED), ("legacy:obv","bank:macd","bank:mfi"))
LANES = ("foundation", "curated", "indicator_roles", "protective", "multi_frame", "single", "pair", "higher", "stack_settings", "settings")
MIN_BARS = 120
POLICY = {**foundry.POLICY, "version": VERSION,
          "role_semantics": "directional_trend_trigger_confirmation_persistent_exit_v1",
          "higher_timeframe": "previous_completed_week_or_month_only",
          "path": "compounded_calendar_week_returns",
          "min_bars": MIN_BARS, "catalog": "finite_base_and_family_subsets_plus_seeded_settings"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS role_confluence_cursor(
 asset TEXT NOT NULL,frame TEXT NOT NULL,lane TEXT NOT NULL,version TEXT NOT NULL,
 next_rank TEXT NOT NULL,PRIMARY KEY(asset,frame,lane,version));
CREATE TABLE IF NOT EXISTS role_confluence_pending(
 asset TEXT NOT NULL,frame TEXT NOT NULL,lane TEXT NOT NULL,version TEXT NOT NULL,
 rank TEXT NOT NULL,reason TEXT NOT NULL,required INTEGER NOT NULL,snapshot TEXT NOT NULL,
 PRIMARY KEY(asset,frame,lane,version,rank));
"""

# Neutral activity/strength measures confirm either direction, never create a short
# just because a bullish rule is false.
NEUTRAL_LEGACY = {
    "volume": (1.2, "above"), "volume_pct": (20, "above"), "volume_z": (1, "above"),
    "adx": (25, "above"), "adx_multi": (25, "above"), "low_vol": (1, "below"),
    "atr": (2, "above"), "atr_pct": (2, "above"), "range_pct": (2, "above"),
    "realized_vol_pct": (2, "above"),
}
RECOVERY = {"rsi": (30,70), "stochastic": (20,80), "stochastic_rsi": (20,80),
            "williams_r": (-80,-20), "mfi": (20,80), "wavetrend": (-53,53),
            "cci": (-100,100), "bollinger": (0,1), "ultimate_oscillator": (30,70)}
FLOW = {"volume", "volume_pct", "volume_z", "obv", "flow_ratio", "cmf",
        "mfi", "chaikin_oscillator", "vwma", "cost_pct", "cost_z"}
TREND = {"ichimoku","supertrend","aroon","dmi","vortex","kama","ema","sma",
         "macd","macd_multi","ppo","trix","tsi","breakout","donchian"}
STRENGTH = set(NEUTRAL_LEGACY) | {"adx"}
RISK = {"atr_window":14,"stop":None,"tp":None,"trail":None,"partial":False,"staged":False,"max_hold":None}
ROLE_TRENDS=tuple(k for k in FAMILIES if k.split(":",1)[1] in TREND | {"keltner","momentum","rsi_trend","bollinger"})
ROLE_TRIGGERS=tuple(k for k in FAMILIES if k.split(":",1)[1] not in STRENGTH)
ROLE_PRIORITY=(("bank:supertrend","bank:wavetrend"),("bank:ichimoku","bank:rsi"),
               ("bank:supertrend","bank:stochastic_rsi"),("bank:macd","bank:cci"),
               ("bank:bollinger","bank:stochastic_rsi"),("bank:kama","bank:mfi"))
ROLE_PAIRS=ROLE_PRIORITY+tuple((a,b) for a,b in itertools.product(ROLE_TRENDS,ROLE_TRIGGERS)
                              if a!=b and (a,b) not in ROLE_PRIORITY)
ROLE_EXIT=("trend_break","opposite_trend","trigger_reverse")
# Test risk as a separate economic mechanism early, not after millions of
# indicator ranks. These controls are registered before observing any result.
PROTECTIVE_BASES=(("foundation",0),("foundation",3),("foundation",15),("foundation",5),
                  ("foundation",9),("curated",0),("indicator_roles",0),("foundation",4),
                  ("foundation",17),("foundation",12),("curated",4),("indicator_roles",1)) + tuple(
                  (lane,i) for lane,n in (("foundation",27),("curated",6),("indicator_roles",6))
                  for i in range(n) if (lane,i) not in (("foundation",0),("foundation",3),("foundation",15),
                  ("foundation",5),("foundation",9),("curated",0),("indicator_roles",0),("foundation",4),
                  ("foundation",17),("foundation",12),("curated",4),("indicator_roles",1)))
# stop, take-profit, trailing, max-hold, partial, staged, exposure, exit variant.
PROTECTIVE_VARIANTS=(
    (1.5,None,2.,None,False,False,1.,0),
    (2.,3.,2.,20,False,False,1.,1),
    (1.,2.,None,10,False,False,1.,1),
    (2.5,5.,2.5,40,False,False,1.,0),
    (3.,4.,2.,None,True,False,1.,2),
    (None,None,1.5,20,False,False,1.,1),
    (2.,None,2.,None,False,True,.5,0),
    (1.5,3.,1.5,10,True,True,.5,1),
    (None,3.,None,10,False,False,.5,2),
    (3.,None,3.,40,False,False,.75,0),
    (None,None,None,20,False,False,1.,1),
    (None,None,None,None,False,False,.5,2),
)




def group(key):
    name=key.split(":",1)[1]
    if name in FLOW: return "flow"
    if name in TREND: return "trend"
    if name in STRENGTH: return "strength"
    return "momentum"


def confirmation_rule(key,rng,frame,mode="state",varied=False):
    """Build explicit, separate bullish/bearish rules with economic semantics."""
    kind,name=key.split(":",1)
    if kind=="bank":
        r=bank.choose(name,rng,default=not varied,frame=frame)
        metric=r["metric"]
        # Directional meaning depends on metric, not the family label alone.
        if name=="adx" or (name=="bollinger" and metric=="bandwidth"):
            level=25 if name=="adx" else 5
            if varied: level=rng.choice((15,20,25,30,35) if name=="adx" else (2,3,5,8,10))
            a={**r,"op":"above","level":level}
            return {"family":key,"bull":a,"bear":a}
        center=(.5 if name=="bollinger" else -50 if name=="williams_r" else
                50 if name in {"rsi","stochastic","stochastic_rsi","mfi","donchian","ultimate_oscillator"} else 0)
        if metric in {"cross","signal_spread","histogram"}: center=0
        levels=RECOVERY.get(name) if mode=="recovery" and metric in {"line","k","d","percent_b","value"} else None
        if levels and (name not in {"rsi","stochastic","stochastic_rsi","bollinger","wavetrend"} or
                       metric in {"line","k","d","percent_b"}):
            up,down=levels; op1,op2="cross_up","cross_down"
        else:
            up=down=center;op1,op2=("cross_up","cross_down") if mode!="state" else ("above","below")
            if varied and mode=="state":
                # Symmetric dead band; neutral readings are neither direction.
                band={.5:.1,50:5,-50:5}.get(center,0)
                up,down=center+band,center-band
        return {"family":key,"bull":{**r,"op":op1,"level":up},"bear":{**r,"op":op2,"level":down}}
    r=list(combo.legacy_default(name) if not varied else foundry.choose_rule(frame,name,rng))
    if name in NEUTRAL_LEGACY:
        level,op=NEUTRAL_LEGACY[name];r[-2]=level
        r[-1]=op
        return {"family":key,"bull":r,"bear":r}
    if r[0]=="surface":
        center=50 if name in {"rsi_recovery","rsi_trend","stoch_recovery"} else 0
        up=down=center
        if mode=="recovery" and name in {"rsi_recovery","rsi_trend","stoch_recovery"}: up,down=(30,70) if name!="stoch_recovery" else (20,80)
        bull=r[:-2]+[up,"above" if mode=="state" else "cross_up"]
        bear=r[:-2]+[down,"below" if mode=="state" else "cross_down"]
    else:
        bull=r.copy();bear=r.copy()
        if name in {"rsi_multi","stochastic_multi"}:
            i=2 if name=="rsi_multi" else 3
            bull[i],bear[i]=(30,70) if mode=="recovery" else (50,50)
        bull[-1]="above" if mode=="state" else "cross_up"
        bear[-1]="below" if mode=="state" else "cross_down"
    return {"family":key,"bull":bull,"bear":bear}


@lru_cache(maxsize=1)
def foundation_grid():
    # Direction changes fastest. Exact requested stack and volume 1.5 first.
    priority=tuple(("stack_break",context,win,vol,entry,d)
                   for context,win,vol,entry in (("off",3,1.5,"alignment"),("off",1,None,"alignment"),
                                                ("off",1,1.5,"fast_cross"),("off",1,1.2,"pullback"),
                                                ("weighted",3,1.5,"alignment"),("off",1,None,"state"),("aligned",1,1.2,"state"),
                                                ("off",1,1.5,"breakout")) for d in DIRECTIONS)
    rest=itertools.product(EXITS,CONTEXT,(1,3,5),VOLUME,ENTRIES,DIRECTIONS)
    return priority+tuple(x for x in rest if x not in priority and (x[4]!="state" or x[2]==1))


@lru_cache(maxsize=1)
def higher_counts():
    return tuple(math.comb(len(FAMILIES),k) for k in range(3,len(FAMILIES)+1))


def higher_subset(rank):
    counts=higher_counts()
    # Round-robin subset sizes, not an exponential prefix of triples.
    lo,hi=0,max(counts)
    while lo+1<hi:
        mid=(lo+hi)//2
        if sum(min(mid,c) for c in counts)<=rank: lo=mid
        else: hi=mid
    offset=rank-sum(min(lo,c) for c in counts)
    sizes=[k for k,c in enumerate(counts,3) if c>lo]
    return combo.unrank(FAMILIES,sizes[offset],lo)


def total(lane):
    variants=len(DIRECTIONS)*len(CONFIRM)*len(ENTRIES)*len(VOLUME)*3
    return {"foundation":len(foundation_grid()),"single":len(FAMILIES)*len(DIRECTIONS)*len(ENTRIES)*len(VOLUME)*3,
            "curated":len(CURATED)*len(DIRECTIONS)*len(CONFIRM)*len(ENTRIES)*len(VOLUME)*3,
            "indicator_roles":len(ROLE_PAIRS)*(len(FAMILIES)-1)*len(DIRECTIONS)*len(VOLUME)*3*len(ROLE_EXIT),
            "protective":len(PROTECTIVE_BASES)*len(PROTECTIVE_VARIANTS),
            "multi_frame":len(FAMILIES)**2*len(DIRECTIONS)*3,
            "pair":math.comb(len(FAMILIES),2)*variants,
            "higher":sum(higher_counts())*variants,"stack_settings":len(STACKS)*len(DIRECTIONS)*len(ENTRIES)*len(VOLUME),
            "settings":None}[lane]


def plan(asset,frame,lane,rank):
    if rank<0 or (total(lane) is not None and rank>=total(lane)): raise ValueError("confluence rank out of range")
    if lane=="protective":
        cycle,offset=divmod(rank,len(PROTECTIVE_BASES))
        base_lane,base_rank=PROTECTIVE_BASES[offset]
        spec=plan(asset,frame,base_lane,base_rank)
        sl,tp,trail,hold,partial,staged,size,exit_mode=PROTECTIVE_VARIANTS[(cycle+offset)%len(PROTECTIVE_VARIANTS)]
        spec["risk"]={**spec["risk"],"stop":sl,"tp":tp,"trail":trail,"max_hold":hold,
                      "partial":partial,"staged":staged}
        spec["size"]=size
        if exit_mode: spec["exit"]=(ROLE_EXIT if spec.get("trend_rule") else EXITS)[exit_mode]
        return spec
    rng=random.Random(research.digest([VERSION,asset,frame,lane,str(rank)]))
    periods=BASE_STACK;entry="alignment";exit_="stack_break";direction="long"
    volume=1.5;window=1;context="off";names=();logic="all";mode="state";risk=RISK.copy()
    breakout=20;volume_window=20;size=1.;confirmation_window=1;role_fields={}
    if lane=="foundation":
        exit_,context,window,volume,entry,direction=foundation_grid()[rank]
    elif lane=="indicator_roles":
        cycle,offset=divmod(rank,len(ROLE_PAIRS))
        trend,trigger=ROLE_PAIRS[offset]
        cycle,di=divmod(cycle,len(DIRECTIONS))
        cycle,vo=divmod(cycle,len(VOLUME))
        cycle,mo=divmod(cycle,3)
        cycle,ex=divmod(cycle,len(ROLE_EXIT))
        direction=DIRECTIONS[(di+offset)%len(DIRECTIONS)]
        volume=(1.2,None,1.5,2.)[(vo+offset%2)%len(VOLUME)]
        trigger_mode=("recovery","cross","state")[mo]
        exit_=ROLE_EXIT[ex];entry="indicator_trigger";periods=None;window=3
        pool=tuple(k for k in FAMILIES if k not in (trend,trigger))
        names=() if cycle==0 else (pool[cycle-1],)
        # Explicit trend and entry trigger; neither needs an EMA anchor.
        role_fields={"trend_rule":confirmation_rule(trend,rng,frame,"state"),
                     "trigger_rule":confirmation_rule(trigger,rng,frame,trigger_mode)}
    elif lane=="multi_frame":
        # Ordered roles matter: higher-frame gate vs lower-frame confirmation.
        cycle,offset=divmod(rank,len(FAMILIES)**2)
        diagonal,high=divmod(offset,len(FAMILIES))
        low=(high+diagonal)%len(FAMILIES)
        direction=DIRECTIONS[(cycle+offset)%len(DIRECTIONS)]
        mode=("state","cross","recovery")[cycle//len(DIRECTIONS)]
        entry="state";volume=None;names=(FAMILIES[low],)
        higher_frame="1w" if frame=="1d" else "1mo"
        role_fields={"higher_rule":confirmation_rule(FAMILIES[high],rng,higher_frame,"state"),
                     "higher_frame":higher_frame}
    elif lane in ("curated","single","pair","higher"):
        # Enumerate each family/subset before advancing to the next setting.
        subsets=len(CURATED) if lane=="curated" else len(FAMILIES) if lane=="single" else math.comb(len(FAMILIES),2) if lane=="pair" else sum(higher_counts())
        cycle,offset=divmod(rank,subsets)
        names=CURATED[offset] if lane=="curated" else (FAMILIES[offset],) if lane=="single" else combo.unrank(FAMILIES,2,offset) if lane=="pair" else higher_subset(offset)
        cycle,di=divmod(cycle,len(DIRECTIONS))
        cycle,en=divmod(cycle,len(ENTRIES))
        cycle,vo=divmod(cycle,len(VOLUME))
        cycle,mo=divmod(cycle,3)
        # Isolate each confirmation on a permissive trend-state control first.
        # For large subsets rotate voting, direction and trigger by subset rank:
        # otherwise all/long/one trigger could dominate for quadrillions of ranks.
        entry_options=("state","pullback","alignment","fast_cross","breakout")
        volume_options=(None,1.2,1.5,2.)
        if lane in ("pair","higher"):
            di=(di+offset)%len(DIRECTIONS)
            en=(en+offset%3)%len(ENTRIES)
            vo=(vo+offset%2)%len(VOLUME)
            vote_index=(cycle+offset)%len(CONFIRM)
        elif lane=="curated":
            di=(di+offset)%len(DIRECTIONS)
            vo=(vo+1)%len(VOLUME)
            vote_index=(cycle+offset)%len(CONFIRM)
        else:
            vote_index=0
        direction=DIRECTIONS[di];entry=entry_options[en];volume=volume_options[vo]
        mode=("state","cross","recovery")[mo]
        logic=CONFIRM[vote_index]
        window=3 if mode!="state" and entry!="state" else 1
    elif lane=="stack_settings":
        cycle,offset=divmod(rank,len(STACKS));periods=STACKS[offset]
        cycle,di=divmod(cycle,len(DIRECTIONS));direction=DIRECTIONS[di]
        cycle,en=divmod(cycle,len(ENTRIES));entry=ENTRIES[en]
        volume=VOLUME[cycle]
    elif lane=="settings":
        # Advance forever through reproducible parameter variants, independent of results.
        periods=rng.choice(STACKS);entry=rng.choice(ENTRIES);exit_=rng.choice(EXITS+("confirmation_reverse",))
        direction=rng.choice(DIRECTIONS);volume=rng.choice((None,1.,1.2,1.5,2.,3.))
        window=rng.choice((1,2,3,5,10));context=rng.choice(CONTEXT)
        confirmation_window=rng.choice((1,2,3,5))
        names=tuple(sorted(rng.sample(FAMILIES,rng.choice((1,2,3,4,5,7)))))
        logic=rng.choice(CONFIRM);mode=rng.choice(("state","cross","recovery"))
        if entry=="state": window=1
        if len(names)==1: logic="all"
        volume_window=rng.choice((5,10,20,30,50));breakout=rng.choice((10,20,40,60))
        size=rng.choice((.25,.5,.75,1.))
        risk.update(atr_window=rng.choice((7,14,21,28)),stop=rng.choice((None,1.,2.,3.)),
                    tp=rng.choice((None,2.,4.,6.)),trail=rng.choice((None,1.5,2.,3.)),
                    staged=rng.choice((False,True)),max_hold=rng.choice((None,10,20,40)))
        risk["partial"]=risk["tp"] is not None and rng.choice((False,True))
        if rank%2:
            trend,trigger=rng.choice(ROLE_PAIRS)
            def directional(key,role_mode):
                # A parameter variant such as Bollinger bandwidth is purely
                # activity/strength and cannot serve as a directional anchor.
                for _ in range(16):
                    r=confirmation_rule(key,rng,frame,role_mode,True)
                    if r["bull"]!=r["bear"]: return r
                return confirmation_rule(key,rng,frame,role_mode)
            role_fields={"trend_rule":directional(trend,"state"),"trigger_rule":directional(trigger,mode)}
            periods=None;entry="indicator_trigger";exit_=rng.choice(ROLE_EXIT+("confirmation_reverse",))
            # Extra confirmation cannot repeat the exact primary family role.
            names=tuple(k for k in names if k not in (trend,trigger))
            if len(names)<2: logic="all"
            if not names and exit_=="confirmation_reverse": exit_="trend_break"
    else: raise ValueError("unknown confluence lane")
    rules=[confirmation_rule(k,rng,frame,mode,lane=="settings") for k in names]
    return {"frame":frame,"periods":list(periods) if periods else None,"entry":entry,"exit":exit_,"direction":direction,
            "volume_ratio":volume,"volume_window":volume_window if volume is not None else None,
            "trigger_window":window,"confirmation_window":confirmation_window,"breakout_window":breakout if entry=="breakout" else None,
            "context":context,"rules":rules,"logic":logic,"size":size,"risk":risk,**role_fields}


def warmup(spec):
    warm=max(spec["periods"] or [1])+2
    if spec["volume_ratio"] is not None: warm=max(warm,spec["volume_window"]+2)
    if spec["breakout_window"]: warm=max(warm,spec["breakout_window"]+2)
    for r in spec["rules"]+[spec[k] for k in ("trend_rule","trigger_rule") if k in spec]:
        for direction in ("bull","bear"):
            value=r[direction]
            warm=max(warm,bank.warmup(value) if r["family"].startswith("bank:") else foundry.warmup({"rules":[value],"risk":{"atr_window":1}}))
    if spec.get("higher_rule"):
        r=spec["higher_rule"]
        high_warm=max(bank.warmup(r[k]) if r["family"].startswith("bank:") else
                      foundry.warmup({"rules":[r[k]],"risk":{"atr_window":1}})
                      for k in ("bull","bear"))
        warm=max(warm,(high_warm+2)*(7 if spec["frame"]=="1d" else 5))
    if spec["context"]!="off": warm=max(warm,21*(7 if spec["frame"]=="1d" else 5)+2)
    return max(warm,spec["risk"]["atr_window"]+3)+max(spec["trigger_window"],spec["confirmation_window"])


def higher_score(daily,current,frame):
    """Map only the previous COMPLETE higher-period close to each lower bar."""
    freq="W-SUN" if frame=="1d" else "M"
    periods=daily.index.to_period(freq)
    close=daily.close.groupby(periods).last()
    # First boundary can start mid-period; never seed a higher EMA with it.
    close=close.iloc[1:]
    fast=close.ewm(span=9,min_periods=9,adjust=False).mean()
    slow=close.ewm(span=21,min_periods=21,adjust=False).mean()
    score=(.5*np.sign(fast-slow)+.25*np.sign(fast.diff())+.25*np.sign(close-fast))
    previous=score.shift(1)
    return pd.Series(previous.reindex(current.index.to_period(freq)).to_numpy(),index=current.index)


def rule_pair(current,r):
    flags=[];valids=[]
    for side in ("bull","bear"):
        value=r[side]
        if r["family"]=="legacy:breakout":
            _,_,n,*_=value
            level=current.high.shift().rolling(n).max() if side=="bull" else current.low.shift().rolling(n).min()
            flag=current.close.gt(level) if side=="bull" else current.close.lt(level)
            valid=level.notna()
            if value[-1].startswith("cross"):
                flag &= ~flag.shift(fill_value=False);valid &= valid.shift(fill_value=False)
        else:
            flag,valid=combo.rule_signal(current,{"family":r["family"],"rule":value})
        flags.append(flag&valid);valids.append(valid)
    return flags[0],flags[1],valids[0]&valids[1]


def higher_rule_pair(daily,current,frame,rule):
    """Only previous calendar period's OHLCV and flags, never partial bars."""
    freq="W-SUN" if frame=="1d" else "M"
    grouped=daily.groupby(daily.index.to_period(freq))
    high=grouped.agg({"open":"first","high":"max","low":"min","close":"last","volume":"sum"}).iloc[1:]
    periods=high.index
    high.index=periods.to_timestamp(how="end").normalize()
    if high.empty:
        return tuple(pd.Series(False,index=current.index) for _ in range(3))
    flags=rule_pair(high,rule)
    def map_previous(flag):
        # Shift the label, rather than forward-fill gaps or partial periods.
        series=pd.Series(flag.to_numpy(),index=periods+1)
        return pd.Series(series.reindex(current.index.to_period(freq)).fillna(False).to_numpy(dtype=bool),
                         index=current.index)
    return tuple(map_previous(flag) for flag in flags)


def vote(flags,rules,logic,index):
    if not flags: return pd.Series(True,index=index)
    if logic=="balanced":
        # Equal weight per economic group, not extra weight for duplicating
        # closely related oscillators. Fixed weights use no future performance.
        groups={}
        for rule,flag in zip(rules,flags,strict=True): groups.setdefault(group(rule["family"]),[]).append(flag)
        means=[sum(x.astype(float) for x in f)/len(f) for f in groups.values()]
        return sum(means)/len(means)>=.6
    return combo.combine(flags,logic)


def targets(daily,spec):
    current=daily if spec["frame"]=="1d" else coverage.weekly(daily)
    c,h,l=current.close,current.high,current.low
    entry=spec["entry"]
    if entry=="indicator_trigger":
        bull,bear,valid=rule_pair(current,spec["trend_rule"])
        lb,sb,trigger_valid=rule_pair(current,spec["trigger_rule"])
        # If a purported directional trend has contradictory votes, stay flat.
        conflict=bull&bear;bull=bull&~conflict;bear=bear&~conflict
        valid &= trigger_valid
        long_trigger=bull&lb;short_trigger=bear&sb
    else:
        a,b,d,e=[c.ewm(span=n,min_periods=n,adjust=False).mean() for n in spec["periods"]]
        valid=a.notna()&b.notna()&d.notna()&e.notna()
        bull=(a>b)&(b>d)&(d>e);bear=(a<b)&(b<d)&(d<e)
        if entry=="alignment":
            long_trigger=bull&~bull.shift(fill_value=False);short_trigger=bear&~bear.shift(fill_value=False)
        elif entry=="fast_cross":
            long_trigger=bull&(a.shift()<=b.shift());short_trigger=bear&(a.shift()>=b.shift())
        elif entry=="pullback":
            long_trigger=bull&(l<=a)&(c>a);short_trigger=bear&(h>=a)&(c<a)
        elif entry=="breakout":
            high=h.shift().rolling(spec["breakout_window"]).max();low=l.shift().rolling(spec["breakout_window"]).min()
            valid &= high.notna()&low.notna()
            long_trigger=bull&(c>high);short_trigger=bear&(c<low)
        elif entry=="state":
            long_trigger=bull;short_trigger=bear
        else: raise ValueError("unknown confluence entry")
        if entry in ("alignment","fast_cross"): valid &= valid.shift(fill_value=False)
    volume_ok=pd.Series(True,index=current.index)
    if spec["volume_ratio"] is not None:
        baseline=current.volume.shift().rolling(spec["volume_window"]).mean()
        ratio=current.volume/baseline.where(baseline>0)
        volume_ok=ratio>=spec["volume_ratio"];valid &= ratio.notna()
    pairs=[rule_pair(current,r) for r in spec["rules"]]
    for _,_,ok in pairs: valid &= ok
    # Independent timing: a support signal can precede the EMA trigger.
    # Rolling windows use past completed bars only, never a future confirmation.
    def confirmed(flag):
        return flag if spec["confirmation_window"]==1 else flag.rolling(spec["confirmation_window"],min_periods=1).max().eq(1)
    volume_ok=confirmed(volume_ok)
    long_confirm=vote([confirmed(x[0]) for x in pairs],spec["rules"],spec["logic"],current.index)
    short_confirm=vote([confirmed(x[1]) for x in pairs],spec["rules"],spec["logic"],current.index)
    if spec.get("higher_rule"):
        high_bull,high_bear,high_valid=higher_rule_pair(daily,current,spec["frame"],spec["higher_rule"])
        valid &= high_valid
        long_confirm &= high_bull
        short_confirm &= high_bear
    if spec["context"]!="off":
        higher=higher_score(daily,current,spec["frame"])
        valid &= higher.notna()
        if spec["context"]=="aligned":
            long_confirm &= higher>0;short_confirm &= higher<0
        elif spec["context"]=="weighted":
            long_confirm &= (2+higher)/3>=.5;short_confirm &= (-2+higher)/3<=-.5
        else: raise ValueError("unknown context")
    win=spec["trigger_window"]
    # Reset a setup whenever the directional stack or source validity breaks.
    # A confirmation may arrive later, but a stale trigger from a prior trend cannot.
    def recent(trigger,trend):
        age=win;out=[]
        for on,ok in zip(trigger,trend&valid,strict=True):
            age=(0 if on else age+1) if ok else win
            out.append(age<win)
        return pd.Series(out,index=current.index)
    enter_long=recent(long_trigger,bull)&bull&volume_ok&long_confirm&valid
    enter_short=recent(short_trigger,bear)&bear&volume_ok&short_confirm&valid
    style=spec["exit"]
    if style in ("stack_break","trend_break"): exit_long,exit_short=~bull,~bear
    elif style=="opposite_trend": exit_long,exit_short=bear,bull
    elif style=="trigger_reverse": exit_long,exit_short=sb&~lb,lb&~sb
    elif style=="fast_cross": exit_long,exit_short=a<=b,a>=b
    elif style=="price_fast": exit_long,exit_short=c<a,c>a
    elif style=="slow_cross": exit_long,exit_short=d<=e,d>=e
    elif style=="opposite_stack": exit_long,exit_short=bear,bull
    elif style=="confirmation_reverse": exit_long,exit_short=short_confirm&~long_confirm,long_confirm&~short_confirm
    else: raise ValueError("unknown confluence exit")
    position=0;path=[]
    for ok,el,es,xl,xs in zip(valid,enter_long,enter_short,exit_long,exit_short,strict=True):
        if not ok: position=0
        elif position>0:
            if xl: position=0
        elif position<0:
            if xs: position=0
        elif el and spec["direction"]!="short": position=1
        elif es and spec["direction"]!="long": position=-1
        path.append(position*spec["size"])
    return current,pd.Series(path,index=current.index,dtype=float),valid


def _execute(current,target,start,stop,spec,cost):
    metrics,path=foundry.execute(current,target,start,stop,spec["risk"],cost,return_full_path=True)
    metrics.update(recovery_risk.measure(path,current.index[start:start+len(path)],current.index[start]))
    weeks=current.index[start:start+len(path)].to_period("W-SUN")
    compressed=pd.Series(path,index=weeks).groupby(level=0).apply(lambda x:float(np.prod(1+x)-1)).tolist()
    return metrics,compressed


def evaluate(db,asset,market,daily,spec,lane):
    ident=research.digest([VERSION,spec])
    if db.execute("SELECT 1 FROM attempts WHERE version=? AND asset=? AND id=?",(VERSION,asset,ident)).fetchone():
        return "covered_existing",ident
    current=daily if spec["frame"]=="1d" else coverage.weekly(daily)
    warm=warmup(spec)
    if len(current)<warm+MIN_BARS: return "blocked_history",ident
    current,target,valid=targets(daily,spec)
    boundary=warm+(len(current)-warm)*3//4
    if any(valid.iloc[a:b].mean()<.8 for a,b in ((warm,boundary),(boundary,len(current)))):
        return "blocked_undefined_indicator",ident
    train,train_path=_execute(current,target,warm,boundary,spec,market.cost_bps)
    test,test_path=_execute(current,target,boundary,len(current),spec,market.cost_bps)
    evidence={"discovery":train_path,"validation":test_path}
    evidence["sha256"]=research.digest(evidence)
    d={"pass":False,"metrics":train,"return_evidence":evidence,"paper_eligible":False,
       "valid_signal_fraction":float(valid.iloc[warm:boundary].mean())}
    v={"metrics":test,"retrospective_only":True,"paper_eligible":False,
       "valid_signal_fraction":float(valid.iloc[boundary:].mean())}
    db.execute("INSERT INTO attempts VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
               (VERSION,asset,ident,"confluence:"+spec["frame"]+":"+lane,research.canonical(spec),market.source,
                data.fingerprint(current),str(current.index[-1].date()),os.getenv("GITHUB_SHA","local"),
                research.canonical(POLICY),research.canonical(d),research.canonical(v)))
    return "evaluated",ident


def run_asset(db,asset,market,bars,deadline=None):
    """Each visited asset advances every lane; old outcomes are not retested."""
    # A durable cursor tracks every finite rank, with separate retry debt for
    # missing evidence. No outcome-based pruning or artificial pending cap.
    counts={}
    for frame in FRAMES:
        current=bars if frame=="1d" else coverage.weekly(bars)
        snapshot=data.fingerprint(current) if len(current) else "empty"
        for lane in LANES:
            key=(asset,frame,lane,VERSION)
            if deadline is not None and time.monotonic()>=deadline: return counts
            row=db.execute("SELECT next_rank FROM role_confluence_cursor WHERE asset=? AND frame=? AND lane=? AND version=?",key).fetchone()
            pos=int(row[0]) if row else 0
            pending=db.execute("""SELECT rank FROM role_confluence_pending WHERE asset=? AND frame=? AND lane=? AND version=?
                    AND required<=? AND snapshot<>? ORDER BY length(rank),rank LIMIT 1""",(*key,len(current),snapshot)).fetchone()
            # First visit gives the requested seven families and priority
            # syntheses a broad initial sweep, rather than waiting for random draws.
            if lane=="foundation": budget=12 if frame=="1d" and pos==0 else 6 if frame=="1d" else 3
            elif lane=="curated": budget=len(CURATED) if frame=="1d" and pos==0 else 2
            elif lane=="indicator_roles": budget=len(ROLE_PRIORITY) if frame=="1d" and pos==0 else 2
            elif lane=="protective": budget=8 if frame=="1d" else 2
            elif lane=="multi_frame": budget=3 if frame=="1d" else 2
            elif lane=="single": budget=len(bank.REQUESTED) if frame=="1d" and pos==0 else 2
            elif lane=="pair": budget=4 if frame=="1d" and pos==0 else 2
            else: budget=1
            jobs=([(int(pending[0]),False)] if pending else [])+[(pos+i,True) for i in range(budget) if total(lane) is None or pos+i<total(lane)]
            for rank,fresh in jobs:
                if deadline is not None and time.monotonic()>=deadline: return counts
                spec=plan(asset,frame,lane,rank)
                status,_=evaluate(db,asset,market,bars,spec,lane)
                counts[status]=counts.get(status,0)+1
                if status.startswith("blocked_"):
                    db.execute("INSERT OR REPLACE INTO role_confluence_pending VALUES (?,?,?,?,?,?,?,?)",(*key,str(rank),status,warmup(spec)+MIN_BARS,snapshot))
                else:
                    db.execute("DELETE FROM role_confluence_pending WHERE asset=? AND frame=? AND lane=? AND version=? AND rank=?",(*key,str(rank)))
                if fresh:
                    db.execute("INSERT OR REPLACE INTO role_confluence_cursor VALUES (?,?,?,?,?)",(*key,str(rank+1)))
    return counts


def summary(db):
    exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='role_confluence_cursor'").fetchone()
    rows=[{"market":r[0],"frame":r[1],"assets":r[2],"trials":r[3]} for r in db.execute("""SELECT substr(asset,1,instr(asset,':')-1),
          substr(family,12,2),count(DISTINCT asset),count(*) FROM attempts WHERE version=? GROUP BY 1,2 ORDER BY 1,2""",(VERSION,))]
    lanes=[{"frame":r[0],"lane":r[1],"tests":r[2],"assets":r[3]} for r in db.execute(
        """SELECT substr(family,12,2),substr(family,15),count(*),count(DISTINCT asset)
        FROM attempts WHERE version=? GROUP BY 1,2 ORDER BY 1,2""",(VERSION,))]
    return {"version":VERSION,"trials":sum(r["trials"] for r in rows),"by_lane":lanes,
            "assets":db.execute("SELECT count(DISTINCT asset) FROM attempts WHERE version=?",(VERSION,)).fetchone()[0],
            "by_market_frame":rows,"pending":db.execute("SELECT count(*) FROM role_confluence_pending").fetchone()[0] if exists else 0,
            "catalog_per_frame":{lane:str(total(lane)) if total(lane) is not None else None for lane in LANES},
            "families":len(FAMILIES),"frames":list(FRAMES)}
