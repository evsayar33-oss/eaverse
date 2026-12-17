"""Measure a stronger encoding on an immutable real delta, without publication."""
import json,tempfile
from pathlib import Path
from eaverse import checkpoint as c,checkpoint_generation as g,checkpoint_delta_codec as codec
from research.portfolio_qualification import eaverse_delta_reader as independent

ANCHOR="state-00000000000000000133-4843d503ba86e7a0dfd838a939f06172768d14ddd0ead5730a483fe101a1c599.sqlite.zst"
TARGET="state-delta-v2-00000000000000000136-4843d503ba86e7a0dfd838a939f06172768d14ddd0ead5730a483fe101a1c599-b3866937947d2d26632662f92e2b5d4c4da0c17187e93e994f29021713b33327-a6eab2aa2021a63d51fb5901c1d298804418c209c1a5c16e06b7e36d3f0232fb.zip"

def main():
    with tempfile.TemporaryDirectory(prefix="delta-recompression-") as work:
        root=Path(work);workspace=root/"work.sqlite"
        items=[x for x in c.assets(include_delta=True) if x["name"] in (ANCHOR,TARGET)]
        selected=g.select(items)
        if selected is None or selected["kind"]!="delta" or selected["asset"]["name"]!=TARGET:
            raise ValueError("pinned real delta is unavailable")
        bundle=root/"source.zip";anchor=root/"anchor.zst";patch=root/"delta.zst"
        c.download_exact(selected["asset"],bundle,workspace)
        c.download_exact(selected["anchor"],anchor,workspace)
        limit=c.disk_capacity(workspace)["max_working_ledger_bytes"]
        receipt=g.unpack(selected,bundle,patch,limit)
        raw_bound=receipt["target_bytes"]+9*((receipt["target_bytes"]+receipt["block_size"]-1)//receipt["block_size"])+8192
        proof=codec.recompress_smaller(patch,max_raw_bytes=raw_bound)
        updated={**receipt,"delta_bytes":patch.stat().st_size,"delta_sha256":c.file_digest(patch)}
        out=root/"independent.sqlite"
        sha=independent.restore_pair(anchor,patch,out,updated,max_bytes=limit)
        if sha!=selected["target_sha256"] or c.file_digest(out)!=sha:raise ValueError("independent parity")
        print("DELTA_RECOMPRESSION_REAL "+json.dumps({**proof,"target_sha256":sha,
             "generation":selected["generation"],"independent_exact":True,
             "remote_state_changed":False},sort_keys=True),flush=True)
        if proof["status"]!="SELECTED":raise ValueError("no demonstrated five-percent benefit")
if __name__=="__main__":main()
