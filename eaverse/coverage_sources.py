"""Source-gap receipts for catalog research; no forward execution rules live here.

Keep the byte-pinned native forward executor unchanged. A missing provider is
recorded before there is data to run a trial; existing epochs are never edited.
"""
from . import coverage_forward


def sync(db, failed, observed, now):
    """Note attempted outages, seed a bounded wait, and drop recovered gaps."""
    coverage_forward.initialize(db)
    db.execute("""CREATE TABLE IF NOT EXISTS independent_forward_source_gap (
        asset TEXT PRIMARY KEY, first_missing TEXT NOT NULL, last_missing TEXT NOT NULL)""")
    observed = set(observed)
    db.executemany("DELETE FROM independent_forward_source_gap WHERE asset=?",
                   ((asset,) for asset in observed))
    stamp = now.isoformat()
    seeded = 0
    for asset in sorted(set(failed) - observed):
        db.execute("""INSERT INTO independent_forward_source_gap VALUES (?,?,?)
            ON CONFLICT(asset) DO UPDATE SET last_missing=excluded.last_missing""",
                   (asset, stamp, stamp))
        # Never build an unbounded strategy backlog against a missing provider.
        # The regular scheduler takes over each frame when source data arrives.
        for frame in ("1d", "1w"):
            if db.execute("""SELECT 1 FROM independent_forward_cursor
                    WHERE asset=? AND frame=? LIMIT 1""", (asset, frame)).fetchone():
                continue
            if coverage_forward.enqueue(db, asset, frame, 0):
                db.execute("""UPDATE independent_forward_trials
                    SET status='waiting_source', reason='provider observation unavailable', checked=?
                    WHERE asset=? AND frame=? AND status='queued' AND state IS NULL""",
                           (stamp, asset, frame))
                seeded += 1
    return {"recorded_outages_this_run": len(set(failed) - observed),
            "seeded_waiting_ranks_this_run": seeded,
            "assets_waiting_on_source": db.execute(
                "SELECT count(*) FROM independent_forward_source_gap").fetchone()[0]}
