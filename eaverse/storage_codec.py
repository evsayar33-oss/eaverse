"""Lossless, self-verifying SQLite storage for large opaque research JSON.

Only opaque payloads are packed. SQL-queryable JSON, strategy identity, price
history, risk gates and the frozen forward record remain unchanged. Mixed old
TEXT and packed BLOB rows are readable through ``row_factory``. No evidence is
removed. A failure rolls back the transaction instead of publishing new state.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import struct
import zlib
from pathlib import Path

MAGIC = b"EAVJSON\x01"
MAX_PAYLOAD = 32 * 1024 * 1024
MIB = 1024 * 1024
BATCH = 512
# Only these fields are opaque (not used by SQLite JSON operators).
TARGETS = (("native_paper_candidates", "record", "version,asset,id"),
           ("direction_checks", "result", "asset,id"),
           ("exit_discovery_results", "result", "asset,rank,frame"),
           ("strategy_recovery_receipts", "receipt", "version,asset,original_id,original_version"))


def unpack(value):
    if not isinstance(value, bytes) or not value.startswith(MAGIC):
        return value
    offset = len(MAGIC)
    if len(value) < offset + 36:
        raise ValueError("truncated packed research JSON")
    size = struct.unpack(">I", value[offset:offset+4])[0]
    if size > MAX_PAYLOAD:
        raise ValueError("packed research JSON size exceeds limit")
    sha = value[offset+4:offset+36]
    stream = zlib.decompressobj()
    raw = stream.decompress(value[offset+36:], size+1)
    if (len(raw) != size or not stream.eof or stream.unused_data or stream.unconsumed_tail
            or hashlib.sha256(raw).digest() != sha):
        raise ValueError("packed research JSON integrity mismatch")
    return raw.decode("utf-8")


def pack(value):
    if not isinstance(value, str):
        return value
    raw = value.encode("utf-8")
    if len(raw) > MAX_PAYLOAD or len(raw) < 128:
        return value
    blob = MAGIC + struct.pack(">I",len(raw)) + hashlib.sha256(raw).digest() + zlib.compress(raw, 6)
    if len(blob) + 32 >= len(raw):
        return value
    if unpack(blob) != value:
        raise ValueError("packed research JSON roundtrip failed")
    return blob


def row_factory(cursor, row):
    # sqlite3.Row retains both positional and named access, dict(row), keys(),
    # and the original decoded TEXT values relied on by frozen executors.
    return sqlite3.Row(cursor, tuple(unpack(v) if col[0] in ("record","result","receipt") else v
                                     for col,v in zip(cursor.description,row)))


def digest(db, table, column, keys):
    h=hashlib.sha256(); count=0
    for row in db.execute(f"SELECT {keys},{column} FROM {table} ORDER BY {keys}"):
        payload=unpack(row[-1])
        encoded=json.dumps((*row[:-1],payload),ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()
        h.update(struct.pack(">Q",len(encoded)));h.update(encoded);count+=1
    return count,h.hexdigest()


def compact(path: Path, *, expand=False, vacuum_threshold=8*MIB):
    """Verify logical identities and exact decoded payloads before committing.

    ``expand`` provides an explicit backwards-readable export on a copy. The
    production checkpoint never uses expand. Physical VACUUM happens only
    after a successful transaction, when reclaimable allocation is useful.
    """
    path=Path(path)
    if not path.is_file():
        raise FileNotFoundError(path)
    before=path.stat().st_size
    result={"before_bytes":before,"tables":{},"expanded":expand}
    db=sqlite3.connect(path,timeout=60)
    try:
        db.execute("BEGIN IMMEDIATE")
        names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table,column,keys in TARGETS:
            if table not in names:
                continue
            pre=digest(db,table,column,keys)
            change=saved=0
            # Keyset pagination never loads the full ledger into RAM.
            last=0
            while True:
                rows=db.execute(f"SELECT rowid,{column} FROM {table} WHERE rowid>? AND typeof({column})=? ORDER BY rowid LIMIT ?",
                                (last,"blob" if expand else "text",BATCH)).fetchall()
                if not rows:break
                updates=[]
                for rid,old in rows:
                    new=unpack(old) if expand else pack(old)
                    if new==old:continue
                    if unpack(new)!=unpack(old):raise ValueError("logical JSON changed")
                    oldsize=len(old.encode()) if isinstance(old,str) else len(old)
                    newsize=len(new.encode()) if isinstance(new,str) else len(new)
                    saved+=oldsize-newsize;change+=1;updates.append((new,rid))
                if updates:
                    db.executemany(f"UPDATE {table} SET {column}=? WHERE rowid=?",updates)
                last=rows[-1][0]
            post=digest(db,table,column,keys)
            if post!=pre:
                raise ValueError(f"logical ledger changed: {table}")
            result["tables"][table]={"rows":pre[0],"sha256":pre[1],"changed":change,"payload_bytes_saved":saved}
        db.commit()
        free=db.execute("PRAGMA freelist_count").fetchone()[0]*db.execute("PRAGMA page_size").fetchone()[0]
        if free>=vacuum_threshold or (not expand and before>=576*MIB and free>0):
            db.execute("VACUUM")
        if db.execute("PRAGMA quick_check").fetchone()[0]!="ok":
            raise ValueError("post-compaction SQLite integrity failure")
        for table,column,keys in TARGETS:
            if table in result["tables"]:
                proof=result["tables"][table]
                if digest(db,table,column,keys)!=(proof["rows"],proof["sha256"]):
                    raise ValueError(f"post-VACUUM ledger mismatch: {table}")
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()
    result["after_bytes"]=path.stat().st_size
    return result


def expansion_estimate(path):
    """Estimate the scratch copies needed for canonical TEXT archive export.

    Read only codec headers and SQLite lengths. This estimate is not a
    validation receipt; compact(expand=True) verifies every logical payload.
    """
    path=Path(path)
    count=delta=0
    with sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True) as db:
        names={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table,column,_ in TARGETS:
            if table not in names:
                continue
            for header,stored in db.execute(
                    f"SELECT substr({column},1,?), length({column}) FROM {table} WHERE typeof({column})='blob'",
                    (len(MAGIC)+4,)):
                if not header.startswith(MAGIC):
                    continue
                if len(header)!=len(MAGIC)+4:
                    raise ValueError("truncated stored codec header")
                logical=struct.unpack(">I",header[len(MAGIC):])[0]
                if logical>MAX_PAYLOAD:
                    raise ValueError("invalid stored payload length")
                count+=1
                delta+=max(0,logical-stored)
    # Include page-allocation slack as a scratch safety margin, not a byte cap.
    return count,(path.stat().st_size+delta)*11//10

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db",type=Path,default=Path("runtime/research.sqlite"))
    parser.add_argument("--expand",action="store_true",help="restore readable TEXT on an offline COPY")
    args=parser.parse_args()
    print("LOSSLESS_STORAGE "+json.dumps(compact(args.db,expand=args.expand),sort_keys=True),flush=True)


if __name__=="__main__":main()
