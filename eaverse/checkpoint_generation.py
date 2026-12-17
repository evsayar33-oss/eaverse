"""Strict selection of the latest immutable checkpoint generation.
Full archives remain readable; a newer corrupt/missing delta never becomes an older full.
"""
from pathlib import Path
import hashlib,json,re,shutil,tempfile,zipfile
from . import checkpoint_delta_reader as reader
from . import checkpoint_multipart_protocol as multi

GIB=1024**3
FULL=re.compile(r"state-(\d{20})-([a-f0-9]{64})\.sqlite\.(gz|zst)")
DELTA=re.compile(r"state-delta-v2-(\d{20})-([a-f0-9]{64})-([a-f0-9]{64})-([a-f0-9]{64})\.zip")
SCHEMA="EAVERSE.checkpoint.generation.v2"

def file_sha(p):
    with Path(p).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def select(items):
    found={}
    for x in items:
        if x.get("state","uploaded")!="uploaded":continue
        name=x["name"];m=FULL.fullmatch(name) or DELTA.fullmatch(name) or multi.MANIFEST.fullmatch(name)
        if not m:
            if name.startswith(("state-delta-v2-","state-multipart-v1-")):raise ValueError("invalid generation asset")
            continue
        if type(x.get("size")) is not int or not 0<x["size"]<2*GIB:raise ValueError("generation asset size")
        g=int(m.group(1))
        if g in found:raise ValueError("ambiguous checkpoint generation")
        found[g]=x
    if not found:return None
    g=max(found);asset=found[g];name=asset["name"];m=DELTA.fullmatch(name)
    if mm:=multi.MANIFEST.fullmatch(name):
        if asset["size"]>multi.MAX_MANIFEST:raise ValueError("multipart manifest size")
        return {"generation":g,"kind":"multipart","asset":asset,"sha256":mm.group(3),"target_sha256":mm.group(2),"parts":[x for x in items if multi.PART.fullmatch(x["name"])]}
    if not m:return {"generation":g,"kind":"full","asset":asset,"sha256":FULL.fullmatch(name).group(2)}
    anchors=[a for n,a in found.items() if n<g and FULL.fullmatch(a["name"]) and FULL.fullmatch(a["name"]).group(2)==m.group(2)]
    if len(anchors)!=1 or not anchors[0]["name"].endswith(".zst"):raise ValueError("delta anchor missing or ambiguous")
    if g-int(FULL.fullmatch(anchors[0]["name"]).group(1))>7:raise ValueError("delta anchor generation bound")
    return {"generation":g,"kind":"delta","asset":asset,"sha256":m.group(4),"anchor":anchors[0],"target_sha256":m.group(3)}

