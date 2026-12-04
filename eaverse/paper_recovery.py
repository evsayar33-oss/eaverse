"""Requalify PAPER after a provider revision or a missing legacy archive.

A changed provider history cannot extend frozen PAPER evidence. A paused
legacy equity with no archive can only start a separate future epoch; its
original record stays frozen. Fresh epochs pass the usual execution checks.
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
    if json.loads(row["origin"]).get("source") not in {"coinbase", "yahoo"}:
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


def pending_assets(db, market_name="CRYPTO"):
    rows=db.execute("""SELECT DISTINCT asset FROM paper WHERE
        status='paused_integrity' AND asset LIKE ? AND cursor IS NOT NULL
        AND json_extract(result,'$.reason')='persistent_source_integrity_failure'
        AND json_extract(result,'$.revision_recovery') IS NULL ORDER BY asset""", (market_name+":%",))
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


def equity_sessions(market, anchor, end):
    sessions=history_sources.equity_calendar(market.calendar, pd.Timestamp(end).date()).sessions
    if sessions.tz is not None:
        sessions=sessions.tz_localize(None)
    return sessions[(sessions>=pd.Timestamp(anchor)) & (sessions<=pd.Timestamp(end))]


def exact_yahoo(symbol, market, anchor, now, through):
    """Refetch the same adjusted daily convention over the frozen window."""
    frame=history_sources.equities_long(symbol,market,now,start=anchor,minimum=1)
    expected=equity_sessions(market,anchor,through)
    return history_sources.validated_history(frame,expected,minimum=1)


def capacity_available(db, row, market):
    if row["status"]=="active":
        return True
    from .paper_admission import CAPACITY
    active=db.execute("SELECT count(*) FROM paper WHERE status='active' AND asset LIKE ?",
                      (market.name+":%",)).fetchone()[0]
    return active<CAPACITY[market.name]


def central_review(row, spec, bars, now, d, v):
    try:
        from research.portfolio_qualification.eaverse_coverage import audit_record
    except ImportError:
        return None
    return audit_record({"version":row["version"],"asset":row["asset"],"id":research.digest(spec),
                         "spec":row["spec"],"source":json.loads(row["origin"])["source"],"snapshot":data.fingerprint(bars),
                         "asof":str(bars.index[-1].date()),"code":os.getenv("GITHUB_SHA","local"),
                         "policy":research.canonical(research.POLICY),"discovered":research.canonical(d),
                         "validated":research.canonical(v)}, "technical")


def recover(db, asset, market, bars, now):
    """Return (outcome, PAPER frame). No state mutation on unconfirmed revision."""
    if (market.source,market.name) not in {("coinbase","CRYPTO"),("yahoo","US"),("yahoo","BIST")}:
        return None,bars
    row=candidate(db,asset)
    if row is None or json.loads(row["origin"]).get("source") != market.source:
        return None,bars
    current=bars.loc[row["anchor"]:]
    def matches(frame):
        return (data.fingerprint(frame.loc[:row["cutoff"]])==row["digest"]
                and data.fingerprint(frame.loc[:row["cursor"]])==row["history_digest"])
    if matches(current) and row["status"]=="active":
        return None,bars
    old,source=paper_archive.read_prefix(db,row["sequence"])
    expected=(equity_sessions(market,row["anchor"],row["cursor"]) if market.calendar else
              pd.date_range(row["anchor"],row["cursor"],freq="D"))
    # A legacy, already-paused equity may have no archived chunks. A corrupt
    # or partial archive is not the same case and must stay fail-closed.
    missing_archive = (old is None and market.calendar and market.source=="yahoo"
                       and row["status"]=="paused_integrity" and bool(row["history_digest"]))
    if not missing_archive and (old is None or source!=market.source or not old.index.equals(expected) or not matches(old)):
        return {"status":"waiting","reason":"frozen archive unavailable or invalid"},bars
    if current.empty or (missing_archive and current.index[-1]<=pd.Timestamp(row["cursor"])):
        return {"status":"waiting","reason":"current source omits frozen window"},bars
    end=history_sources.closed_end(now)
    try:
        exact=(exact_yahoo(asset.split(":",1)[1],market,row["anchor"],now,current.index[-1])
               if market.source=="yahoo" else exact_coinbase(asset.split(":",1)[1],row["anchor"],end))
    except (OSError,ValueError,TypeError,RuntimeError) as exc:
        return {"status":"waiting","reason":f"same-source recovery: {exc}"[:240]},bars
    prefix_index=expected if missing_archive else old.index
    if not prefix_index.isin(exact.index).all() or data.fingerprint(exact)!=data.fingerprint(current):
        return {"status":"waiting","reason":f"{market.source} requests disagree or omit history; frozen evidence unchanged"},bars
    if not missing_archive and matches(exact):
        # The old source has returned exactly the previously archived prefix.
        if row["status"]=="paused_integrity":
            if not capacity_available(db,row,market):
                return {"status":"waiting","reason":"PAPER capacity reserved for existing active observations"},bars
            prior=json.loads(row["result"] or "{}")
            prior["revision_recovery"]={"status":"resumed","checked_at":now.isoformat()}
            db.execute("UPDATE paper SET status='active',result=? WHERE sequence=?", (research.canonical(prior),row["sequence"]))
            return {"status":"resumed","sequence":row["sequence"]},bars
        return None,bars
    spec=json.loads(row["spec"]); origin=json.loads(row["origin"])
    if research.digest(spec)!=origin.get("id") or row["cost"]!=market.cost_bps:
        return {"status":"waiting","reason":"frozen identity or cost mismatch"},bars
    # No exact per-candle comparison is possible without the old archive.
    changed=(None if missing_archive else
             sum(data.fingerprint(old.loc[[day]])!=data.fingerprint(exact.loc[[day]]) for day in old.index))
    if missing_archive:
        unstable=db.execute("""SELECT count(*) FROM paper WHERE asset=?
            AND status IN ('paused_integrity','revised_before_start')""",(asset,)).fetchone()[0]
        if origin.get("revision_replaces") or unstable>=2:
            return {"status":"waiting","reason":"repeated_provider_revision_quarantine"},bars
        if not capacity_available(db,row,market):
            return {"status":"waiting","reason":"PAPER capacity reserved for existing active observations"},bars
    # The long history is used only for fresh qualification, not old evidence.
    if len(bars)<600:
        return {"status":"waiting","reason":"insufficient history for fresh qualification"},bars
    periods=252 if market.calendar else 365
    desired=research.target(bars,research.features(bars,[spec]),spec,periods)
    discovery=research.history_metrics(bars,desired,bars.index[200:-research.MIN_VALIDATION_BARS-4],row["cost"],periods)
    validation=research.history_metrics(bars,desired,bars.index[-research.MIN_VALIDATION_BARS:],row["cost"],periods)
    validation["execution_audit"]=reference.audit_validation(bars,desired,row["cost"],validation)
    receipt=central_review(row,spec,bars,now,discovery,validation)
    if receipt is None:
        return {"status":"waiting","reason":"central research contract unavailable"},bars
    if receipt.get("status")=="INVALID_EVIDENCE" or (missing_archive and receipt.get("live_allowed") is not False):
        return {"status":"waiting","reason":"central evidence invalid"},bars
    prior=json.loads(row["result"] or "{}")
    evidence={"status":"recheck_rejected","changed_candles":changed,"checked_at":now.isoformat(),
              "old_origin_sha256":row["digest"],"old_observed_sha256":row["history_digest"],
              "new_source_sha256":data.fingerprint(exact),"source":market.source,
              "discovery":discovery,"validation":validation,"superlab_receipt":receipt}
    failures=[label for label, passed in (("discovery",discovery["pass"]),("validation",validation["pass"]),
                                         ("execution_audit",validation["execution_audit"]["status"]=="matched")) if not passed]
    accepted=not failures
    if failures:
        evidence["reason"]="failed_"+ "_and_".join(failures)
    if missing_archive:
        evidence["status"]="fresh_epoch_qualified" if accepted else "fresh_epoch_rejected"
        evidence["old_archive_status"]="missing"
        evidence["matches_old_hashes"]=matches(exact)
        if not accepted:
            return {"status":"waiting","reason":"fresh qualification: "+evidence["reason"]},bars
    if accepted:
        now=max(now,datetime.now(UTC)) if os.getenv("GITHUB_ACTIONS")=="true" else now
        start=max(now.date()+timedelta(days=1),bars.index[-1].date()+timedelta(days=1)).isoformat()
        if market.calendar:
            import exchange_calendars as xcals
            start=xcals.get_calendar(market.calendar).date_to_session(start,direction="next").strftime("%Y-%m-%d")
        anchor=bars.iloc[-400:]; cutoff=str(anchor.index[-1].date())
        previous=db.execute("SELECT count(*) FROM paper WHERE asset=? AND status='paused_integrity'",(asset,)).fetchone()[0]
        if not capacity_available(db,row,market):
            return {"status":"waiting","reason":"PAPER capacity reserved for existing active observations"},bars
        if market.calendar:
            # Apply the same repeated-instability limit as normal admission,
            # including this newly confirmed incident if still active.
            previous=db.execute("""SELECT count(*) FROM paper WHERE asset=?
                AND status IN ('paused_integrity','revised_before_start')""",(asset,)).fetchone()[0]+(row["status"]=="active")
        if origin.get("revision_replaces") or previous>=2:
            evidence["status"]="recheck_rejected"
            evidence["reason"]="repeated_provider_revision_quarantine"
            accepted=False
        else:
            evidence.update(status="fresh_epoch_started" if missing_archive else "restarted",new_start=start)
    # Preserve the old status/evidence (including its original error) and never
    # overwrite price hashes, observed returns, cursor or archived candles.
    result={**prior,"reason":f"confirmed_{market.source}_provider_revision","forward_validation_complete":False,
            "last_verified_cursor":row["cursor"],"revision_recovery":evidence}
    if not missing_archive:
        db.execute("UPDATE paper SET status='paused_integrity',result=? WHERE sequence=?",
                   (research.canonical(result),row["sequence"]))
    if accepted:
        new_origin={**origin,"revision_replaces":row["sequence"],"data_start":str(bars.index[0].date()),
                    "data_end":cutoff,"data_sha256":data.fingerprint(bars),
                    "code":os.getenv("GITHUB_SHA","local"),"periods":periods,
                    "discovery":discovery,"validation":validation,"superlab_receipt":receipt,
                    "revision_recovery":evidence}
        inserted=db.execute("""INSERT INTO paper(asset,spec,cost,start,anchor,cutoff,digest,version,policy,origin,status)
            VALUES(?,?,?,?,?,?,?,?,?,?,'active')""",
            (asset,row["spec"],row["cost"],start,str(anchor.index[0].date()),cutoff,data.fingerprint(anchor),
             row["version"],research.canonical(research.POLICY),research.canonical(new_origin)))
        fresh=db.execute("SELECT * FROM paper WHERE sequence=?",(inserted.lastrowid,)).fetchone()
        paper_archive.capture(db,fresh,anchor)
        evidence["replacement_sequence"]=inserted.lastrowid
        if not missing_archive:
            db.execute("UPDATE paper SET result=? WHERE sequence=?", (research.canonical(result),row["sequence"]))
    db.execute("DELETE FROM paper_data_issues WHERE asset=?",(asset,))
    return {"sequence":row["sequence"],**evidence},bars
