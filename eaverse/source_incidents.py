"""Bounded recovery scheduling and read-only evidence for existing data incidents.

An operational health reset is not proof of frozen PAPER continuity.
No data synthesis, provider substitution, or PAPER state changes are made here.
"""


def is_open(db, asset):
    row = db.execute("SELECT failures FROM health WHERE asset=?", (asset,)).fetchone()
    return row is not None and row[0] >= 2


def can_reset(db, asset):
    # A fresh price does not resolve a frozen PAPER quarantine.
    row = db.execute("SELECT status FROM paper WHERE asset=? ORDER BY sequence DESC LIMIT 1",
                     (asset,)).fetchone()
    return row is None or row[0] != "paused_integrity"


def retry_symbols(db, market_name, symbols, active_symbols, today):
    """Use at most one existing rotation slot, honoring its due day."""
    prefix = market_name + ":"
    rows = db.execute("""
        SELECT h.asset FROM health h
        LEFT JOIN asset_rotation r ON r.market=? AND r.symbol=substr(h.asset,?)
        WHERE h.asset LIKE ? AND h.failures>=2 AND (r.due IS NULL OR r.due<=?)
        ORDER BY COALESCE(r.visited,''), h.asset
        """, (market_name, len(prefix)+1, prefix+"%", today.isoformat()))
    for row in rows:
        symbol = row[0][len(prefix):]
        if symbol in symbols and symbol not in active_symbols:
            return [symbol]
    return []


def snapshot(db):
    """Expose the current incident ledger, including non-active PAPER assets.

    Last price receipt can be historical; its timestamps and digest remain
    explicit. A health reset is never a statement about PAPER acceptance.
    """
    result = []
    for asset, failures, episode in db.execute("""
            SELECT asset,failures,episode FROM health
            WHERE (failures>=2 OR episode>1)
              AND (asset LIKE 'US:%' OR asset LIKE 'BIST:%' OR asset LIKE 'CRYPTO:%')
            ORDER BY asset"""):
        receipt = db.execute("""
            SELECT source,checked,last_bar,status,snapshot FROM history_coverage
            WHERE asset=? ORDER BY checked DESC,source LIMIT 1""",(asset,)).fetchone()
        paper = db.execute("SELECT status,cursor FROM paper WHERE asset=? ORDER BY sequence DESC LIMIT 1",
                           (asset,)).fetchone()
        result.append({"asset":asset,"failures":failures,"episode":episode,
            "status":"OPEN" if failures>=2 else "RECHECK_PENDING" if failures else "HEALTH_RESET_NOT_PAPER_PROOF",
            "last_price_receipt":dict(zip(("source","checked","through","history_status","snapshot_sha256"),receipt)) if receipt else None,
            "latest_paper":dict(zip(("status","cursor"),paper)) if paper else None,
            "paper_continuity_verified":False})
    return result
