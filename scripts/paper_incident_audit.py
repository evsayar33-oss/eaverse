"""Read the latest validated public PAPER panel, never write research state."""
import collections
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

def main():
    repo=os.environ["GITHUB_REPOSITORY"]
    tag="research-state-v1"
    metadata=json.loads(subprocess.check_output(["gh","api",f"repos/{repo}/releases/tags/{tag}"]))
    pattern=re.compile(r"paper-panel-[0-9]{12}-[0-9]{4}-([0-9a-f]{64})\.json")
    items=sorted((x for x in metadata["assets"] if pattern.fullmatch(x["name"])), key=lambda x:x["name"],reverse=True)
    if not items:
        raise ValueError("no panel snapshot")
    item=items[0]
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["gh","release","download",tag,"-R",repo,"--pattern",item["name"],"--dir",tmp],check=True)
        raw=(Path(tmp)/item["name"]).read_bytes()
    if len(raw)>16*1024*1024 or hashlib.sha256(raw).hexdigest()!=pattern.fullmatch(item["name"]).group(1):
        raise ValueError("panel size or checksum mismatch")
    obj=json.loads(raw);native=obj.get("research",{}).get("conditional_paper",{})
    active=[{"sequence":x["sequence"],"asset":x["asset"],"error":x.get("data_error"),"cursor":x.get("cursor"),
             "source":x.get("origin",{}).get("source"),"bars":(x.get("progress") or {}).get("bars",0)}
            for x in obj.get("entries",[]) if x.get("status")=="active" and x.get("data_paused")]
    paused=[{"asset":x["asset"],"engine":x.get("engine"),"id":x.get("id"),"reason":x.get("reason"),
             "observed_bars":x.get("observed_bars"),"source":x.get("source")}
            for x in native.get("records",[]) if x.get("status")=="conditional_paused"]
    print("PANEL_AUDIT "+json.dumps({"published_at":obj.get("published_at"),"run_url":obj.get("run_url"),"active_issues":len(active),
        "conditional_paused":native.get("counts",{}).get("conditional_paused",0),
        "paused_records":len(paused),"paused_reasons":collections.Counter(x["reason"] for x in paused)},ensure_ascii=False))
    for x in active: print("ACTIVE_ISSUE "+json.dumps(x,ensure_ascii=False))
    grouped=collections.Counter((x["asset"],x["engine"],x["reason"],x["observed_bars"],x["source"]) for x in paused)
    for (asset,engine,reason,bars,source),count in sorted(grouped.items(),key=lambda x:str(x[0])):
        print("CONDITIONAL_PAUSE "+json.dumps({"asset":asset,"engine":engine,"reason":reason,"observed_bars":bars,"source":source,"count":count},ensure_ascii=False))

if __name__=="__main__":
    main()
