"""Finite, lazy rank catalog. Frozen v1 axes, no materialized Cartesian grid.

Single and two-rule settings cover exact registered parameter/operator choices.
The previous random lanes and their identities are not changed. Continuous
parameters and higher-order parameter Cartesian products are not claimed.
"""
from functools import lru_cache
from itertools import combinations
from math import comb, prod
from random import Random
from . import indicator_bank as bank, foundry, coverage

VERSION="parameter-grid-v1"
OPS=tuple(bank.OPS)
DIRECTIONS=coverage.DIRECTIONS
LOGIC=("all","any")
BASE_RISK={"atr_window":14,"stop":None,"tp":None,"trail":None,
           "partial":False,"staged":False,"max_hold":None}
TECH=("parameter_neighbor","parameter_exact","parameter_pair_same","parameter_pair_cross","risk_exact")
# These constants are frozen with the lane names. Extend in a new lane/version.
WINDOWS=tuple(bank.WINDOWS)
SMOOTH=tuple(bank.SMOOTH)
SOURCES=tuple(bank.SOURCES)
AVERAGES=tuple(bank.AVERAGES)
FAMILIES=tuple("bank:"+n for n in bank.FAMILIES)+tuple("legacy:"+n for n in foundry.FAMILIES)


def uniq(values):
    return tuple(dict.fromkeys(values))


def at(axes,rank):
    if not 0<=rank<prod(len(a) for a in axes):
        raise IndexError("parameter rank")
    out=[]
    for axis in reversed(axes):
        rank,i=divmod(rank,len(axis));out.append(axis[i])
    return tuple(reversed(out))


def interleave(counts,rank):
    if not 0<=rank<sum(counts):raise IndexError("catalog rank")
    lo,hi=0,max(counts)
    while lo+1<hi:
        mid=(lo+hi)//2
        if sum(min(mid,n) for n in counts)<=rank:lo=mid
        else:hi=mid
    i=rank-sum(min(lo,n) for n in counts)
    return tuple(j for j,n in enumerate(counts) if n>lo)[i],lo


def pair_at(n,rank):
    if not 0<=rank<comb(n,2):raise IndexError("pair rank")
    lo,hi=0,n-1
    while lo+1<hi:
        mid=(lo+hi)//2
        if mid*(2*n-mid-1)//2<=rank:lo=mid
        else:hi=mid
    return lo,lo+1+rank-lo*(2*n-lo-1)//2


