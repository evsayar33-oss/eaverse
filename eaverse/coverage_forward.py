"""Independent, research-only forward coverage of the native indicator/combo catalog.

Registration never depends on historical profit, trade count, or qualification.
The rank cursor is durable; finite lanes are exhausted without sampling. Open
settings lanes intentionally have no finite denominator. Missing evidence is a
waiting state, not a result or an admission to PAPER.
"""
from datetime import UTC, datetime
import hashlib
import json
import os
import time
from collections import Counter
from functools import lru_cache

from . import combination_research as combo, conditional_paper as native
from . import data, evidence_policy, indicator_research as indicator, recovery_risk, research

VERSION = "independent-catalog-forward-v1"
WINDOW = 90
MAX_WINDOW = 270
SCHEMA = """
CREATE TABLE IF NOT EXISTS independent_forward_cursor (
 asset TEXT, frame TEXT, lane TEXT, next_rank TEXT NOT NULL,
 PRIMARY KEY(asset,frame,lane));
CREATE TABLE IF NOT EXISTS independent_forward_assets (
 asset TEXT PRIMARY KEY, checked TEXT, visit INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS independent_forward_trials (
 asset TEXT NOT NULL, version TEXT NOT NULL, id TEXT NOT NULL,
 frame TEXT NOT NULL, lane TEXT NOT NULL, rank TEXT NOT NULL, spec TEXT NOT NULL,
 status TEXT NOT NULL, reason TEXT, checked TEXT, epoch INTEGER NOT NULL DEFAULT 0,
 state TEXT, PRIMARY KEY(asset,version,id));
CREATE INDEX IF NOT EXISTS independent_forward_due
 ON independent_forward_trials(asset,status,checked);
CREATE TABLE IF NOT EXISTS independent_forward_epochs (
 asset TEXT, version TEXT, id TEXT, epoch INTEGER, sealed TEXT, result TEXT,
 PRIMARY KEY(asset,version,id,epoch));
"""
WAITING = ("queued", "waiting_history", "waiting_calendar", "waiting_source", "retry_error")
ACTIVE = ("active", "integrity_hold")
LANES = ("indicator", *combo.LANES)


def initialize(db):
    # Do not use executescript here: callers own the checkpoint transaction.
    for statement in SCHEMA.split(';'):
        if statement.strip():
            db.execute(statement)


def cursor(db, asset, frame, lane):
    row = db.execute("SELECT next_rank FROM independent_forward_cursor WHERE asset=? AND frame=? AND lane=?", (asset,frame,lane)).fetchone()
    return int(row[0]) if row else 0


def enqueue(db, asset, frame, visit):
    """Admit one next rank without requiring even one historical price bar."""
    for offset in range(len(LANES)):
        lane = LANES[(visit+offset)%len(LANES)]
        rank = cursor(db, asset, frame, lane)
        limit = None if lane == "indicator" else combo.total(frame,lane)
        if limit is not None and rank >= limit:
            continue
        version = indicator.VERSION if lane == "indicator" else combo.VERSION
        spec = indicator.plan(asset,frame,rank) if lane == "indicator" else combo.plan(asset,frame,lane,rank)
        identity = research.digest([version,spec])
        db.execute("""INSERT OR IGNORE INTO independent_forward_trials
            (asset,version,id,frame,lane,rank,spec,status) VALUES (?,?,?,?,?,?,?, 'queued')""",
            (asset,version,identity,frame,lane,str(rank),research.canonical(spec)))
        db.execute("INSERT OR REPLACE INTO independent_forward_cursor VALUES (?,?,?,?)", (asset,frame,lane,str(rank+1)))
        return True
    return False


def key(row):
    return row['asset'],row['version'],row['id']


def update(db,row,status,now,reason=None,state=None):
    db.execute("UPDATE independent_forward_trials SET status=?,reason=?,checked=?,state=? WHERE asset=? AND version=? AND id=?",
        (status,reason,now.isoformat(),research.canonical(state) if state is not None else row['state'],*key(row)))
    return status


@lru_cache(maxsize=1)
def executor_hash():
    # Native signal and execution contract plus this independent protocol.
    with open(__file__, 'rb') as f:
        return hashlib.sha256(native.adapter_hash().encode()+f.read()).hexdigest()


