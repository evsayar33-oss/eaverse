"""Operational macro refresh; leave the frozen events/PAPER evaluator untouched."""

import json
from concurrent.futures import ThreadPoolExecutor

from .events import ALFRED_RELEASES, ARCHIVES, FAMILIES, VINTAGE, parse_dates
from .universe import REFERENCE, read_url


def refresh(db, today, *, recovery_window=False):
    rows = {row["family"]: row for row in db.execute("SELECT * FROM event_catalog")}
    event_dates, coverage = {}, {}
    day = today.isoformat()
    checked = day + ('/recovery' if recovery_window else '')
    frozen = json.loads((REFERENCE / 'us-macro-dates.json').read_text())

    def download(family):
        sources = [ARCHIVES[family]] if family in ARCHIVES else []
        if family in ALFRED_RELEASES:
            sources.append((f"https://alfred.stlouisfed.org/release?rid={ALFRED_RELEASES[family]}",
                            VINTAGE, "%Y-%m-%d"))
        failure = "archive coverage insufficient"
        for url, pattern, fmt in sources:
            try:
                days = parse_dates(read_url(url), pattern, fmt, today)
                recent = [day for day in days if day >= f"{today.year - 3}-01-01"]
                if len(recent) >= (15 if family == "FOMC" else 24):
                    return days, None
            except (OSError, ValueError) as exc:
                failure = type(exc).__name__
        return None, failure

    def should_download(row):
        if row is None:
            return True
        if row["asof"] == day or row["checked"] == checked:
            return False
        # A failed first check must not suppress all subsequent hourly runs.
        # Allow one later retry, without repeating a successful or PM check.
        if row["checked"] == day:
            return recovery_window and bool(row["error"])
        return row["checked"] != day + "/recovery"

    pending = [family for family in sorted(FAMILIES) if should_download(rows.get(family))]
    with ThreadPoolExecutor(max_workers=4) as workers:
        for family, (days, error) in zip(pending, workers.map(download, pending)):
            if days:
                db.execute("INSERT OR REPLACE INTO event_catalog (family, asof, checked, dates, error) VALUES (?,?,?,?,?)",
                           (family, day, checked, json.dumps(days), None))
            elif family in rows:
                db.execute("UPDATE event_catalog SET checked=?, error=? WHERE family=?",
                           (checked, error, family))
            else:
                # A cold-start failure also consumes its slot; keep bundled
                # as-of evidence instead of treating the failure as freshness.
                db.execute("INSERT INTO event_catalog (family, asof, checked, dates, error) VALUES (?,?,?,?,?)",
                           (family, frozen["asof"], checked,
                            json.dumps(frozen["families"][family]), error))

    for row in db.execute("SELECT * FROM event_catalog"):
        dates = json.loads(row["dates"])
        event_dates[row["family"]] = dates
        coverage[row["family"]] = {"dates": len(dates), "fetched": row["asof"],
                                   "usable": True, "error": row["error"]}
    for family in sorted(FAMILIES):
        if family not in coverage:
            event_dates[family] = frozen["families"][family]
            coverage[family] = {"usable": True, "dates": len(event_dates[family]),
                                "fetched": frozen["asof"], "error": "bundled_snapshot"}
    return event_dates, coverage
