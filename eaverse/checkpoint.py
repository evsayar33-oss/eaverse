"""Keep durable SQLite state outside the Git history using release assets."""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
import gzip
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

from .delivery import gh


TAG = "research-state-v1"
NAME = re.compile(r"state-([0-9]{20})-([0-9a-f]{64})\.sqlite\.(gz|zst)")
GIB = 1024 ** 3
# GitHub release assets must be strictly smaller than 2 GiB.
RELEASE_ASSET_LIMIT = 2 * GIB


def disk_capacity(path: Path, *, current_bytes=None):
    """Measure physical workspace capacity, not a fixed database-size quota.

    SQLite VACUUM may require twice the database size in additional free
    disk; reserve three copies in total plus at least 1 GiB or 10% of the
    volume for the installed tools, downloads and other runner work.
    """
    path=Path(path)
    parent=path.parent
    while not parent.exists():
        parent=parent.parent
    usage=shutil.disk_usage(parent)
    existing=(path.stat().st_size if path.is_file() else 0) if current_bytes is None else current_bytes
    reserve=max(GIB,usage.total//10)
    remaining=max(0,usage.free-reserve)
    return dict(total_bytes=usage.total,free_bytes=usage.free,reserve_bytes=reserve,
                ledger_bytes=existing,max_working_ledger_bytes=max(0,(usage.free+existing-reserve)//3),
                max_archive_bytes=min(RELEASE_ASSET_LIMIT-1,remaining))


class BoundedArchive:
    """Stop compressed output before device reserve / release limit is crossed."""
    def __init__(self, stream, limit):
        self.stream,self.limit=stream,limit
    def write(self, data):
        if self.stream.tell()+len(data)>self.limit:
            raise OSError("compressed checkpoint exceeds measured disk or GitHub asset capacity")
        return self.stream.write(data)
    def tell(self):
        return self.stream.tell()
    def flush(self):
        return self.stream.flush()


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def repository():
    return os.environ["GITHUB_REPOSITORY"]


def release():
    endpoint = f"repos/{repository()}/releases/tags/{TAG}"
    for attempt in range(4):
        try:
            return json.loads(gh("api", endpoint, "-H", "Cache-Control: no-cache"))
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            error = getattr(exc, "stderr", "") or ""
            if "(HTTP 404)" in error or attempt == 3:
                raise
            time.sleep(2 ** attempt)


def assets(*,include_delta=False):
    # The tagged release response already includes its uploaded assets.
    return sorted((item for item in release()["assets"] if item.get("state","uploaded")=="uploaded"
                   and (NAME.fullmatch(item["name"]) or (include_delta and item["name"].startswith(("state-delta-v2-","state-multipart-v1-","state-part-v1-"))))),
                  key=lambda item:item["name"],reverse=True)


def init_release():
    gh("release", "create", TAG, "-R", repository(), "--target", os.environ["GITHUB_SHA"],
       "--title", "Research state", "--notes",
       "Rotating SQLite checkpoints. Contains simulated results and public market identifiers only.", "--latest=false")


def restore(path):
    # The bootstrap variable is enabled only for the explicit first run. A missing
    # established checkpoint stops the job instead of discarding the audit ledger.
    bootstrap = os.getenv("EAVERSE_BOOTSTRAP") == "true"
    try:
        items = assets(include_delta=True)
    except subprocess.CalledProcessError as exc:
        if not bootstrap or "(HTTP 404)" not in getattr(exc, "stderr", ""):
            raise
        init_release()
        items = assets(include_delta=True)
    if not items:
        if not bootstrap:
            raise RuntimeError("research checkpoint is missing; restore it before running discovery")
        return
    if path.exists():
        raise FileExistsError(path)
    from . import checkpoint_generation as generation
    selected=generation.select(items)
    newest=selected["asset"]["name"]
    path.parent.mkdir(parents=True,exist_ok=True)
    if selected["kind"]=="multipart":
        capacity=disk_capacity(path)
        generation.multi.restore_generation(selected,path,lambda item,dest:download_exact(item,dest,path),
                                            max_bytes=capacity["max_working_ledger_bytes"])
        print("CHECKPOINT_MULTIPART_RESTORE "+json.dumps({"generation":selected["generation"],"target_sha256":selected["target_sha256"]}),flush=True)
        return
    if selected["kind"]=="delta":
        capacity=disk_capacity(path)
        generation.restore_delta(selected,path,lambda item,dest:download_exact(item,dest,path),
                                 max_bytes=capacity["max_working_ledger_bytes"])
        print("CHECKPOINT_DELTA_RESTORE "+json.dumps({"generation":selected["generation"],"target_sha256":selected["target_sha256"]},sort_keys=True),flush=True)
        return
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        archive = Path(temp) / newest
        before=disk_capacity(path)
        if selected["asset"].get("size",0)>before["max_archive_bytes"]:
            raise OSError("checkpoint archive exceeds measured available disk or GitHub asset capacity")
        gh("release", "download", TAG, "-R", repository(), "--pattern", newest, "--dir", temp)
        expected = NAME.fullmatch(newest).group(2)
        if archive.stat().st_size >= RELEASE_ASSET_LIMIT or file_digest(archive) != expected:
            raise ValueError("checkpoint size or hash mismatch")
        capacity=disk_capacity(path)
        print("CHECKPOINT_CAPACITY "+json.dumps(capacity,sort_keys=True),flush=True)
        db_path = Path(temp) / "restored.sqlite"
        with checkpoint_stream(archive) as compressed, db_path.open("wb") as out:
            while block := compressed.read(1024 * 1024):
                if out.tell() + len(block) > capacity["max_working_ledger_bytes"]:
                    raise ValueError("checkpoint exceeds measured safe working capacity")
                out.write(block)
        with sqlite3.connect(db_path) as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("SQLite checkpoint is corrupt")
        db_path.replace(path)


def gzip_archive(source,target,limit):
    try:
        with source.open("rb") as src,target.open("wb") as raw:
            bounded=BoundedArchive(raw,limit)
            with gzip.GzipFile(fileobj=bounded,mode="wb",mtime=0,filename="") as out:
                shutil.copyfileobj(src,out)
    except BaseException:
        target.unlink(missing_ok=True)
        raise


@contextmanager
def checkpoint_stream(path):
    """Both historic gzip and bounded-window zstd checkpoints are readable."""
    path=Path(path)
    if path.suffix=='.gz':
        with gzip.open(path,'rb') as stream:yield stream
        return
    if path.suffix!='.zst':raise ValueError('unsupported checkpoint format')
    with subprocess.Popen(['zstd','-q','-d','-c','--long=27',str(path)],stdout=subprocess.PIPE) as proc:
        try:
            yield proc.stdout
            if proc.wait()!=0:raise ValueError('checkpoint zstd decode failed')
        finally:
            if proc.poll() is None:proc.terminate();proc.wait()


def zstd_archive(source,target,limit):
    """Use a bounded two-thread compressor and prove the exact decoded bytes.

    This is another lossless transfer encoding, not an altered ledger.
    No archive is eligible for publication before the decoded digest matches.
    """
    try:
        with target.open('xb') as raw,subprocess.Popen(
                ['zstd','-q','-5','--long=27','-T2','-c',str(source)],stdout=subprocess.PIPE) as proc:
            bound=BoundedArchive(raw,limit)
            try:
                while chunk:=proc.stdout.read(1024*1024):bound.write(chunk)
                if proc.wait()!=0:raise OSError('zstd compression failed')
            finally:
                if proc.poll() is None:proc.terminate();proc.wait()
        h=hashlib.sha256();size=0
        with checkpoint_stream(target) as stream:
            while block:=stream.read(1024*1024):
                size+=len(block)
                if size>source.stat().st_size:raise ValueError('checkpoint roundtrip size mismatch')
                h.update(block)
        if size!=source.stat().st_size or h.hexdigest()!=file_digest(source):
            raise ValueError('checkpoint roundtrip bytes mismatch')
    except BaseException:
        target.unlink(missing_ok=True);raise


def smallest_archive(path,temp,*,allow_zstd=False):
    """Keep packed working ledger, but measure both safe transfer encodings.

    Per-record compression can reduce SQLite allocation yet weaken outer gzip
    cross-record compression. Export a verified legacy TEXT copy if there is
    enough actual scratch for the copy and VACUUM. Never alter the working DB.
    The chosen archive retains the exact same logical rows and release format.
    """
    from . import storage_codec
    temp=Path(temp)
    packed=temp/"state-packed"
    canonical=temp/"state-canonical"
    copy=temp/"canonical.sqlite"
    error=None
    from .checkpoint_candidates import ArchiveCandidates
    pool=ArchiveCandidates()
    sizes=pool.sizes
    def candidate(label,src,dst,encoder):
        pool.add(label,src,dst,encoder,disk_capacity(path)['max_archive_bytes'])
    def optional_zstd(label,src):
        if not allow_zstd or not shutil.which('zstd'):return
        try:
            candidate(label+'-zstd',src,temp/(label+'.sqlite.zst'),zstd_archive)
        except (OSError,ValueError) as exc:
            print(f'::warning::Verified zstd candidate unavailable ({label}): {type(exc).__name__}',flush=True)
    try:
        candidate("packed",path,packed,gzip_archive)
    except OSError as exc:
        error=exc
    optional_zstd("packed",path)
    try:
        count,estimated=storage_codec.expansion_estimate(path)
        capacity=disk_capacity(path)
        # One expanded copy plus SQLite's two additional VACUUM copies.
        if count and capacity["free_bytes"]-capacity["reserve_bytes"]>=3*estimated:
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as src,closing(sqlite3.connect(copy)) as dst:
                src.backup(dst)
            proof=storage_codec.compact(copy,expand=True,vacuum_threshold=0)
            if sum(v["changed"] for v in proof["tables"].values())!=count:
                raise ValueError("canonical archive expansion count mismatch")
            try:
                candidate("canonical",copy,canonical,gzip_archive)
            finally:
                optional_zstd("canonical",copy)
        elif count:
            print("::notice::Canonical archive comparison skipped: insufficient measured scratch capacity",flush=True)
    except (OSError,ValueError,sqlite3.Error) as exc:
        print(f"::warning::Canonical archive unavailable; retaining verified packed candidate: {type(exc).__name__}",flush=True)
        error=error or exc
    finally:
        copy.unlink(missing_ok=True)
    if not sizes:
        raise RuntimeError("no checkpoint archive fits measured capacity") from error
    selected=pool.best_label
    result=pool.best
    print("CHECKPOINT_ARCHIVE "+json.dumps(dict(candidates_bytes=sizes,selected=selected,
                    archive_bytes=sizes[selected],
                    max_completed_candidate_bytes=pool.max_completed_candidate_bytes,
                    retained_candidate_bytes=sizes[selected]),sort_keys=True),flush=True)
    return result

def preferred_archive(path,temp,items,generation,*,allow_zstd=False):
    """Measured fast path for recurring zstd winner; full search is fallback.

    Only selects an exact verified full checkpoint. Every eighth generation
    remeasures all encoders; a >25% size jump or missing headroom remeasures
    immediately. No change to release format, evidence or restore priority.
    """
    if (not allow_zstd or not shutil.which("zstd") or not items or generation%8==0
        or not items[0]["name"].endswith(".sqlite.zst")
        or type(items[0].get("size")) is not int or items[0]["size"]<=0):
        return None
    from . import storage_codec
    temp=Path(temp);copy=temp/"fast-canonical.sqlite";target=temp/"fast.sqlite.zst"
    try:
        count,estimated=storage_codec.expansion_estimate(path)
        capacity=disk_capacity(path)
        source=path
        if count:
            if capacity["free_bytes"]-capacity["reserve_bytes"]<3*estimated:
                return None
            with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True)) as src,closing(sqlite3.connect(copy)) as dst:
                src.backup(dst)
            proof=storage_codec.compact(copy,expand=True,vacuum_threshold=0)
            if sum(v["changed"] for v in proof["tables"].values())!=count:
                raise ValueError("fast canonical expansion count mismatch")
            source=copy
        zstd_archive(source,target,disk_capacity(path)["max_archive_bytes"])
        if target.stat().st_size*4>items[0]["size"]*5:
            target.unlink()
            return None
        print("CHECKPOINT_ARCHIVE "+json.dumps(dict(candidates_bytes={"canonical-zstd" if count else "packed-zstd":target.stat().st_size},
              selected="canonical-zstd" if count else "packed-zstd",archive_bytes=target.stat().st_size,
              mode="MEASURED_FAST_PATH",previous_archive_bytes=items[0]["size"],
              remeasure_generation_interval=8),sort_keys=True),flush=True)
        return target
    except (OSError,ValueError,sqlite3.Error) as exc:
        target.unlink(missing_ok=True)
        print(f"::notice::Checkpoint fast path unavailable: {type(exc).__name__}",flush=True)
        return None
    finally:
        copy.unlink(missing_ok=True)