def prepared(row,bars,market,dates,cutoffs):
    spec=json.loads(row['spec'])
    if research.digest([row['version'],spec]) != row['id']:
        raise ValueError('frozen strategy identity mismatch')
    current,target,valid,warm,names=native.prepare(row['version'],spec,bars,market,dates,cutoffs,minimum_post_warm=2)
    if not valid.iloc[-1]:
        raise native.Waiting('waiting_history','latest signal undefined')
    return spec,current,target,valid,names


def register(db,row,bars,market,dates,cutoffs,now):
    spec,current,_,_,names=prepared(row,bars,market,dates,cutoffs)
    stamp=max(now,datetime.now(UTC)) if os.getenv('GITHUB_ACTIONS')=='true' else now
    through=str(current.index[-1].date())
    state={'registered_utc':stamp.isoformat(),'registered_date':stamp.date().isoformat(),
        'source':market.source,'cost_bps':market.cost_bps,'executor':executor_hash(),
        'data_start':str(bars.index[0].date()),'data_through':str(bars.index[-1].date()),
        'data_sha256':data.fingerprint(bars),'event_through':through,
        'event_sha256':native.complete_event_hash(names,dates,through),'observed_bars':0,
        'target_bars':WINDOW,'required_entries':evidence_policy.minimum_forward_entries(spec['frame']),
        'research_only':True,'paper_approved':False,'live_allowed':False}
    return update(db,row,'active',stamp,state=state)


def seal(db,row,state,status,reason,now):
    db.execute("INSERT INTO independent_forward_epochs VALUES (?,?,?,?,?,?)",
        (*key(row),row['epoch'],now.isoformat(),research.canonical({'status':status,'reason':reason,'state':state})))
    if status=='insufficient':
        # Never stretch a sealed result or backfill new registration. Keep the
        # old epoch and enqueue a new future-only period on a later visit.
        db.execute("UPDATE independent_forward_trials SET epoch=epoch+1,status='queued',reason=?,checked=?,state=NULL WHERE asset=? AND version=? AND id=?",
            (reason,now.isoformat(),*key(row)))
        return 'insufficient_requeued'
    return update(db,row,status,now,reason,state)


def advance(db,row,bars,market,dates,cutoffs,now):
    state=json.loads(row['state'])
    if state['executor']!=executor_hash() or state['source']!=market.source or state['cost_bps']!=market.cost_bps:
        raise ValueError('frozen executor, source or cost changed')
    base=bars.loc[state['data_start']:]
    prior=base.loc[:state['data_through']]
    if prior.empty or data.fingerprint(prior)!=state['data_sha256']:
        raise ValueError('frozen price prefix revised or unavailable')
    spec,current,target,valid,names=prepared(row,base,market,dates,cutoffs)
    if native.complete_event_hash(names,dates,state['event_through'])!=state['event_sha256']:
        raise ValueError('frozen publication history revised')
    if str(current.index[-1].date())<state['event_through']:
        raise native.Waiting('waiting_calendar','publication cutoff moved backward')
    window=native.forward_window(current,row['frame'],state['registered_date'])
    observed=min(len(window),state['target_bars'])
    if observed<state['observed_bars']:
        raise ValueError('forward window moved backward')
    # Undefined observations are not silently converted to flat returns.
    if observed and not valid.iloc[window[:observed]].all():
        if len(window)>=MAX_WINDOW:
            state.update(unusable_window_bars=min(len(window),MAX_WINDOW))
            return seal(db,row,state,'insufficient','undefined forward signal; no fabricated returns',now)
        raise native.Waiting('waiting_history','undefined signal in forward window')
    through=str(current.index[-1].date())
    state.update(observed_bars=observed,data_through=str(base.index[-1].date()),data_sha256=data.fingerprint(base),
        event_through=through,event_sha256=native.complete_event_hash(names,dates,through))
    if observed<2:
        return update(db,row,'active',now,state=state)
    start=int(window[0]);stop=start+observed
    metrics=native.fold(row['version'],current,target,start,stop,spec,market.cost_bps)
    count=native.entries(metrics) or 0
    risk=recovery_risk.reason(metrics,evidence_policy.recovery_limit_days(row['asset'],row['frame']))
    state.update(metrics=metrics,first_observed=str(current.index[start].date()),observed_through=str(current.index[stop-1].date()),
                 evidence_grade=evidence_policy.grade(count,state['required_entries']))
    if risk in ('capital_ruin','recovery_time_exceeded'):
        return seal(db,row,state,'failed',risk,now)
    if observed==state['target_bars']:
        if count<state['required_entries']:
            if state['target_bars']<MAX_WINDOW:
                state['target_bars']=min(MAX_WINDOW,state['target_bars']+WINDOW)
                return update(db,row,'active',now,'preregistered extension for insufficient entries',state)
            return seal(db,row,state,'insufficient','insufficient forward entries',now)
        positive=metrics.get('status')=='evaluated' and metrics.get('net',0)>0 and risk is None
        return seal(db,row,state,'positive' if positive else 'failed',None if positive else risk or 'nonpositive forward evidence',now)
    return update(db,row,'active',now,state=state)


