"""Read-only proof of current checkpoint, archived original spec and new codec."""
from contextlib import closing
import json,os,sqlite3,tempfile
from pathlib import Path
from eaverse import checkpoint,recovery_archive,storage_codec

def run():
    with tempfile.TemporaryDirectory(prefix="recovery-restore-") as tmp:
        path=Path(tmp)/"latest.sqlite"
        checkpoint.restore(path)
        if not path.exists():raise ValueError("established checkpoint required")
        found=None
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            db.row_factory=storage_codec.row_factory
            for r in db.execute("SELECT version,asset,id,snapshot,asof,code,discovered FROM attempts WHERE policy='' AND spec='' AND json_valid(discovered) AND json_extract(discovered,'$.archive') IS NOT NULL LIMIT 64"):
                a=json.loads(r["discovered"]);sha=a["archive"]
                if a.get("outcome") not in ("historical_loss","historical_break_even","discovery_gate_failed","validation_gate_failed","invalid_evidence"):continue
                original=recovery_archive.restore(db,sha,(r["version"],r["asset"],r["id"]))
                if not original.get("spec") or any(original[k]!=r[k] for k in ("snapshot","asof","code")):
                    raise ValueError("original strategy provenance mismatch")
                found={"version":r["version"],"asset":r["asset"],"id":r["id"],"archive_sha256":sha}
                break
        cap=checkpoint.disk_capacity(path)
        # Work only on this restored disposable checkpoint; no publishing.
        proof=storage_codec.compact(path)
        print("RECOVERY_RESTORE_PROOF "+json.dumps({"archive_status":"VERIFIED_ORIGINAL_SPEC" if found else "NO_ELIGIBLE_ARCHIVED_ROW_IN_SAMPLE",
            "original":found,"codec":proof,"capacity":cap,"remote_state_changed":False},sort_keys=True),flush=True)

if __name__=="__main__":run()