def download_exact(item,dest,workspace):
    """Use a private scratch path and exact release asset name; no stale fallback."""
    dest=Path(dest);size=item["size"]
    if size>disk_capacity(workspace)["max_archive_bytes"]:raise OSError("checkpoint download disk capacity")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        gh("release","download",TAG,"-R",repository(),"--pattern",item["name"],"--dir",tmp)
        p=Path(tmp)/item["name"]
        if p.stat().st_size!=size:raise ValueError("checkpoint remote size mismatch")
        if dest.exists():raise FileExistsError(dest)
        p.replace(dest)


def verify_published_checkpoint(selected, local, sha, workspace, scratch):
    """Prove the new remote generation before retiring redundant snapshots.

    Metadata digest plus exact size is sufficient for full archives. Missing
    digest requires bounded independent readback; deltas always use readback.
    """
    item=selected["asset"]
    if selected["sha256"]!=sha or item["size"]!=local.stat().st_size:
        raise ValueError("published checkpoint identity mismatch")
    digest=item.get("digest")
    if digest and digest!=f"sha256:{sha}":
        raise ValueError("uploaded checkpoint digest mismatch")
    if selected["kind"]=="delta" or not digest:
        readback=Path(scratch)/"remote-checkpoint.readback"
        download_exact(item,readback,workspace)
        if file_digest(readback)!=sha:
            raise ValueError("published checkpoint readback mismatch")
        readback.unlink()


