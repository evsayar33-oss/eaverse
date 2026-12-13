"""Manifest-last multipart checkpoint protocol; immutable content-addressed parts.
The generation manifest is the commit point. Orphan parts are not generations.
"""
import json,re,tempfile
from pathlib import Path
from . import checkpoint_multipart as multipart

MANIFEST=re.compile(r"state-multipart-v1-(\d{20})-([a-f0-9]{64})-([a-f0-9]{64})\.json")
PART=re.compile(r"state-part-v1-([a-f0-9]{64})\.gz")
MAX_MANIFEST=32*1024**2

def part_name(row):
    return "state-part-v1-"+row["sha256"]+".gz"

def load_manifest(selected,path,max_bytes):
    path=Path(path);a=selected["asset"];m=MANIFEST.fullmatch(a["name"])
    if not m or not 0<a["size"]<=MAX_MANIFEST or path.stat().st_size!=a["size"] or multipart.file_sha(path)!=m.group(3):
        raise ValueError("multipart generation manifest identity")
    def unique(pairs):
        obj={}
        for k,v in pairs:
            if k in obj:raise ValueError("duplicate multipart manifest key")
            obj[k]=v
        return obj
    data=multipart.validate(json.loads(path.read_bytes(),object_pairs_hook=unique),max_bytes)
    if data["sha256"]!=m.group(2) or selected["sha256"]!=m.group(3):
        raise ValueError("multipart generation target identity")
    return data

def resolve_parts(data,items):
    inventory={}
    for x in items:
        if not PART.fullmatch(x["name"]) or x.get("state","uploaded")!="uploaded":continue
        if x["name"] in inventory:raise ValueError("ambiguous multipart part")
        inventory[x["name"]]=x
    result={}
    for row in data["parts"]:
        name=part_name(row);item=inventory.get(name)
        if item is None or item.get("size")!=row["bytes"] or (item.get("digest") and item["digest"]!="sha256:"+row["sha256"]):
            raise ValueError("missing or inconsistent multipart part")
        result[name]=item
    return result

def restore_generation(selected,out,download,*,max_bytes):
    out=Path(out)
    if selected["kind"]!="multipart":raise ValueError("not multipart")
    if out.exists():raise FileExistsError(out)
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix="multipart-generation-") as tmp:
        path=Path(tmp)/"manifest.json";download(selected["asset"],path)
        data=load_manifest(selected,path,max_bytes)
        pins=resolve_parts(data,selected["parts"])
        return multipart.restore(data,out,lambda row,dest:download(pins[part_name(row)],dest),max_bytes=max_bytes)
