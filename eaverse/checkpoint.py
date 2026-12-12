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


def assets():
    # The tagged release response already includes its uploaded assets.
    return sorted((item for item in release()["assets"] if item.get("state", "uploaded") == "uploaded" and NAME.fullmatch(item["name"])),
                  key=lambda item: item["name"], reverse=True)


def init_release():
    gh("release", "create", TAG, "-R", repository(), "--target", os.environ["GITHUB_SHA"],
       "--title", "Research state", "--notes",
       "Rotating SQLite checkpoints. Contains simulated results and public market identifiers only.", "--latest=false")


def restore(path):
    # The bootstrap variable is enabled only for the explicit first run. A missing
    # established checkpoint stops the job instead of discarding the audit ledger.
    bootstrap = os.getenv("EAVERSE_BOOTSTRAP") == "true"
    try:
        items = assets()
    except subprocess.CalledProcessError as exc:
        if not bootstrap or "(HTTP 404)" not in getattr(exc, "stderr", ""):
            raise
        init_release()
        items = assets()
    if not items:
        if not bootstrap:
            raise RuntimeError("research checkpoint is missing; restore it before running discovery")
        return
    if path.exists():
        raise FileExistsError(path)
    newest = items[0]["name"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        archive = Path(temp) / newest
        before=disk_capacity(path)
        if items[0].get("size",0)>before["max_archive_bytes"]:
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


def save(path,*,allow_zstd=False):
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
    items = assets()
    generation = int(NAME.fullmatch(items[0]["name"]).group(1)) + 1 if items else 1
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        archive = preferred_archive(path,Path(temp),items,generation,allow_zstd=allow_zstd)
        if archive is None:
            archive = smallest_archive(path,Path(temp),allow_zstd=allow_zstd)
        sha = file_digest(archive)
        if items and NAME.fullmatch(items[0]["name"]).group(2) == sha:
            return
        suffix = "zst" if archive.suffix == ".zst" else "gz"
        asset_path = archive.rename(archive.with_name(f"state-{generation:020}-{sha}.sqlite.{suffix}"))
        for attempt in range(4):
            try:
                gh("release", "upload", TAG, str(asset_path), "-R", repository())
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                upload_error = exc
            else:
                upload_error = None
            newest = assets()
            if newest and newest[0]["name"] == asset_path.name:
                break
            if attempt == 3:
                raise RuntimeError("checkpoint upload was not confirmed") from upload_error
            time.sleep(2 ** attempt)
    reported_digest = newest[0].get("digest")
    if reported_digest and reported_digest != f"sha256:{sha}":
        raise ValueError("uploaded checkpoint digest mismatch")
    # Never rotate away a full checkpoint that an independent delta pilot pins.
    from .checkpoint_delta_publication import protected_full_hashes
    try:
        protected = protected_full_hashes(release()["assets"])
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        print("::warning::Delta pilot pin inventory unavailable; skipping normal rotation",flush=True)
        return
    for old in newest[3:]:
        if NAME.fullmatch(old["name"]).group(2) not in protected:
            gh("api", "--method", "DELETE", f"repos/{repository()}/releases/assets/{old['id']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["restore", "save"])
    parser.add_argument("--db", type=Path, default=Path("runtime/research.sqlite"))
    parser.add_argument('--zstd',action='store_true',help='allow verified smaller zstd transfer encoding')
    args = parser.parse_args()
    if args.action=='restore':restore(args.db)
    else:save(args.db,allow_zstd=args.zstd)
