"""Lossless compact recovery artifact; no live checkpoint overwrite."""
import argparse, hashlib, json, os, shutil, sqlite3, tempfile
from pathlib import Path
from contextlib import closing
from . import checkpoint, storage_codec

def verify_sqlite(path):
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        if db.execute("PRAGMA quick_check").fetchone()[0]!="ok":
            raise ValueError("recovery database integrity")

def pack(source,folder,*,exact=False):
    source=Path(source);folder=Path(folder)
    if folder.exists():raise FileExistsError(folder)
    verify_sqlite(source)
    raw_sha=checkpoint.file_digest(source)
    count,estimated=(0,0) if exact else storage_codec.expansion_estimate(source)
    cap=checkpoint.disk_capacity(source)
    with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
        tmp=Path(tmp);copy=tmp/"canonical.sqlite";src=source;proof=None
        if count and cap["free_bytes"]-cap["reserve_bytes"]>=3*estimated:
            with closing(sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True)) as a,closing(sqlite3.connect(copy)) as b:
                a.backup(b)
            proof=storage_codec.compact(copy,expand=True,vacuum_threshold=0)
            if sum(x["changed"] for x in proof["tables"].values())!=count:
                raise ValueError("recovery codec expansion count mismatch")
            verify_sqlite(copy);src=copy
        candidate=tmp/"research.sqlite.zst"
        checkpoint.zstd_archive(src,candidate,cap["max_archive_bytes"])
        if checkpoint.file_digest(source)!=raw_sha:
            raise ValueError("recovery original database changed")
        receipt={"schema":"EAVERSE.recovery.v1","original_sha256":raw_sha,
                 "original_bytes":source.stat().st_size,"decoded_sha256":checkpoint.file_digest(src),
                 "decoded_bytes":src.stat().st_size,"archive_sha256":checkpoint.file_digest(candidate),
                 "archive_bytes":candidate.stat().st_size,"representation":"canonical_text" if proof else "exact_sqlite",
                 "logical_codec_proof":proof,"research_only":True,"trade_authorized":False}
        folder.mkdir(parents=True)
        try:
            os.replace(candidate,folder/"research.sqlite.zst")
            (folder/"receipt.json").write_text(json.dumps(receipt,sort_keys=True)+"\n")
        except BaseException:
            shutil.rmtree(folder);raise
    print("RECOVERY_STORAGE "+json.dumps(receipt,sort_keys=True),flush=True)
    return receipt

def restore(folder,target):
    folder=Path(folder);target=Path(target)
    if target.exists() or target.is_symlink():raise FileExistsError(target)
    r=json.loads((folder/"receipt.json").read_text())
    a=folder/"research.sqlite.zst"
    if (r.get("schema")!="EAVERSE.recovery.v1" or r.get("research_only") is not True
            or r.get("trade_authorized") is not False or r["representation"] not in ("canonical_text","exact_sqlite")
            or a.stat().st_size!=r["archive_bytes"] or checkpoint.file_digest(a)!=r["archive_sha256"]):
        raise ValueError("recovery archive identity")
    if type(r["decoded_bytes"]) is not int or not 0<r["decoded_bytes"]<=checkpoint.disk_capacity(a)["max_working_ledger_bytes"]:
        raise ValueError("recovery capacity")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        dest=Path(tmp)/"restored.sqlite"
        with checkpoint.checkpoint_stream(a) as src,dest.open("xb") as out:
            while chunk:=src.read(1024*1024):
                if out.tell()+len(chunk)>r["decoded_bytes"]:raise ValueError("recovery size")
                out.write(chunk)
        if dest.stat().st_size!=r["decoded_bytes"] or checkpoint.file_digest(dest)!=r["decoded_sha256"]:
            raise ValueError("recovery decoded identity")
        verify_sqlite(dest)
        proof=r.get("logical_codec_proof")
        if r["representation"]=="canonical_text":
            if not isinstance(proof,dict) or not proof.get("expanded"):raise ValueError("recovery proof")
            with closing(sqlite3.connect(dest.resolve().as_uri()+"?mode=ro",uri=True)) as db:
                for table,column,keys in storage_codec.TARGETS:
                    if table in proof["tables"]:
                        p=proof["tables"][table]
                        if storage_codec.digest(db,table,column,keys)!=(p["rows"],p["sha256"]):
                            raise ValueError("recovery logical payload")
        elif r["original_sha256"]!=r["decoded_sha256"] or r["original_bytes"]!=r["decoded_bytes"]:
            raise ValueError("recovery original identity")
        os.link(dest,target)
    return r

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("action",choices=("pack","restore"))
    p.add_argument("--db",type=Path,required=True);p.add_argument("--folder",type=Path,required=True)
    p.add_argument("--exact",action="store_true",help="skip canonical expansion; verify exact SQLite bytes")
    a=p.parse_args()
    if a.action=="pack":pack(a.db,a.folder,exact=a.exact)
    else:restore(a.folder,a.db)
