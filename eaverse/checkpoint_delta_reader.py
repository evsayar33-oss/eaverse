"""Independent bounded reader for a single Eaverse Zstd delta and its full anchor.

The caller must obtain the receipt from a trusted publication, not the delta.
No writer imports, remote mutations, or fallback to an older generation.
"""
from contextlib import contextmanager, closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import struct
import subprocess
import tempfile

SCHEMA = 'EAVERSE.checkpoint.delta.v1'
MAGIC = b'EAVDELTA\x01'
GIB = 1024**3
SHA = re.compile(r'[0-9a-f]{64}')
HASHES = ('base_archive_sha256', 'base_sha256', 'delta_sha256', 'target_sha256')
SIZES = ('base_archive_bytes', 'base_bytes', 'delta_bytes', 'target_bytes')


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def validate(receipt, max_bytes):
    if not isinstance(receipt, dict) or set(receipt) != {'schema', 'block_size', *HASHES, *SIZES}:
        raise ValueError('delta receipt schema')
    if receipt['schema'] != SCHEMA or receipt['block_size'] not in (4096,65536):
        raise ValueError('delta receipt format')
    if any(not isinstance(receipt[k], str) or not SHA.fullmatch(receipt[k]) for k in HASHES):
        raise ValueError('delta receipt digest')
    if any(type(receipt[k]) is not int or not 0 < receipt[k] <= max_bytes for k in SIZES):
        raise ValueError('delta receipt capacity')
    if max(receipt['base_archive_bytes'],receipt['delta_bytes']) >= 2*GIB:
        raise ValueError('delta asset capacity')


@contextmanager
def decoded(path):
    with subprocess.Popen(['zstd','-q','-d','--long=27','-c',str(path)],stdout=subprocess.PIPE) as proc:
        try:
            yield proc.stdout
            if proc.wait(timeout=120) != 0:
                raise ValueError('delta zstd decode')
        finally:
            if proc.poll() is None:proc.kill();proc.wait()


def exact(stream, n):
    data=stream.read(n)
    if len(data)!=n:raise ValueError('truncated delta')
    return data


def check_file(path, size, sha):
    if path.stat().st_size != size or digest(path) != sha:
        raise ValueError('delta source integrity')


def restore_pair(anchor, delta, out, receipt, *, max_bytes):
    anchor,delta,out=map(Path,(anchor,delta,out))
    if out.exists():raise FileExistsError(out)
    validate(receipt,max_bytes)
    check_file(anchor,receipt['base_archive_bytes'],receipt['base_archive_sha256'])
    check_file(delta,receipt['delta_bytes'],receipt['delta_sha256'])
    usage=shutil.disk_usage(out.parent)
    if receipt['base_bytes']+receipt['target_bytes']>max(0,usage.free-max(GIB,usage.total//10)):
        raise ValueError('delta measured disk capacity')
    with tempfile.TemporaryDirectory(prefix='delta-reader-',dir=out.parent) as tmp:
        base=Path(tmp)/'base.sqlite';target=Path(tmp)/'target.sqlite'
        with decoded(anchor) as src,base.open('xb') as f:
            remaining=receipt['base_bytes']
            while remaining:
                b=exact(src,min(1024*1024,remaining));f.write(b);remaining-=len(b)
            if src.read(1):raise ValueError('delta anchor expansion')
        check_file(base,receipt['base_bytes'],receipt['base_sha256'])
        with decoded(delta) as src,base.open('rb') as old,target.open('xb') as f:
            if exact(src,len(MAGIC))!=MAGIC:raise ValueError('delta magic')
            size=struct.unpack('>I',exact(src,4))[0]
            if not 0<size<=4096:raise ValueError('delta header capacity')
            header=json.loads(exact(src,size))
            if header!={k:receipt[k] for k in ('block_size','base_bytes','base_sha256','target_bytes','target_sha256')}:
                raise ValueError('delta header receipt mismatch')
            bs=receipt['block_size'];n=0
            while n<receipt['target_bytes']:
                length=min(bs,receipt['target_bytes']-n);kind=exact(src,1)
                if kind==b'R':
                    offset=struct.unpack('>Q',exact(src,8))[0]
                    if offset%bs or offset+length>receipt['base_bytes']:
                        raise ValueError('delta reference bounds')
                    old.seek(offset);data=exact(old,length)
                elif kind==b'D':data=exact(src,length)
                else:raise ValueError('delta operation')
                f.write(data);n+=len(data)
            if src.read(1):raise ValueError('delta trailing bytes')
        check_file(target,receipt['target_bytes'],receipt['target_sha256'])
        with closing(sqlite3.connect(target.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('delta sqlite integrity')
        # Atomic no-overwrite publication; the temporary files are disposable.
        os.link(target,out)
    return receipt['target_sha256']
