"""Requalify observed Coinbase PAPER epochs after a confirmed provider revision.

A changed provider history cannot be used to extend frozen PAPER evidence.
The old record, cursor, progress and candle archive are retained. A fresh
epoch must pass the normal historical and independent execution checks.
"""
from datetime import UTC, datetime, timedelta
import json
import os
import time

import pandas as pd

from . import data, history_sources, paper_archive, reference, research

REVISION_ERRORS = ("PAPER origin candles", "previously observed PAPER candles")


def candidate(db, asset):
    row = db.execute("SELECT * FROM paper WHERE asset=? ORDER BY (status='active') DESC, sequence DESC LIMIT 1", (asset,)).fetchone()
    if not row or not row["cursor"] or row["version"] != research.VERSION:
        return None
    if row["policy"] not in (research.canonical(research.POLICY), research.canonical(research.LEGACY_POLICY)):
        return None
    if json.loads(row["origin"]).get("source") != "coinbase":
        return None
    if row["status"] == "active":
        return row
    # Recover a slot retired by the old two-strike policy, if no newer row
    # has replaced it and its original evidence is still intact.
    result = json.loads(row["result"] or "{}")
    if (row["status"] == "paused_integrity" and result.get("reason") == "persistent_source_integrity_failure"
            and any(token in result.get("error", "") for token in REVISION_ERRORS)
            and "revision_recovery" not in result):
        return row
    return None


def pending_assets(db):
    rows=db.execute("""SELECT DISTINCT asset FROM paper WHERE
        status='paused_integrity' AND asset LIKE 'CRYPTO:%' AND cursor IS NOT NULL
        AND json_extract(result,'$.reason')='persistent_source_integrity_failure'
        AND json_extract(result,'$.revision_recovery') IS NULL ORDER BY asset""")
    return [r[0] for r in rows if (row:=candidate(db,r[0])) is not None and row["status"]=="paused_integrity"]


def exact_coinbase(symbol, anchor, end):
    """Fetch a fixed interval independently with smaller, bounded pages."""
    start = datetime.fromisoformat(anchor).replace(tzinfo=UTC)
    if not 0 < (end-start).days <= 600:
        raise ValueError("Coinbase recovery range outside bounded history")
    records = {}
    cursor = start
    deadline=time.monotonic()+history_sources.HISTORY_SECONDS
    while cursor < end:
        if time.monotonic()>deadline:
            raise TimeoutError("Coinbase recovery request deadline")
        stop=min(cursor+timedelta(days=90),end)
        for stamp,lo,hi,opn,close,vol in data.candle_request(symbol,cursor,stop):
            ts=datetime.fromtimestamp(stamp,UTC)
            if not cursor <= ts < stop:
                continue
            if ts.hour or ts.minute or ts.second or ts.microsecond:
                raise ValueError("non-midnight Coinbase recovery candle")
            record=(opn,hi,lo,close,vol)
            if ts in records and records[ts]!=record:
                raise ValueError("conflicting Coinbase recovery candle")
            records[ts]=record
        cursor=stop
    bars=pd.DataFrame(list(records.values()),index=pd.DatetimeIndex(records,tz="UTC").tz_localize(None),
                      columns=data.COLUMNS).sort_index()
    expected=pd.date_range(start.date(),end.date()-timedelta(days=1),freq="D")
    return history_sources.validated_history(bars,expected,minimum=1)


def central_review(row, spec, bars, now, d, v):
    try:
        from research.portfolio_qualification.eaverse_coverage import audit_record
    except ImportError:
        return None
    return audit_record({"version":row["version"],"asset":row["asset"],"id":research.digest(spec),
                         "spec":row["spec"],"source":"coinbase","snapshot":data.fingerprint(bars),
                         "asof":str(bars.index[-1].date()),"code":os.getenv("GITHUB_SHA","local"),
                         "policy":research.canonical(research.POLICY),"discovered":research.canonical(d),
                         "validated":research.canonical(v)}, "technical")


