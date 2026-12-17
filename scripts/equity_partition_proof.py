"""One-off local-only measurement of an equity scope partition.

This is NOT a production migration. Keep the entire pinned original and all
indirect dependencies. Never modify or publish the scratch ledger.
"""
import hashlib,json,shutil,sqlite3,struct,tempfile,time
from contextlib import closing
from pathlib import Path
from eaverse import checkpoint as c,checkpoint_generation as g

ANCHOR="state-00000000000000000133-4843d503ba86e7a0dfd838a939f06172768d14ddd0ead5730a483fe101a1c599.sqlite.zst"
TARGET="state-delta-v2-00000000000000000137-4843d503ba86e7a0dfd838a939f06172768d14ddd0ead5730a483fe101a1c599-2c631dafe67d95c0345ff134a20e364036bf68ce68fe590e618d7bb0eb6f0b37-271d9580522f2df6826c970006730aa681c095d2f025fc466197a1f16f9774be.zip"

def qi(s):
    return '"'+s.replace('"','""')+'"'

def predicate(cols):
    parts=[]
    if "asset" in cols:parts.append("coalesce(substr(asset,1,3)='US:' OR substr(asset,1,5)='BIST:',0)")
    if "market" in cols:parts.append("coalesce(market IN ('US','BIST'),0)")
    return " OR ".join(parts) or "0"

def tables(db):
    result={}
    for name in (x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")):
        cols=list(db.execute("PRAGMA table_info("+qi(name)+")"))
        pk=[x[1] for x in sorted((x for x in cols if x[5]),key=lambda x:x[5])]
        result[name]=(predicate({x[1] for x in cols}),",".join(qi(x) for x in pk) if pk else "rowid")
    return result

def field(h,v):
    if v is None:h.update(b"N");return
    if isinstance(v,int):h.update(b"I"+struct.pack(">q",v));return
    if isinstance(v,float):h.update(b"F"+struct.pack(">d",v));return
    if isinstance(v,str):raw=v.encode();tag=b"T"
    elif isinstance(v,bytes):raw=v;tag=b"B"
    else:raise TypeError(type(v))
    h.update(tag+struct.pack(">Q",len(raw)));h.update(raw)

def identity(db,table,where,order):
    h=hashlib.sha256();n=0
    for row in db.execute(f"SELECT * FROM {qi(table)} WHERE {where} ORDER BY {order}"):
        h.update(b"R")
        for value in row:field(h,value)
        n+=1
    return n,h.hexdigest()

def readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri()+"?mode=ro",uri=True)

def measure(original,scratch):
    if Path(original).resolve()==Path(scratch).resolve() or Path(scratch).exists():
        raise ValueError("scratch must be new and distinct")
    before=c.file_digest(original);shutil.copyfile(original,scratch)
    if c.file_digest(scratch)!=before:raise ValueError("scratch copy mismatch")
    with closing(readonly(original)) as src,closing(sqlite3.connect(scratch)) as dst:
        if src.execute("PRAGMA quick_check").fetchone()[0]!="ok":raise ValueError("source integrity")
        if src.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' LIMIT 1").fetchone():
            raise ValueError("trigger dependency requires explicit review")
        plan=tables(src);schema=src.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()
        fks=src.execute("PRAGMA foreign_key_check").fetchall()
        counts={};expected={}
        for name,(where,order) in plan.items():
            n=src.execute(f"SELECT count(*) FROM {qi(name)} WHERE {where}").fetchone()[0]
            if n:counts[name]=n
            expected[name]=identity(src,name,f"NOT ({where})",order)
        with dst:
            for name in counts:
                dst.execute(f"DELETE FROM {qi(name)} WHERE {plan[name][0]}")
        dst.execute("VACUUM")
        if dst.execute("PRAGMA quick_check").fetchone()[0]!="ok":raise ValueError("scratch integrity")
        if dst.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()!=schema:
            raise ValueError("schema changed")
        if dst.execute("PRAGMA foreign_key_check").fetchall()!=fks:
            raise ValueError("foreign key parity failed")
        for name,(where,order) in plan.items():
            if identity(dst,name,"1",order)!=expected[name]:
                raise ValueError("retained row digest mismatch: "+name)
            if dst.execute(f"SELECT 1 FROM {qi(name)} WHERE {where} LIMIT 1").fetchone():
                raise ValueError("retired rows remain: "+name)
    if c.file_digest(original)!=before:raise ValueError("source changed")
    old,new=Path(original).stat().st_size,Path(scratch).stat().st_size
    return {"source_raw_sha256":before,"raw_before_bytes":old,"scratch_raw_after_bytes":new,
            "potential_raw_bytes_saved":old-new,"retired_direct_rows_by_table":counts,
            "all_retained_tables_digest_verified":len(plan),"unknown_indirect_dependencies":"KEEP",
            "production_changed":False,"remote_deletion_authorized":False,"migration_ready":False}

def main():
    start=time.monotonic()
    with tempfile.TemporaryDirectory(prefix="equity-partition-") as work:
        root=Path(work);original=root/"original.sqlite";scratch=root/"scratch.sqlite"
        selected=g.select([x for x in c.assets(include_delta=True) if x["name"] in (ANCHOR,TARGET)])
        if selected is None or selected["kind"]!="delta" or selected["asset"]["name"]!=TARGET:
            raise ValueError("pinned checkpoint unavailable")
        g.restore_delta(selected,original,lambda item,dest:c.download_exact(item,dest,original),max_bytes=c.disk_capacity(original)["max_working_ledger_bytes"])
        if c.file_digest(original)!=selected["target_sha256"]:raise ValueError("pinned digest mismatch")
        if shutil.disk_usage(root).free<3*original.stat().st_size+2*1024**3:raise ValueError("insufficient scratch headroom")
        proof=measure(original,scratch)
        # Compare actual full archive sizes under identical codec, not cache estimates.
        for label,path in (("before",original),("after",scratch)):
            archive=root/(label+".sqlite.zst")
            c.zstd_archive(path,archive,c.disk_capacity(path)["max_archive_bytes"])
            proof[label+"_compressed_bytes"]=archive.stat().st_size
        proof["potential_compressed_bytes_saved"]=proof["before_compressed_bytes"]-proof["after_compressed_bytes"]
        proof["elapsed_seconds"]=round(time.monotonic()-start,2)
        print("EQUITY_PARTITION_PROOF "+json.dumps(proof,sort_keys=True),flush=True)
if __name__=="__main__":main()
