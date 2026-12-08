"""Reserve a small turn for exact short-history candidates already in research."""
import json
import time
from collections import Counter

from . import conditional_paper, coverage_forward

MAX_ATTEMPTS = 4
MAX_SECONDS = 5


def run(db, short_panel, short_markets, dates, cutoffs, now, *, seconds=MAX_SECONDS):
    """Register only an existing, matching research row; leave PAPER untouched."""
    coverage_forward.initialize(db)
    deadline = time.monotonic() + min(MAX_SECONDS, seconds)
    counts = Counter()
    sources = {asset: short_markets[asset].source for asset, bars in short_panel.items()
               if asset in short_markets and 0 < len(bars) < 600}
    if not sources or seconds <= 0:
        return dict(counts)
    today = now.date().isoformat()
    rows = db.execute("""
        SELECT f.*
        FROM native_paper_candidates n
        JOIN independent_forward_trials f USING(asset, version, id)
        JOIN json_each(?) source ON source.key = f.asset AND source.value = n.source
        WHERE n.status = 'waiting_source'
          AND n.reason LIKE 'fewer than 600 completed bars; prospective research%'
          AND f.status IN ('queued', 'waiting_history', 'waiting_calendar', 'waiting_source', 'retry_error')
          AND f.state IS NULL
          AND (f.checked IS NULL OR substr(f.checked, 1, 10) < ?)
        ORDER BY coalesce(f.checked, ''), n.asof, f.asset, f.version, f.id
        LIMIT ?
    """, (json.dumps(sources), today, MAX_ATTEMPTS)).fetchall()
    for row in rows:
        if time.monotonic() >= deadline:
            break
        asset = row["asset"]
        market = short_markets[asset]
        db.execute("SAVEPOINT priority_short_forward")
        try:
            status = coverage_forward.register(db, row, short_panel[asset], market, dates, cutoffs, now)
        except conditional_paper.Waiting as exc:
            db.execute("ROLLBACK TO priority_short_forward")
            status = coverage_forward.update(db, row, exc.status, now, str(exc)[:220])
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as exc:
            db.execute("ROLLBACK TO priority_short_forward")
            status = coverage_forward.update(db, row, "retry_error", now, str(exc)[:220])
        finally:
            db.execute("RELEASE priority_short_forward")
        counts[status] += 1
    return dict(counts)