def delta_raw_budget(capacity, anchor_bytes, full_bytes, *, block_size=4096):
    """Separate raw SQLite capacity from the compressed Release asset limit.

    Four simultaneous raw copies are budgeted conservatively. The existing
    writer index bound is unchanged; compressed files remain below 2 GiB.
    """
    from . import checkpoint_delta as writer
    available = capacity["free_bytes"]-capacity["reserve_bytes"]-anchor_bytes-2*full_bytes
    return max(0,min(writer.MAX_BLOCKS*block_size,available//4))


def delta_candidate(full_archive,anchor,generation,temp,workspace):
    """Optional one-hop delta; exact verified full archive remains fallback.
    No delta is used when cost, measured disk or compression is unfavorable.
    """
    from . import checkpoint_generation as protocol,checkpoint_delta as writer,checkpoint_delta_reader as reader
    if not anchor or not anchor["name"].endswith(".zst") or full_archive.suffix!=".zst":return None
    if not 1<=generation-int(NAME.fullmatch(anchor["name"]).group(1))<=7:return None
    if not shutil.which("zstd"):return None
    try:
        mem=int(next(x.split()[1] for x in Path("/proc/meminfo").read_text().splitlines() if x.startswith("MemAvailable:")))*1024
    except (OSError,ValueError,StopIteration):return None
    if mem<2*GIB:return None
    temp=Path(temp);root=temp/"delta-work";root.mkdir()
    cap=disk_capacity(workspace)
    limit=delta_raw_budget(cap,anchor["size"],full_archive.stat().st_size)
    if limit<=0:return None
    try:
        base_archive=root/"anchor.zst";download_exact(anchor,base_archive,workspace)
        if file_digest(base_archive)!=NAME.fullmatch(anchor["name"]).group(2):raise ValueError("delta anchor digest")
        base=root/"base.sqlite";target=root/"target.sqlite"
        for a,out in ((base_archive,base),(full_archive,target)):
            with checkpoint_stream(a) as src,out.open("xb") as dst:
                while data:=src.read(1024*1024):
                    if dst.tell()+len(data)>limit:raise OSError("delta raw capacity")
                    dst.write(data)
        patch=root/"patch.zst";max_delta=min(limit,RELEASE_ASSET_LIMIT-1,full_archive.stat().st_size*3//5)
        if max_delta<=0:return None
        row=writer.build(base,target,patch,max_bytes=max_delta,codec="zstd")
        # A stronger compression level can save physical Release bytes without
        # altering a single delta operation or creating a second remote asset.
        from . import checkpoint_delta_codec as stream_codec
        raw_bound=row["target_bytes"]+9*((row["target_bytes"]+4095)//4096)+8192
        if disk_capacity(workspace)["max_archive_bytes"]>=patch.stat().st_size:
            proof=stream_codec.recompress_smaller(patch,max_raw_bytes=raw_bound)
            row["delta_bytes"]=patch.stat().st_size
            print("CHECKPOINT_DELTA_RECOMPRESSION "+json.dumps(proof,sort_keys=True),flush=True)
        r={k:row[k] for k in ("block_size","base_bytes","base_sha256","target_bytes","target_sha256","delta_bytes")}
        r.update(schema=reader.SCHEMA,base_archive_bytes=anchor["size"],base_archive_sha256=file_digest(base_archive),delta_sha256=file_digest(patch))
        bundle=protocol.pack(root,generation,anchor,r,patch)
        if bundle.stat().st_size*5>full_archive.stat().st_size*3:return None
        base.unlink();target.unlink();patch.unlink()
        selected=protocol.select([anchor,{"name":bundle.name,"size":bundle.stat().st_size}])
        if protocol.unpack(selected,bundle,patch,limit)!=r:raise ValueError("delta bundle receipt")
        restored=root/"restored.sqlite"
        if reader.restore_pair(base_archive,patch,restored,r,max_bytes=limit)!=r["target_sha256"]:raise ValueError("delta exact restore")
        print("CHECKPOINT_DELTA_CANDIDATE "+json.dumps({"generation":generation,"bundle_bytes":bundle.stat().st_size,
              "full_bytes":full_archive.stat().st_size,"target_sha256":r["target_sha256"]},sort_keys=True),flush=True)
        return bundle.rename(temp/bundle.name)
    except (OSError,ValueError,sqlite3.Error,subprocess.SubprocessError) as exc:
        print("::notice::Delta candidate unavailable; exact full checkpoint retained: "+type(exc).__name__,flush=True)
        return None
    finally:
        shutil.rmtree(root)


def generation_pin(selected):
    if selected is None:return None
    a=selected["asset"]
    return selected["generation"],a["name"],a["size"],selected["sha256"]


def publish_multipart(path,current,generation,temp):
    """Publish immutable parts before manifest, checking each remote byte hash.
    Only called by the explicit compatibility-gated fallback. No old remote
    generation or part is deleted here; incomplete uploads remain uncommitted.
    """
    from . import checkpoint_generation as protocol,checkpoint_multipart as multipart
    multi=protocol.multi
    root=Path(temp)/"multipart";data=multipart.write(path,root)
    manifest=root/"manifest.json"
    manifest_sha=file_digest(manifest)
    if manifest.stat().st_size>multi.MAX_MANIFEST:raise ValueError("multipart manifest size")
    # Use one complete inventory from the same authoritative release.
    def inventory():
        items=assets(include_delta=True)
        if generation_pin(protocol.select(items))!=generation_pin(current):
            raise ValueError("checkpoint generation changed before multipart publication")
        names={}
        for item in items:
            if item["name"] in names:raise ValueError("duplicate checkpoint asset")
            names[item["name"]]=item
        return names
    names=inventory()
    with tempfile.TemporaryDirectory(dir=temp,prefix="multipart-publish-") as scratch:
        scratch=Path(scratch)
        for row in data["parts"]:
            name=multi.part_name(row);local=root/row["name"]
            if name not in names:
                staged=scratch/name
                os.link(local,staged)
                try:
                    gh("release","upload",TAG,str(staged),"-R",repository())
                except (subprocess.CalledProcessError,subprocess.TimeoutExpired):
                    # An ambiguous write is never blindly repeated.
                    pass
                finally:staged.unlink()
                names=inventory()
            item=names.get(name)
            if not item or item.get("size")!=row["bytes"] or (item.get("digest") and item["digest"]!="sha256:"+row["sha256"]):
                raise ValueError("multipart part publication identity")
            # Verify every remote part before committing the manifest.
            readback=scratch/"readback.gz"
            download_exact(item,readback,path)
            if file_digest(readback)!=row["sha256"]:raise ValueError("multipart part readback mismatch")
            readback.unlink()
        multi.resolve_parts(data,list(inventory().values()))
        name=f"state-multipart-v1-{generation:020}-{data['sha256']}-{manifest_sha}.json"
        staged=manifest.rename(root/name)
        try:
            gh("release","upload",TAG,str(staged),"-R",repository())
        except (subprocess.CalledProcessError,subprocess.TimeoutExpired):
            pass
        selected=protocol.select(assets(include_delta=True))
        if selected["kind"]!="multipart" or selected["asset"]["name"]!=name:
            raise ValueError("multipart manifest publication unconfirmed")
        remote=scratch/"manifest.json";download_exact(selected["asset"],remote,path)
        proven=multi.load_manifest(selected,remote,path.stat().st_size)
        if proven!=data:raise ValueError("multipart published manifest mismatch")
        multi.resolve_parts(proven,selected["parts"])
    print("CHECKPOINT_MULTIPART_PUBLISHED "+json.dumps({"generation":generation,"raw_bytes":data["bytes"],"parts":len(data["parts"]),"target_sha256":data["sha256"]}),flush=True)


def save(path,*,allow_zstd=False,allow_delta=False,allow_multipart=False):
    if not path.is_file():
        raise ValueError("checkpoint missing")
    # Reclaim capacity before uploading within physical storage limits. The codec
    # proves the byte-exact logical payloads and keeps frozen executors intact.
    from . import storage_codec
    capacity=disk_capacity(path)
    # Publication of already observed evidence takes priority over optional
    # compaction under severe disk pressure. Never discard an observed row.
    if capacity["ledger_bytes"]<=capacity["max_working_ledger_bytes"]:
        proof=storage_codec.compact(path)
        print("CHECKPOINT_STORAGE "+json.dumps(proof,sort_keys=True),flush=True)
    else:
        print("::warning::CHECKPOINT_STORAGE pressure; preserve existing ledger without optional VACUUM",flush=True)
    capacity=disk_capacity(path)
    print("CHECKPOINT_CAPACITY "+json.dumps(capacity,sort_keys=True),flush=True)
    items = assets(include_delta=True)
    from . import checkpoint_generation as protocol
    current=protocol.select(items)
    generation=current["generation"]+1 if current else 1
    full_items=sorted((x for x in items if NAME.fullmatch(x["name"])),key=lambda x:x["name"],reverse=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        archive=preferred_archive(path,Path(temp),full_items,generation,allow_zstd=allow_zstd)
        if archive is None:
            try:
                archive = smallest_archive(path,Path(temp),allow_zstd=allow_zstd)
            except RuntimeError as exc:
                if not allow_multipart or str(exc)!="no checkpoint archive fits measured capacity" or not isinstance(exc.__cause__,OSError):
                    raise
                publish_multipart(path,current,generation,Path(temp))
                return
        sha = file_digest(archive)
        if current and current["kind"]=="full" and current["sha256"]==sha:return
        suffix="zst" if archive.suffix==".zst" else "gz"
        asset_path=None
        if allow_delta and full_items:
            asset_path=delta_candidate(archive,full_items[0],generation,Path(temp),path)
        is_delta=asset_path is not None
        if not is_delta:asset_path=archive.rename(archive.with_name(f"state-{generation:020}-{sha}.sqlite.{suffix}"))
        sha=file_digest(asset_path)
        # Recheck the latest generation just before publishing. Do not fork state.
        def pin(selected):
            if selected is None:return None
            a=selected["asset"]
            return selected["generation"],a["name"],a["size"],selected["sha256"]
        if pin(protocol.select(assets(include_delta=True)))!=pin(current):
            raise ValueError("checkpoint generation changed before publication")
        for attempt in range(4):
            try:
                gh("release", "upload", TAG, str(asset_path), "-R", repository())
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                upload_error = exc
            else:
                upload_error = None
            newest=assets(include_delta=True)
            selected=protocol.select(newest)
            if selected and selected["asset"]["name"]==asset_path.name:
                break
            if attempt == 3:
                raise RuntimeError("checkpoint upload was not confirmed") from upload_error
            time.sleep(2 ** attempt)
        verify_published_checkpoint(selected,asset_path,sha,path,temp)
        if is_delta:
            print("CHECKPOINT_DELTA_PUBLISHED "+json.dumps({"generation":generation,"name":asset_path.name,"bytes":asset_path.stat().st_size},sort_keys=True),flush=True)
    # Retention is review-only: old checkpoints and independent pins may be
    # needed by consumers. Do not delete remote assets without explicit policy.
    report_retention_inventory()


def report_retention_inventory():
    """Measure all uploaded assets, including checkpoints, panels and pilots.

    A planning signal is not a storage quota or permission to delete. Inventory
    errors do not invalidate an already verified publication.
    """
    try:
        items=release()["assets"]
        sizes=[x["size"] for x in items if x.get("state","uploaded")=="uploaded"]
        if any(type(n) is not int or n<0 for n in sizes):
            raise ValueError("invalid inventory size")
        result={"status":"MEASURED","assets":len(sizes),"bytes":sum(sizes),
                "delete_authorized":False,"retention":"REVIEW_ONLY"}
        if len(sizes)>=800:
            result["warning"]="RELEASE_ASSET_COUNT_APPROACHING_LIMIT"
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        result={"status":"UNKNOWN","delete_authorized":False,"retention":"REVIEW_ONLY"}
    print("CHECKPOINT_RETENTION "+json.dumps(result,sort_keys=True),flush=True)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["restore", "save"])
    parser.add_argument("--db", type=Path, default=Path("runtime/research.sqlite"))
    parser.add_argument('--zstd',action='store_true',help='allow verified smaller zstd transfer encoding')
    parser.add_argument("--delta",action="store_true",help="allow exact verified one-hop delta publication")
    parser.add_argument("--multipart", action="store_true", help="allow verified multipart fallback when single-object capacity is insufficient")
    args=parser.parse_args()
    if args.action=="restore":restore(args.db)
    else:save(args.db,allow_zstd=args.zstd,allow_delta=args.delta,allow_multipart=args.multipart)
