"""Bounded matched-exit replay of native mechanism entries.
No changes to the execution adapter, original attempts, or PAPER.
"""
import json
import time
import numpy as np
from . import mechanism_research as mech, data, storage_codec
from .exit_policy_research import compare_peer,add,report

VERSION="matched-mechanism-exit-v1"

def evaluate(bars,spec,cost_bps):
    b,target,valid=mech.targets(bars,spec)
    t=np.sign(target.to_numpy(dtype=float))
    o=b.open.to_numpy(dtype=float);c=b.close.to_numpy(dtype=float)
    ok=valid.to_numpy(dtype=bool)
    book={};missing=0
    warm=mech.warmup(spec)
    split=warm+(len(b)-warm)*3//4
    for h in (5,10,20):
        last=-1
        for i in range(max(1,warm),len(b)-h-1):
            if i<=last or not ok[i] or t[i] not in (-1,1) or t[i]==t[i-1]:continue
            e=i+1;end=e+h
            if e<split<=end:continue
            op=o[e:end+1];cl=c[e:end]
            if not (np.isfinite(op).all() and np.isfinite(cl).all() and (op>0).all() and (cl>0).all()):
                missing+=1;continue
            side=t[i]
            last=end
            key=f"{h}/"+("LONG" if side==1 else "SHORT")+"/"+("early" if end<split else "late_seen")
            add(book,key,compare_peer(side*(cl/op[0]-1),side*(op/op[0]-1),2*cost_bps/10000))
    return {"groups":report(book),"missing":missing,"reference_only":True,"untouched_oos":False}

def run(db,panel,markets,now,seconds=12,max_assets=12):
    db.execute("""CREATE TABLE IF NOT EXISTS exit_discovery_cursor(asset TEXT PRIMARY KEY, last_rank INTEGER NOT NULL, checked TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS exit_discovery_results(asset TEXT NOT NULL, rank INTEGER NOT NULL, frame TEXT NOT NULL, spec TEXT NOT NULL, snapshot TEXT NOT NULL, result TEXT NOT NULL, PRIMARY KEY(asset,rank,frame))""")
    last=dict(db.execute("SELECT asset,checked FROM exit_discovery_cursor").fetchall())
    deadline=time.monotonic()+seconds
    done=0;blocked=0
    for asset in sorted(panel,key=lambda a:(last.get(a,""),a))[:max_assets]:
        if time.monotonic()>=deadline:break
        row=db.execute("SELECT last_rank FROM exit_discovery_cursor WHERE asset=?",(asset,)).fetchone()
        rank=row[0] if row else 0
        bars=panel[asset]
        if len(bars)<600:
            blocked+=1;continue
        for frame in ("1d","1w"):
            spec=mech.base_spec(frame,rank)
            result=evaluate(bars,spec,markets[asset].cost_bps)
            db.execute("INSERT OR IGNORE INTO exit_discovery_results VALUES(?,?,?,?,?,?)",(asset,rank,frame,json.dumps(spec,sort_keys=True),data.fingerprint(bars),storage_codec.pack(json.dumps(result,sort_keys=True,allow_nan=False))))
        db.execute("INSERT OR REPLACE INTO exit_discovery_cursor VALUES(?,?,?)",(asset,rank+1,now.isoformat()))
        done+=1
    # Separate savepoint, cursor and receipts. The legacy executor is untouched.
    from . import strategy_recovery
    db.execute("SAVEPOINT historical_exit_recovery")
    try:
        recovery=strategy_recovery.run(db,panel,markets,now,evaluate)
    except Exception as exc:
        db.execute("ROLLBACK TO historical_exit_recovery")
        recovery={"status":"ERROR","reason":f"{type(exc).__name__}: {exc}"[:250]}
    finally:
        db.execute("RELEASE historical_exit_recovery")
    return {"version":VERSION,"historical_recovery":recovery,"research_only":True,"tested_assets_this_run":done,"blocked_short_history":blocked,
            "total_cells":db.execute("SELECT count(*) FROM exit_discovery_results").fetchone()[0],
            "scope":"daily/weekly base mechanism entry rotation; fixed matched exits; no automatic PAPER"}