def unpack(selection,bundle,delta,max_bytes):
    a=selection["asset"];pin=DELTA.fullmatch(a["name"])
    if not pin or bundle.stat().st_size!=a["size"] or file_sha(bundle)!=selection["sha256"] or selection["sha256"]!=pin.group(4):raise ValueError("delta bundle identity")
    anchor=selection["anchor"]
    with zipfile.ZipFile(bundle) as z:
        if z.namelist()!=["manifest.json","delta.zst"] or any(x.compress_type!=zipfile.ZIP_STORED or x.compress_size!=x.file_size for x in z.infolist()):raise ValueError("delta bundle entries")
        if not 0<z.getinfo("manifest.json").file_size<=16384:raise ValueError("delta manifest size")
        def unique(pairs):
            obj={}
            for k,v in pairs:
                if k in obj:raise ValueError("duplicate delta manifest key")
                obj[k]=v
            return obj
        m=json.loads(z.read("manifest.json"),object_pairs_hook=unique)
        if set(m)!={"schema","generation","anchor","receipt"} or m["schema"]!=SCHEMA or m["generation"]!=selection["generation"]:raise ValueError("delta generation manifest")
        if m["anchor"]!={"name":anchor["name"],"bytes":anchor["size"]}:raise ValueError("delta generation anchor")
        r=m["receipt"];reader.validate(r,max_bytes)
        if r["base_archive_sha256"]!=pin.group(2) or r["base_archive_bytes"]!=anchor["size"] or r["target_sha256"]!=pin.group(3):raise ValueError("delta generation pins")
        if z.getinfo("delta.zst").file_size!=r["delta_bytes"]:raise ValueError("delta member size")
        disk=shutil.disk_usage(delta.parent)
        if r["delta_bytes"]+r["base_bytes"]+r["target_bytes"]>max(0,disk.free-max(GIB,disk.total//10)):raise ValueError("delta extraction disk")
        with z.open("delta.zst") as src,delta.open("xb") as out:shutil.copyfileobj(src,out,1024*1024)
        if file_sha(delta)!=r["delta_sha256"]:raise ValueError("delta member digest")
    return r

def restore_delta(selection,out,download,*,max_bytes):
    out=Path(out)
    if out.exists():raise FileExistsError(out)
    if selection["kind"]!="delta":raise ValueError("not a delta generation")
    with tempfile.TemporaryDirectory(prefix="generation-restore-",dir=out.parent) as tmp:
        tmp=Path(tmp);a=selection["anchor"];bundle=tmp/"bundle.zip";anchor=tmp/"anchor.zst";patch=tmp/"delta.zst"
        download(selection["asset"],bundle)
        download(a,anchor)
        r=unpack(selection,bundle,patch,max_bytes)
        # Exact byte reconstruction and SQLite check use the existing independent reader.
        sha=reader.restore_pair(anchor,patch,out,r,max_bytes=max_bytes)
        if sha!=selection["target_sha256"]:raise ValueError("delta restored generation mismatch")
        return sha

def pack(root,generation,anchor,receipt,delta):
    root,delta=Path(root),Path(delta)
    a=FULL.fullmatch(anchor["name"])
    if not a or not 1<=generation-int(a.group(1))<=7 or not anchor["name"].endswith(".zst"):raise ValueError("delta anchor generation")
    # The release asset limit applies to compressed files, not raw SQLite.
    # Preserve the existing writer's maximum indexed block count.
    from . import checkpoint_delta as writer
    bs=receipt.get("block_size")
    if type(bs) is not int or bs not in writer.BLOCK_SIZES:
        raise ValueError("delta block size")
    reader.validate(receipt,writer.MAX_BLOCKS*bs)
    if receipt["base_archive_sha256"]!=a.group(2) or receipt["base_archive_bytes"]!=anchor["size"] or delta.stat().st_size!=receipt["delta_bytes"] or file_sha(delta)!=receipt["delta_sha256"]:raise ValueError("delta publication pins")
    manifest={"schema":SCHEMA,"generation":generation,"anchor":{"name":anchor["name"],"bytes":anchor["size"]},"receipt":receipt}
    raw=json.dumps(manifest,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
    if len(raw)>16384:raise ValueError("delta manifest size")
    p=root/"candidate.zip"
    with zipfile.ZipFile(p,"x",compression=zipfile.ZIP_STORED) as z:
        z.writestr("manifest.json",raw);z.write(delta,"delta.zst")
    if p.stat().st_size>=2*GIB:raise ValueError("delta release size")
    return p.rename(root/f"state-delta-v2-{generation:020}-{a.group(2)}-{receipt['target_sha256']}-{file_sha(p)}.zip")

def rotation(items,protected=()):
    """Retain the latest three generations, their full anchors and pilot pins.
    Rotate redundant checkpoint snapshots only, never historical archives.
    """
    full=[x for x in items if FULL.fullmatch(x["name"])]
    deltas=[x for x in items if DELTA.fullmatch(x["name"])]
    ordered=sorted(full+deltas,key=lambda x:int((FULL.fullmatch(x["name"]) or DELTA.fullmatch(x["name"])).group(1)),reverse=True)
    retained=ordered[:3]
    pins=set(protected)|{DELTA.fullmatch(x["name"]).group(2) for x in retained if DELTA.fullmatch(x["name"])}
    if full:pins.add(FULL.fullmatch(max(full,key=lambda x:x["name"])["name"]).group(2))
    names={x["name"] for x in retained}
    return [x for x in deltas if x["name"] not in names]+[x for x in full if x["name"] not in names and FULL.fullmatch(x["name"]).group(2) not in pins]
