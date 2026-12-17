"""Real pinned source plus exact Superlab cold proof; no production writes."""
import json,os,shutil,tempfile
from pathlib import Path
from contextlib import closing
import sqlite3
from eaverse import scope_partition as S,checkpoint as c,checkpoint_generation as g
from scripts import equity_partition_proof as P
from urllib.request import Request,urlopen
SOURCE="924c0f4a85f9caae5a9f0b5dd6e5f09e702b56f3747889bb5a1cf7780fb02ad6"
TARGET="state-delta-v2-00000000000000000139-4843d503ba86e7a0dfd838a939f06172768d14ddd0ead5730a483fe101a1c599-"+SOURCE+"-f6049a20dd7ec663893d7da567208a1ff1fffebe5b7456e1ca66bf26e262a260.zip"
def main():
    with tempfile.TemporaryDirectory(prefix="scope-proof-") as tmp:
        root=Path(tmp);raw=root/"original.sqlite";part=root/"partition.sqlite"
        selected=g.select([x for x in c.assets(include_delta=True) if x["name"] in (P.ANCHOR,TARGET)])
        if selected["target_sha256"]!=SOURCE:raise ValueError("source pin")
        g.restore_delta(selected,raw,lambda item,dest:c.download_exact(item,dest,raw),max_bytes=c.disk_capacity(raw)["max_working_ledger_bytes"])
        if shutil.disk_usage(root).free<3*raw.stat().st_size+2*1024**3:raise ValueError("disk")
        # Independent reader on immutable Quant Superlab source commit, not a local assertion.
        from research.portfolio_qualification import eaverse_equity_snapshot as independent
        from research.portfolio_qualification import eaverse_equity_archive_reopen as R
        def api(url):
            with R.request(url,os.getenv("GH_TOKEN")) as f:return json.load(f)
        proof=independent.cold_proof(raw,root,api)
        receipt=S.prepare(raw,part,{**proof,"source_raw_sha256":SOURCE,"scope":["US","BIST"],"generation":139})
        with closing(sqlite3.connect(part)) as db:
            assert S.active_markets(db,["US","BIST","CRYPTO"])==["CRYPTO"]
        print("ATOMIC_SCOPE_PARTITION_PROOF "+json.dumps({**receipt,"production_changed":False,"remote_deletion":False},sort_keys=True),flush=True)
if __name__=="__main__":main()