def priority_assets(db,market,today):
    initialize(db)
    return [r[0].split(':',1)[1] for r in db.execute("""SELECT asset FROM independent_forward_trials
        WHERE asset LIKE ? AND status IN ('active','integrity_hold','queued','waiting_history','waiting_calendar','waiting_source','retry_error')
        AND (checked IS NULL OR substr(checked,1,10)<?) GROUP BY asset ORDER BY coalesce(min(checked),''),asset""",(market+':%',today.isoformat()))]


def run(db,panel,markets,dates,cutoffs,now,seconds=25):
    initialize(db); deadline=time.monotonic()+seconds; counts=Counter()
    existing=dict((r[0],(r[1],r[2])) for r in db.execute('SELECT asset,checked,visit FROM independent_forward_assets'))
    assets=sorted(panel,key=lambda a:((existing.get(a) or ('',0))[0] or '',a))
    for asset in assets:
        if time.monotonic()>=deadline:
            break
        last,visit=existing.get(asset,('',0));today=now.date().isoformat()
        # New ranks may advance on every scheduled cycle; an unchanged daily
        # observation itself is still checked at most once per day.
        for frame in ('1d','1w'):
            counts['ranks_visited']+=int(enqueue(db,asset,frame,visit))
        # Both new and existing trials have a reserved turn. Oldest checked
        # first ensures a missing provider or never-defined signal cannot starve others.
        for group in (WAITING,ACTIVE):
            if time.monotonic()>=deadline:break
            rows=[]
            for fresh in (False,True):
                rows.extend(db.execute(f"""SELECT * FROM independent_forward_trials WHERE asset=? AND status IN ({','.join('?'*len(group))})
                    AND ((checked IS NULL)=?) AND (checked IS NULL OR substr(checked,1,10)<?)
                    ORDER BY coalesce(checked,''),id LIMIT 1""",(asset,*group,int(fresh),today)).fetchall())
            for row in rows:
                if time.monotonic()>=deadline:break
                db.execute('SAVEPOINT independent_forward_trial')
                try:
                    status=advance(db,row,panel[asset],markets[asset],dates,cutoffs,now) if row['status'] in ACTIVE else register(db,row,panel[asset],markets[asset],dates,cutoffs,now)
                except native.Waiting as exc:
                    db.execute('ROLLBACK TO independent_forward_trial')
                    status=update(db,row,row['status'] if row['status'] in ACTIVE else exc.status,now,str(exc)[:220])
                except (ValueError,TypeError,KeyError,IndexError,ArithmeticError) as exc:
                    db.execute('ROLLBACK TO independent_forward_trial')
                    status=update(db,row,'integrity_hold' if row['state'] else 'retry_error',now,str(exc)[:220])
                finally:
                    db.execute('RELEASE independent_forward_trial')
                counts[status]+=1
        db.execute('INSERT OR REPLACE INTO independent_forward_assets VALUES (?,?,?)',(asset,now.isoformat(),visit+1))
    return dict(counts)


def summary(db):
    initialize(db)
    result={'version':VERSION,'research_only':True,'paper_approved':False,'live_allowed':False,
        'counts':dict(db.execute('SELECT status,count(*) FROM independent_forward_trials GROUP BY status')),
        'sealed_epochs':db.execute('SELECT count(*) FROM independent_forward_epochs').fetchone()[0]}
    result['catalog_slots_visited']=str(sum(int(r[0]) for r in db.execute('SELECT next_rank FROM independent_forward_cursor')))
    result['finite_catalog_per_asset']= {frame:str(sum(combo.total(frame,l) for l in combo.LANES if combo.total(frame,l) is not None)) for frame in ('1d','1w')}
    result['open_ended_lanes']=['indicator',*combo.SETTINGS]
    return result
