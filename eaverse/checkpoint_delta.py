"""Bounded, lossless checkpoint delta experiment; not an authoritative restore format.

The base and target are ordinary full SQLite files. An exact whole-file SHA
must match after reconstruction. Existing release assets are never modified.
"""
from __future__ import annotations

from . import checkpoint_delta_codec as stream_codec
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import time

MAGIC = b'EAVDELTA\x01'
BLOCK_SIZES = (4096, 65536)
MAX_BLOCKS = 1_000_000


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def exact(stream, n):
    data = stream.read(n)
    if len(data) != n:
        raise ValueError('truncated checkpoint delta')
    return data


def build(base, target, delta, *, block_size=4096, max_bytes=2**31-1, codec='gzip'):
    """Content-addressed block reuse even when a block moves to a new offset."""
    base, target, delta = map(Path, (base, target, delta))
    if delta.exists():
        raise FileExistsError(delta)
    if block_size not in BLOCK_SIZES or max_bytes <= 0:
        raise ValueError('invalid delta budget')
    a, b = base.stat().st_size, target.stat().st_size
    if max((a+block_size-1)//block_size, (b+block_size-1)//block_size) > MAX_BLOCKS:
        raise ValueError('delta index budget exceeded')
    header = dict(block_size=block_size, base_bytes=a, target_bytes=b,
                  base_sha256=digest(base), target_sha256=digest(target))
    index = {}
    with base.open('rb') as f:
        offset = 0
        while data := f.read(block_size):
            index.setdefault((len(data), hashlib.sha256(data).digest()), offset)
            offset += len(data)
    if offset != a:
        raise ValueError('base changed during indexing')
    reused = literals = 0
    created = False
    try:
        with delta.open('xb') as raw:
            created = True
            with stream_codec.writer(raw, codec, max_bytes) as out, target.open('rb') as f:
                encoded = json.dumps(header, sort_keys=True, separators=(',', ':')).encode()
                out.write(MAGIC + struct.pack('>I', len(encoded)) + encoded)
                while data := f.read(block_size):
                    offset = index.get((len(data), hashlib.sha256(data).digest()))
                    if offset is None:
                        out.write(b'D' + data);literals += len(data)
                    else:
                        out.write(b'R' + struct.pack('>Q', offset));reused += len(data)
                    if raw.tell() > max_bytes:
                        raise ValueError('delta output budget exceeded')
            if raw.tell() > max_bytes:
                raise ValueError('delta output budget exceeded')
        if reused+literals != b or digest(target) != header['target_sha256'] or digest(base) != header['base_sha256']:
            raise ValueError('checkpoint changed during delta build')
    except BaseException:
        # Only the new local experimental output is disposable.
        if created:delta.unlink(missing_ok=True)
        raise
    return {**header, 'reused_bytes':reused, 'literal_bytes':literals,
            'delta_bytes':delta.stat().st_size, 'base_unique_blocks':len(index)}


def restore(base, delta, output, *, max_bytes, codec='gzip'):
    base, delta, output = map(Path, (base, delta, output))
    if output.exists():
        raise FileExistsError(output)
    created = False
    try:
        with stream_codec.reader(delta, codec) as f, base.open('rb') as src:
            if exact(f, len(MAGIC)) != MAGIC:
                raise ValueError('invalid delta magic')
            size = struct.unpack('>I', exact(f,4))[0]
            if not 0 < size <= 4096:
                raise ValueError('invalid delta header size')
            h = json.loads(exact(f,size))
            bs, target_size = h['block_size'], h['target_bytes']
            if bs not in BLOCK_SIZES or type(target_size) is not int or not 0 <= target_size <= max_bytes:
                raise ValueError('delta restore budget exceeded')
            if base.stat().st_size != h['base_bytes'] or digest(base) != h['base_sha256']:
                raise ValueError('delta base mismatch')
            n = 0; sha = hashlib.sha256()
            with output.open('xb') as out:
                created = True
                while n < target_size:
                    length = min(bs,target_size-n)
                    kind = exact(f,1)
                    if kind == b'R':
                        offset = struct.unpack('>Q',exact(f,8))[0]
                        if offset % bs or offset+length > h['base_bytes']:
                            raise ValueError('invalid delta reference')
                        src.seek(offset);data=exact(src,length)
                    elif kind == b'D':
                        data=exact(f,length)
                    else:
                        raise ValueError('invalid delta operation')
                    out.write(data);sha.update(data);n+=len(data)
                if f.read(1) or sha.hexdigest() != h['target_sha256']:
                    raise ValueError('delta target mismatch')
    except BaseException:
        if created:output.unlink(missing_ok=True)
        raise
    return {'bytes':n,'sha256':sha.hexdigest()}


def benchmark(base, target, scratch, *, max_bytes, full_archive_bytes, codec='gzip'):
    result=[]
    with tempfile.TemporaryDirectory(prefix='checkpoint-delta-',dir=scratch) as work:
        for bs in BLOCK_SIZES:
            delta=Path(work)/f'delta-{bs}.{codec}'; output=Path(work)/f'restored-{bs}.sqlite'
            start=time.monotonic(); row=build(base,target,delta,block_size=bs,max_bytes=max_bytes,codec=codec)
            row['build_seconds']=round(time.monotonic()-start,3)
            start=time.monotonic(); proof=restore(base,delta,output,max_bytes=max_bytes,codec=codec)
            row['restore_seconds']=round(time.monotonic()-start,3)
            if proof['sha256'] != row['target_sha256'] or proof['bytes'] != row['target_bytes']:
                raise ValueError('delta reconstruction mismatch')
            row.update(status='EXACT_ROUNDTRIP_VERIFIED', codec=codec, full_archive_bytes=full_archive_bytes,
                       delta_smaller_than_full=row['delta_bytes']<full_archive_bytes)
            result.append(row)
            delta.unlink();output.unlink()
    return result