@lru_cache(maxsize=None)
def bank_blocks(name,frame):
    w=WINDOWS if frame=="1d" else tuple(n for n in WINDOWS if n<=60)
    rng=tuple(range(10,91,5));osc=tuple(range(5,96,5));diff=(-20,-10,-5,0,5,10,20)
    generic=(-2,-1,0,1,2);p=(("n",w),);src=(("source",SOURCES),);avg=(("average",AVERAGES),)
    def ordered(n,default):
        return uniq(tuple(combinations(w,n))+(default,))
    def block(metric,axes,levels=generic):
        choices=tuple((op,lev) for op in OPS for lev in ((None,) if op in ("rising","falling") else levels))
        return metric,tuple(axes),choices
    if name=="ichimoku":
        disp=(("displacement",(5,9,13,20,26,30,52)),)
        return (block("cloud",(("windows",ordered(3,(9,26,52))),)+disp),
                block("span_cross",(("windows",ordered(3,(9,26,52))),)+disp),
                block("tenkan_kijun",(("windows",ordered(2,(9,26))),)),block("chikou",disp))
    if name=="supertrend":return (block("value",p+(("multiplier",(.5,1,1.5,2,2.5,3,3.5,4,5,6)),)+avg),)
    if name in ("wavetrend","tsi","ppo","macd","trix","chaikin_oscillator"):
        if name=="wavetrend":
            axes=(("channel",w),("average",w))+src
            levels=(-80,-60,-53,-30,-10,0,10,30,53,60,80);hist=diff
        elif name=="trix":
            axes=(("n",uniq(w+(15,))),)+src;levels=(-1,-.5,-.2,0,.2,.5,1);hist=levels
        else:
            default=(13,25) if name=="tsi" else (3,10) if name=="chaikin_oscillator" else (12,26)
            axes=(("windows",ordered(2,default)),)+(() if name=="chaikin_oscillator" else src)
            levels=(-50,-30,-15,0,15,30,50) if name=="tsi" else (-5,-2,-1,-.5,0,.5,1,2,5)
            hist=levels
        return (block("line",axes,levels),block("histogram",axes+(("signal",SMOOTH),),hist))
    if name=="bollinger":
        axes=p+(("multiplier",(.5,.75,1,1.25,1.5,1.75,2,2.25,2.5,3,3.5,4)),)+avg+src
        return (block("percent_b",axes,(-.5,-.25,0,.1,.25,.5,.75,.9,1,1.25,1.5)),
                block("bandwidth",axes,(.5,1,2,3,5,8,10,15,20,30)))
    if name=="cci":return (block("value",p+src+(("constant",(.01,.015,.02,.025)),),(-250,-200,-150,-100,-75,-50,0,50,75,100,150,200,250)),)
    if name=="rsi":return (block("line",p+src+avg,rng),block("signal_spread",p+src+avg+(("signal",SMOOTH),),diff))
    if name in ("stochastic","stochastic_rsi"):
        axes=p+src+(avg+(("stoch_window",w),) if name=="stochastic_rsi" else ())+(("k",SMOOTH),)
        return (block("k",axes,osc),block("d",axes+(("d",SMOOTH),),osc),
                block("cross",axes+(("d",SMOOTH),),diff))
    levels={"williams_r":(-95,-90,-85,-80,-70,-60,-50,-40,-30,-20,-10,-5),
            "mfi":rng,"aroon":(-80,-60,-40,-20,0,20,40,60,80),
            "dmi":(-40,-25,-15,-5,0,5,15,25,40),
            "adx":(10,15,18,20,22,25,30,35,40,50),
            "cmf":(-.5,-.3,-.2,-.1,-.05,0,.05,.1,.2,.3,.5),
            "vortex":(-.5,-.3,-.2,-.1,0,.1,.2,.3,.5),
            "donchian":(-25,0,10,20,40,50,60,80,90,100,125),
            "keltner":(-2,-1.5,-1,-.5,0,.5,1,1.5,2)}
    if name=="keltner":axes=p+(("atr",w),("multiplier",(.5,1,1.5,2,2.5,3,4)))+avg+src
    elif name=="adx":axes=p+avg+(("smooth",w),)
    elif name=="dmi":axes=p+avg
    elif name=="kama":axes=p+(("fast",(2,3,4,5,6)),("slow",(15,20,25,30,40,60,90)))+src
    elif name=="ultimate_oscillator":axes=(("windows",ordered(3,(7,14,28))),)
    else:axes=p
    return (block("value",axes,rng if name=="ultimate_oscillator" else levels.get(name,generic)),)


class RecordChoices:
    def __init__(self):self.axes=[]
    def choice(self,seq):
        self.axes.append(tuple(seq));return seq[0]


class SelectChoices:
    def __init__(self,values):self.values=iter(values)
    def choice(self,seq):return next(self.values)


@lru_cache(maxsize=None)
def legacy_axes(name,frame):
    recorder=RecordChoices()
    foundry.choose_rule(frame,name,recorder)
    axes=recorder.axes
    # surface chooses aux/smoother/source even for formulas not using them.
    if name not in foundry.SPECIAL:
        if name not in ("macd","adx","cost_z","low_vol","stoch_recovery"):axes[1]=(axes[1][0],)
        if name=="stoch_recovery":axes[1]=uniq(min(x,10) for x in axes[1])
        if name in ("momentum","return_pct","breakout","realized_vol_pct"):axes[2]=(axes[2][0],)
        if name in ("volume","volume_pct","volume_z","adx"):axes[3]=(axes[3][0],)
    return tuple(axes)


def bank_count(block):return prod(len(v) for _,v in block[1])*len(block[2])


@lru_cache(maxsize=None)
def rule_count(family,frame):
    engine,name=family.split(":")
    return sum(bank_count(b) for b in bank_blocks(name,frame)) if engine=="bank" else prod(len(a) for a in legacy_axes(name,frame))