def recover(db, asset, market, bars, now):
    """Return (outcome, PAPER frame). No state mutation on unconfirmed revision."""
    if market.source!="coinbase" or market.name!="CRYPTO":
        return None,bars
    row=candidate(db,asset)
    if row is None:
        return None,bars
    current=bars.loc[row["anchor"]:]
    def matches(frame):
        return (data.fingerprint(frame.loc[:row["cutoff"]])==row["digest"]
                and data.fingerprint(frame.loc[:row["cursor"]])==row["history_digest"])
    if matches(current) and row["status"]=="active":
        return None,bars
    old,source=paper_archive.read_prefix(db,row["sequence"])
    expected=pd.date_range(row["anchor"],row["cursor"],freq="D")
    if old is None or source!="coinbase" or not old.index.equals(expected) or not matches(old):
        return {"status":"waiting","reason":"frozen archive unavailable or invalid"},bars
    end=history_sources.closed_end(now)
    try:
        exact=exact_coinbase(asset.split(":",1)[1],row["anchor"],end)
    except (OSError,ValueError,TypeError,RuntimeError) as exc:
        return {"status":"waiting","reason":f"same-source recovery: {exc}"[:240]},bars
    if data.fingerprint(exact)!=data.fingerprint(current):
        return {"status":"waiting","reason":"Coinbase requests disagree; frozen evidence unchanged"},bars
    if matches(exact):
        # The old source has returned exactly the verified prefix again.
        if row["status"]=="paused_integrity":
            prior=json.loads(row["result"] or "{}")
            prior["revision_recovery"]={"status":"resumed","checked_at":now.isoformat()}
            db.execute("UPDATE paper SET status='active',result=? WHERE sequence=?", (research.canonical(prior),row["sequence"]))
            return {"status":"resumed","sequence":row["sequence"]},bars
        return None,bars
    spec=json.loads(row["spec"]); origin=json.loads(row["origin"])
    if research.digest(spec)!=origin.get("id") or row["cost"]!=market.cost_bps:
        return {"status":"waiting","reason":"frozen identity or cost mismatch"},bars
    changed=sum(data.fingerprint(old.loc[[day]])!=data.fingerprint(exact.loc[[day]]) for day in old.index)
    # The long history is used only for fresh qualification, not old evidence.
    if len(bars)<600:
        return {"status":"waiting","reason":"insufficient history for fresh qualification"},bars
    desired=research.target(bars,research.features(bars,[spec]),spec,365)
    discovery=research.history_metrics(bars,desired,bars.index[200:-research.MIN_VALIDATION_BARS-4],row["cost"],365)
    validation=research.history_metrics(bars,desired,bars.index[-research.MIN_VALIDATION_BARS:],row["cost"],365)
    validation["execution_audit"]=reference.audit_validation(bars,desired,row["cost"],validation)
    receipt=central_review(row,spec,bars,now,discovery,validation)
    if receipt is None:
        return {"status":"waiting","reason":"central research contract unavailable"},bars
    if receipt.get("status")=="INVALID_EVIDENCE":
        return {"status":"waiting","reason":"central evidence invalid"},bars
    prior=json.loads(row["result"] or "{}")
    evidence={"status":"recheck_rejected","changed_candles":changed,"checked_at":now.isoformat(),
              "old_origin_sha256":row["digest"],"old_observed_sha256":row["history_digest"],
              "new_source_sha256":data.fingerprint(exact),"source":"coinbase",
              "discovery":discovery,"validation":validation,"superlab_receipt":receipt}
    failures=[label for label, passed in (("discovery",discovery["pass"]),("validation",validation["pass"]),
                                         ("execution_audit",validation["execution_audit"]["status"]=="matched")) if not passed]
    accepted=not failures
    if failures:
        evidence["reason"]="failed_"+ "_and_".join(failures)
    if accepted:
        now=max(now,datetime.now(UTC)) if os.getenv("GITHUB_ACTIONS")=="true" else now
        start=max(now.date()+timedelta(days=1),bars.index[-1].date()+timedelta(days=1)).isoformat()
        anchor=bars.iloc[-400:]; cutoff=str(anchor.index[-1].date())
        previous=db.execute("SELECT count(*) FROM paper WHERE asset=? AND status='paused_integrity'",(asset,)).fetchone()[0]
        if row["status"]=="paused_integrity":
            from .paper_admission import CAPACITY
            active=db.execute("SELECT count(*) FROM paper WHERE status='active' AND asset LIKE 'CRYPTO:%'").fetchone()[0]
            if active>=CAPACITY["CRYPTO"]:
                return {"status":"waiting","reason":"PAPER capacity reserved for existing active observations"},bars
        if origin.get("revision_replaces") or previous>=2:
            evidence["status"]="recheck_rejected"
            evidence["reason"]="repeated_provider_revision_quarantine"
            accepted=False
        else:
            evidence.update(status="restarted",new_start=start)
    # Preserve the old status/evidence (including its original error) and never
    # overwrite price hashes, observed returns, cursor or archived candles.
    result={**prior,"reason":"confirmed_coinbase_provider_revision","forward_validation_complete":False,
            "last_verified_cursor":row["cursor"],"revision_recovery":evidence}
    db.execute("UPDATE paper SET status='paused_integrity',result=? WHERE sequence=?",
               (research.canonical(result),row["sequence"]))
    if accepted:
        new_origin={**origin,"revision_replaces":row["sequence"],"data_start":str(bars.index[0].date()),
                    "data_end":cutoff,"data_sha256":data.fingerprint(bars),
                    "code":os.getenv("GITHUB_SHA","local"),"periods":365,
                    "discovery":discovery,"validation":validation,"superlab_receipt":receipt,
                    "revision_recovery":evidence}
        inserted=db.execute("""INSERT INTO paper(asset,spec,cost,start,anchor,cutoff,digest,version,policy,origin,status)
            VALUES(?,?,?,?,?,?,?,?,?,?,'active')""",
            (asset,row["spec"],row["cost"],start,str(anchor.index[0].date()),cutoff,data.fingerprint(anchor),
             row["version"],research.canonical(research.POLICY),research.canonical(new_origin)))
        fresh=db.execute("SELECT * FROM paper WHERE sequence=?",(inserted.lastrowid,)).fetchone()
        paper_archive.capture(db,fresh,anchor)
        evidence["replacement_sequence"]=inserted.lastrowid
        db.execute("UPDATE paper SET result=? WHERE sequence=?", (research.canonical(result),row["sequence"]))
    db.execute("DELETE FROM paper_data_issues WHERE asset=?",(asset,))
    return {"sequence":row["sequence"],**evidence},bars
