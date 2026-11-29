"""Lazy, finite joint catalogue: discrete rules, event settings, logic, execution.

Counts and ranks are arbitrary-precision integers. No materialized Cartesian
product. New lanes do not alter any legacy rank or execution specification.
The registered maxima are the number of indicator and event families; a
combination may contain distinct settings from the same family up to that
maximum. Continuous axes and unregistered inputs are not represented.
"""
from bisect import bisect_right
from functools import lru_cache
from hashlib import shake_256
from math import comb, factorial, gcd
from . import parameter_grid as pg, research

VERSION="joint-parameter-grid-v1"
TECH=("joint_neighbor_technical","joint_exact_technical_small","joint_exact_technical_deep")
EVENT=("joint_neighbor_event","joint_exact_event_small","joint_exact_event_deep")

def subset(n,k,rank):
    if not 0<=rank<comb(n,k):
        raise ValueError("joint subset rank")
    result=[]
    for size in range(k,0,-1):
        lo,hi=size-1,n
        while lo+1<hi:
            mid=(lo+hi)//2
            if comb(mid,size)<=rank:lo=mid
            else:hi=mid
        result.append(lo);rank-=comb(lo,size);n=lo
    return tuple(reversed(result))

def ordered(items,rank):
    """Factoradic unranking (no permutation materialization)."""
    items=list(items);result=[]
    if not 0<=rank<factorial(len(items)):raise ValueError("joint order rank")
    while items:
        i,rank=divmod(rank,factorial(len(items)-1));result.append(items.pop(i))
    return result

def modes(i):
    if i<=1:return (("all",1),)
    baseline=(("all",1),("any",1))+(("majority",1),) if i>=3 else (("all",1),("any",1))
    # Filter only depends on which rule is first. Weighted/sequence depend
    # on the entire order, so retain every distinct permutation.
    return baseline+(("filter",i),("weighted",factorial(i)),("sequence",factorial(i)))

def event_modes(j):
    return ("all",) if j<=1 else ("any","all") if j==2 else ("any","all","majority")

def layers(lane,max_event):
    neighbor=lane.startswith("joint_neighbor_")
    technical=lane.endswith("technical") or "_technical_" in lane
    small=neighbor or lane.endswith("_small")
    pairs=((i,0) for i in range(1,len(pg.FAMILIES)+1)) if technical else (
        (i,j) for i in range(len(pg.FAMILIES)+1) for j in range(1,max_event+1))
    return tuple(sorted(((i,j) for i,j in pairs if (i+j<=4)==small),key=lambda x:(sum(x),x[1],x[0])))

@lru_cache(maxsize=None)
def family_counts(frame,neighbor):
    return tuple(len(pg.neighbors(f,frame)) if neighbor else pg.rule_count(f,frame) for f in pg.FAMILIES)

@lru_cache(maxsize=None)
def catalog(frame,lane,event_count,max_event,long_only=False):
    neighbor=lane.startswith("joint_neighbor_")
    n=sum(family_counts(frame,neighbor))
    risk=1 if neighbor else pg.risk_count()
    result=[]
    for i,j in layers(lane,max_event):
        directions=1 if long_only else len(pg.DIRECTIONS) if i else 2
        l=sum(k for _,k in modes(i))
        count=comb(n,i)*comb(event_count,j)*l*len(event_modes(j))*(2 if j else 1)*directions*risk
        if count:result.append((i,j,count))
    return tuple(result)

@lru_cache(maxsize=None)
def schedule(frame,lane,event_count,max_event,long_only=False):
    rows=catalog(frame,lane,event_count,max_event,long_only)
    # Round-robin over sizes, including the astronomical tail; stop an
    # exhausted layer without changing any previously allocated rank.
    counts=sorted(x[2] for x in rows)
    ends=[];last=position=0;remaining=len(counts)
    for c in sorted(set(counts)):
        position+=(c-last)*remaining
        ends.append((position,last,remaining))
        remaining-=bisect_right(counts,c)-bisect_right(counts,last)
        last=c
    return rows,tuple(ends),tuple(x[0] for x in ends)

def total(frame,lane,event_count,max_event,long_only=False):
    _,_,ends=schedule(frame,lane,event_count,max_event,long_only)
    return ends[-1] if ends else 0

def layer_at(frame,lane,event_count,max_event,rank,long_only=False):
    rows,segments,ends=schedule(frame,lane,event_count,max_event,long_only)
    if not ends or not 0<=rank<ends[-1]:raise ValueError("joint rank")
    s=bisect_right(ends,rank);_,start,remaining=segments[s]
    depth,offset=divmod(rank-(ends[s-1] if s else 0),remaining)
    depth+=start
    row=tuple(x for x in rows if x[2]>depth)[offset]
    return row,depth

@lru_cache(maxsize=128)
def affine(count,seed):
    if count<=1:return 0,0
    # Enough bits for the entire rank space, not a fixed 256-bit seed that
    # would explore only a narrow low-rank region of very large catalogues.
    width=(count.bit_length()+7)//8+8
    raw=shake_256(seed.encode()).digest(width*2)
    a=1+int.from_bytes(raw[:width],"big")%(count-1)
    while gcd(a,count)!=1:a=1+a%(count-1)
    return a,int.from_bytes(raw[width:],"big")%count

def permute(rank,count,seed):
    a,b=affine(count,research.canonical(seed))
    return (a*rank+b)%count

def plan(asset,frame,lane,rank,event_catalog,max_event,long_only=False):
    (i,j,count),local=layer_at(frame,lane,len(event_catalog),max_event,rank,long_only)
    neighbor=lane.startswith("joint_neighbor_")
    local=permute(local,count,[VERSION,asset,frame,lane,i,j])
    risk=pg.BASE_RISK.copy();size=1.;confirm=1
    if not neighbor:
        local,r=divmod(local,pg.risk_count())
        atr,stop,(tp,partial),trail,staged,hold,size,confirm=pg.at(pg.RISK_AXES,r)
        risk.update(atr_window=atr,stop=stop,tp=tp,trail=trail,partial=partial,staged=staged,max_hold=hold)
    directions=("long",) if long_only else pg.DIRECTIONS if i else ("long","short")
    local,d=divmod(local,len(directions))
    local,gate=divmod(local,2 if j else 1)
    el=event_modes(j);local,e=divmod(local,len(el))
    local,mode=divmod(local,sum(k for _,k in modes(i)))
    for logic,k in modes(i):
        if mode<k:break
        mode-=k
    local,event_rank=divmod(local,comb(len(event_catalog),j))
    counts=family_counts(frame,neighbor);n=sum(counts)
    positions=subset(n,i,local)
    rules=[]
    for position in positions:
        f,r=pg.interleave(counts,position)
        name=pg.FAMILIES[f]
        rules.append(pg.neighbors(name,frame)[r] if neighbor else pg.rule_at(name,frame,r))
    if logic=="filter":
        rules=[rules[mode],*rules[:mode],*rules[mode+1:]]
    elif logic in ("weighted","sequence"):
        rules=ordered(rules,mode)
    conditions=[dict(event_catalog[x]) for x in subset(len(event_catalog),j,event_rank)]
    return {"frame":frame,"rules":rules,"logic":logic,"events":conditions,
            "event_logic":el[e],"event_mode":("only","avoid")[gate] if j else None,
            "direction":directions[d],"confirmation":confirm,"size":size,"risk":risk}