def rule_at(family,frame,rank):
    engine,name=family.split(":")
    if engine=="legacy":
        value=foundry.choose_rule(frame,name,SelectChoices(at(legacy_axes(name,frame),rank)))
    else:
        blocks=bank_blocks(name,frame)
        block_i,idx=interleave(tuple(bank_count(b) for b in blocks),rank)
        metric,axes,comparators=blocks[block_i]
        p=dict(zip((k for k,_ in axes),at(tuple(v for _,v in axes),idx//len(comparators))))
        op,level=comparators[idx%len(comparators)]
        if "windows" in p:
            values=p.pop("windows")
            keys=("tenkan","kijun","span_b") if name=="ichimoku" else ("fast","middle","slow") if name=="ultimate_oscillator" else ("fast","slow")
            p.update(zip(keys,values))
        value={"name":name,"metric":metric,"params":p,"op":op,"level":level}
    return {"family":family,"rule":value}


@lru_cache(maxsize=None)
def neighbors(family,frame):
    """Bounded first pass: one effective choice changed with all others fixed.

    Includes each metric separately. The full grid is a separate lane.
    """
    engine,name=family.split(":")
    rules=[]
    if engine=="legacy":
        axes=legacy_axes(name,frame)
        baseline=[a[len(a)//2] for a in axes]
        for i,axis in enumerate(axes):
            for value in axis:
                opts=list(baseline);opts[i]=value
                rules.append({"family":family,"rule":foundry.choose_rule(frame,name,SelectChoices(opts))})
    else:
        for metric,axes,comparators in bank_blocks(name,frame):
            axes=tuple(v for _,v in axes)+(comparators,)
            base=[len(a)//2 for a in axes]
            for i,axis in enumerate(axes):
                for j in range(len(axis)):
                    opts=list(base);opts[i]=j
                    values=[a[k] for a,k in zip(axes,opts)]
                    names=next(b[1] for b in bank_blocks(name,frame) if b[0]==metric)
                    p=dict(zip((k for k,_ in names),values[:-1]))
                    if "windows" in p:
                        windows=p.pop("windows")
                        keys=("tenkan","kijun","span_b") if name=="ichimoku" else ("fast","middle","slow") if name=="ultimate_oscillator" else ("fast","slow")
                        p.update(zip(keys,windows))
                    op,lev=values[-1]
                    rules.append({"family":family,"rule":{"name":name,"metric":metric,"params":p,"op":op,"level":lev}})
    import json
    return tuple({json.dumps(r,sort_keys=True):r for r in rules}.values())


@lru_cache(maxsize=None)
def groups(frame,lane):
    if lane=="parameter_neighbor":
        return tuple(((f,),len(neighbors(f,frame))*len(DIRECTIONS)) for f in FAMILIES)
    counts={f:rule_count(f,frame) for f in FAMILIES}
    if lane=="parameter_exact":return tuple(((f,),n*len(DIRECTIONS)) for f,n in counts.items())
    if lane=="parameter_pair_same":return tuple(((f,f),comb(n,2)*len(LOGIC)*len(DIRECTIONS)) for f,n in counts.items())
    if lane=="parameter_pair_cross":return tuple(((f,g),counts[f]*counts[g]*len(LOGIC)*len(DIRECTIONS)) for f,g in combinations(FAMILIES,2))
    if lane=="risk_exact":return tuple(((f,),risk_count()*len(DIRECTIONS)) for f in FAMILIES)
    raise ValueError("unknown exact lane")


RISK_AXES=((7,14,21,28),(None,1.,1.5,2.,3.,4.),((None,False),)+tuple((x,p) for x in (1.,2.,3.,4.,6.) for p in (False,True)),
           (None,1.,1.5,2.,3.),(False,True),(None,3,5,10,20,40),(.25,.5,1.),(1,2,3))


def risk_count():return prod(len(a) for a in RISK_AXES)


def total(frame,lane):return sum(n for _,n in groups(frame,lane))


def plan(asset,frame,lane,rank,permute,legacy_default):
    g=groups(frame,lane)
    i,local=interleave(tuple(n for _,n in g),rank)
    names,count=g[i]
    # Outcome-independent bijection. Neighboring runs see distinct settings.
    local=permute(local,count,[VERSION,asset,frame,lane,names])
    index,di=divmod(local,len(DIRECTIONS));direction=DIRECTIONS[di]
    risk=BASE_RISK.copy();size=1.;confirm=1;logic="all"
    if lane=="risk_exact":
        atr,stop,(tp,partial),trail,staged,hold,size,confirm=at(RISK_AXES,index)
        risk.update(atr_window=atr,stop=stop,tp=tp,trail=trail,partial=partial,staged=staged,max_hold=hold)
        family=names[0];engine,name=family.split(":")
        rules=[{"family":family,"rule":bank.choose(name,Random(0),default=True,frame=frame) if engine=="bank" else legacy_default(name)}]
    elif lane=="parameter_exact":rules=[rule_at(names[0],frame,index)]
    elif lane=="parameter_neighbor":rules=[neighbors(names[0],frame)[index]]
    else:
        pair,li=divmod(index,len(LOGIC));logic=LOGIC[li]
        if lane=="parameter_pair_same":a,b=pair_at(rule_count(names[0],frame),pair)
        else:a,b=divmod(pair,rule_count(names[1],frame))
        rules=[rule_at(names[0],frame,a),rule_at(names[1],frame,b)]
    return {"frame":frame,"rules":rules,"logic":logic,"events":[],"event_logic":"all","event_mode":None,
            "direction":direction,"confirmation":confirm,"size":size,"risk":risk}
