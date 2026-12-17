"""Lossless market retirement partition; only an exact cold-proven snapshot may be used.

The original checkpoint and all archive dependencies remain immutable. The
working partition is a distinct file; this module never replaces production
or removes any remote asset. Engine/reader scope rules activate only when a
validated partition marker exists in the restored working database.
"""
import json,sqlite3
from pathlib import Path
from contextlib import closing
from . import checkpoint
from scripts.equity_partition_proof import measure,tables,qi

SCOPE=("US","BIST")
VERSION="eaverse.equity_scope_partition.v1"

def marker(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scope_retirement'").fetchone():return None
    rows=db.execute("SELECT receipt FROM scope_retirement").fetchall()
    if len(rows)!=1:raise ValueError("ambiguous scope retirement")
    receipt=json.loads(rows[0][0])
    if receipt.get("schema")!=VERSION or receipt.get("retired_scope")!=list(SCOPE) or receipt.get("all_pins_cold_verified") is not True:
        raise ValueError("invalid scope retirement marker")
    return receipt

def is_retired(db,asset):
    return isinstance(asset,str) and asset.split(":",1)[0] in SCOPE and marker(db) is not None

def active_markets(db,names):
    if marker(db) is None:return list(names)
    return [n for n in names if n not in SCOPE]

def assert_scope(db,names):
    if list(names)!=active_markets(db,names):raise ValueError("retired equity scope cannot be researched")

def prepare(original,scratch,proof):
    """Check exact archive proof and retain every non-retired row byte-for-byte."""
    original,scratch=Path(original),Path(scratch)
    sha=checkpoint.file_digest(original)
    if proof.get("source_raw_sha256")!=sha or proof.get("all_pins_cold_verified") is not True or proof.get("scope")!=list(SCOPE):
        raise ValueError("exact independent archive proof required")
    if type(proof.get("generation")) is not int or proof["generation"]<=0 or type(proof.get("archive_files")) is not int or proof["archive_files"]<=0:
        raise ValueError("incomplete archive proof")
    with closing(sqlite3.connect(original.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        if marker(db) is not None:raise ValueError("already partitioned")
    result=measure(original,scratch)
    receipt={"schema":VERSION,"retired_scope":list(SCOPE),"source_raw_sha256":sha,
             "source_generation":proof["generation"],"archive_files":proof["archive_files"],
             "all_pins_cold_verified":True,"retired_rows":result["retired_direct_rows_by_table"],
             "retained_tables_verified":result["all_retained_tables_digest_verified"],
             "raw_before_bytes":result["raw_before_bytes"],"raw_partition_bytes":result["scratch_raw_after_bytes"],
             "source_retention_required":True,"central_lab_accept":False,"paper_approved":False,"live_allowed":False}
    with closing(sqlite3.connect(scratch)) as db,db:
        db.execute("CREATE TABLE scope_retirement (id INTEGER PRIMARY KEY CHECK(id=1), receipt TEXT NOT NULL)")
        db.execute("INSERT INTO scope_retirement VALUES(1,?)",(json.dumps(receipt,sort_keys=True,separators=(",",":")),))
        if marker(db)!=receipt:raise ValueError("partition marker mismatch")
        if db.execute("PRAGMA quick_check").fetchone()[0]!="ok":raise ValueError("partition integrity")
    if checkpoint.file_digest(original)!=sha:raise ValueError("original modified")
    return receipt
