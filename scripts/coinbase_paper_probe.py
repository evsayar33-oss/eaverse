"""Read-only diagnostic of active Coinbase PAPER frozen candle evidence."""
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
import pandas as pd
from eaverse import data, history_sources, paper_archive

def fetch_exact(symbol,start,end,window):
    output={}
    cursor=start
    while cursor<end:
        stop=min(cursor+timedelta(days=window),end)
        for stamp,lo,hi,opn,close,vol in data.candle_request(symbol,cursor,stop):
            t=datetime.fromtimestamp(stamp,UTC)
            if cursor<=t<stop:
                values=(opn,hi,lo,close,vol)
                if t in output and output[t]!=values: raise ValueError("conflicting duplicate")
                output[t]=values
        cursor=stop
    return pd.DataFrame(list(output.values()), index=pd.DatetimeIndex(output,tz="UTC").tz_localize(None),columns=data.COLUMNS).sort_index().astype(float)

def compare(label, frame, row, archived):
    prefix=frame.loc[row["anchor"]:row["cursor"] or row["cutoff"]]
    missing=archived.index.difference(prefix.index)
    common=archived.index.intersection(prefix.index)
    changes=[]
    for day in common:
        diffs={col:[float(archived.loc[day,col]), float(prefix.loc[day,col])] for col in data.COLUMNS
               if format(archived.loc[day,col],".12g")!=format(prefix.loc[day,col],".12g")}
        if diffs: changes.append([str(day.date()),diffs])
    print("COMPARE",json.dumps({"label":label,"bars":len(frame),"origin_ok":data.fingerprint(prefix.loc[:row["cutoff"]])==row["digest"],
        "history_ok":data.fingerprint(prefix)==(row["history_digest"] or row["digest"]),"missing":len(missing),"missing_days":[str(x.date()) for x in missing[:20]],
        "changed":len(changes),"changes":changes[:20],"status":frame.attrs.get("history_status")}),flush=True)

with sqlite3.connect(Path("runtime/research.sqlite").resolve().as_uri()+"?mode=ro",uri=True) as db:
    db.row_factory=sqlite3.Row
    rows=db.execute("SELECT p.* FROM paper p JOIN paper_data_issues i ON i.asset=p.asset WHERE p.status='active' AND p.asset LIKE 'CRYPTO:%'").fetchall()
    for row in rows:
        origin=json.loads(row["origin"])
        if origin.get("source")!="coinbase":continue
        symbol=row["asset"].split(":",1)[1]
        archived,source=paper_archive.read_prefix(db,row["sequence"])
        print("ORIGIN",json.dumps({k:row[k] for k in ("sequence","asset","anchor","cutoff","cursor","status","digest","history_digest","start")}|{"archive_source":source,"archive_bars":len(archived) if archived is not None else 0,"origin_id":origin.get("id")}),flush=True)
        if archived is None:continue
        now=datetime.now(UTC)
        try:
            frame=history_sources.load(data.MARKETS[0],symbol,now,minimum=1)
            compare("normal",frame,row,archived)
        except Exception as exc:print("NORMAL_ERROR",repr(exc),flush=True)
        start=datetime.fromisoformat(row["anchor"]).replace(tzinfo=UTC)
        end=history_sources.closed_end(now)
        for window in (280,90):
            try:compare(str(window),fetch_exact(symbol,start,end,window),row,archived)
            except Exception as exc:print("EXACT_ERROR",window,repr(exc),flush=True)
