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
    # Report the latest core PAPER quarantine separately from active holds
    # and historical superseded records; zero active holds is not recovery.
    core_latest={}
    for entry in obj.get("entries",[]):
        asset=entry["asset"]
        if asset not in core_latest or entry["sequence"]>core_latest[asset]["sequence"]:
            core_latest[asset]=entry
    core_paused=[{"asset":x["asset"],"sequence":x["sequence"],"cursor":x.get("cursor"),
                  "error":x.get("data_error"),"recovery":(x.get("result") or {}).get("revision_recovery",{}).get("status")}
                 for x in core_latest.values() if x.get("status")=="paused_integrity"]
    paused=[{"asset":x["asset"],"engine":x.get("engine"),"id":x.get("id"),"reason":x.get("reason"),
             "observed_bars":x.get("observed_bars"),"source":x.get("source")}
            for x in native.get("records",[]) if x.get("status")=="conditional_paused"]
    print("PANEL_AUDIT "+json.dumps({"published_at":obj.get("published_at"),"run_url":obj.get("run_url"),"active_issues":len(active),"core_latest_quarantined":len(core_paused),
        "conditional_paused":native.get("counts",{}).get("conditional_paused",0),
        "paused_records":len(paused),"paused_reasons":collections.Counter(x["reason"] for x in paused)},ensure_ascii=False))
    for x in active: print("ACTIVE_ISSUE "+json.dumps(x,ensure_ascii=False))
    for x in core_paused: print("CORE_QUARANTINE "+json.dumps(x,ensure_ascii=False))
    print("RECOVERY_OUTCOMES "+json.dumps(native.get("recovery_status_counts",{}),ensure_ascii=False))
    print("INCIDENT_OUTCOMES "+json.dumps(native.get("incident_recovery_outcomes",[]),ensure_ascii=False))
    grouped=collections.Counter((x["asset"],x["engine"],x["reason"],x["observed_bars"],x["source"]) for x in paused)
    for (asset,engine,reason,bars,source),count in sorted(grouped.items(),key=lambda x:str(x[0])):
        print("CONDITIONAL_PAUSE "+json.dumps({"asset":asset,"engine":engine,"reason":reason,"observed_bars":bars,"source":source,"count":count},ensure_ascii=False))

    if "--probe" in __import__("sys").argv:
        from concurrent.futures import ThreadPoolExecutor
        from datetime import UTC,datetime
        from eaverse import data,history_sources
        now=datetime.now(UTC)
        def probe(x):
            market_name,symbol=x["asset"].split(":",1)
            market=next(m for m in data.MARKETS if m.name==market_name)
            try:
                bars=history_sources.load(market,symbol,now,minimum=1)
                return {"asset":x["asset"],"status":"VALIDATED","bars":len(bars),"through":str(bars.index[-1].date()),"history_status":bars.attrs.get("history_status")}
            except Exception as exc:
                return {"asset":x["asset"],"status":"WAITING_SOURCE","reason":f"{type(exc).__name__}: {exc}"[:500]}
        with ThreadPoolExecutor(max_workers=4) as pool:
            for result in pool.map(probe,active):
                print("SOURCE_PROBE "+json.dumps(result,ensure_ascii=False),flush=True)

if __name__=="__main__":
    main()

