"""Read-only real checkpoint footprint and exact codec benchmark."""
import hashlib
import json
import sqlite3
import tempfile
import time
from pathlib import Path
from contextlib import closing
from eaverse import checkpoint as c, checkpoint_generation as g

def inventory(db):
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True)) as con:
        if con.execute("PRAGMA quick_check").fetchone()[0]!="ok":
            raise ValueError("checkpoint integrity")
        rows=con.execute("SELECT name,sum(pgsize),sum(payload),sum(unused) FROM dbstat GROUP BY name ORDER BY sum(pgsize) DESC").fetchall()
        return [dict(name=n,allocated_bytes=a,payload_bytes=p,unused_bytes=u) for n,a,p,u in rows]

def main():
    with tempfile.TemporaryDirectory(prefix="storage-proof-") as work:
        root=Path(work);db=root/"state.sqlite"
        selected=g.select(c.assets(include_delta=True))
        if selected is None:raise ValueError("no checkpoint")
        c.restore(db)
        after=g.select(c.assets(include_delta=True))
        if c.generation_pin(selected)!=c.generation_pin(after):raise ValueError("checkpoint changed during proof")
        sha=c.file_digest(db)
        if selected["kind"]!="full" and sha!=selected["target_sha256"]:raise ValueError("target digest")
        rows=inventory(db)
        print("STORAGE_FOOTPRINT "+json.dumps(dict(generation=selected["generation"],raw_bytes=db.stat().st_size,
              raw_sha256=sha,objects=rows,remote_state_changed=False,delete_authorized=False)),flush=True)
        from research.portfolio_qualification import eaverse_coverage as independent
        start=time.monotonic();archive=root/"verified.sqlite.zst"
        c.zstd_archive(db,archive,c.disk_capacity(db)["max_archive_bytes"])
        restored=root/"independent.sqlite"
        independent.expand_verified(archive,restored,c.file_digest(archive))
        if c.file_digest(restored)!=sha:raise ValueError("independent byte parity")
        print("STORAGE_RESTORE_PROOF "+json.dumps(dict(status="EXACT_INDEPENDENT_MATCH",
              raw_bytes=db.stat().st_size,compressed_bytes=archive.stat().st_size,
              raw_sha256=sha,elapsed_seconds=round(time.monotonic()-start,2),
              raw_delta_budget=c.delta_raw_budget(c.disk_capacity(db),archive.stat().st_size,archive.stat().st_size),
              remote_state_changed=False)),flush=True)
if __name__=="__main__":main()
