"""Lossless bounded multipart SQLite transport. Pilot only; not a generation selector.

No source removal, remote mutation or implicit fallback to an older generation.
Each part is independently verified; manifest pins order, bytes and SHA-256.
"""
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing

MIB=1024**2
GIB=1024**3
PART_BYTES=64*MIB
MAX_PART_BYTES=256*MIB
MAX_PARTS=100000
BLOCK=MIB
SCHEMA='EAVERSE.checkpoint.multipart.v1'
SHA=re.compile(r'[a-f0-9]{64}\Z')

def file_sha(path):
    with Path(path).open('rb') as src:return hashlib.file_digest(src,'sha256').hexdigest()

def headroom(path):
    usage=shutil.disk_usage(path)
    return max(0,usage.free-max(GIB,usage.total//10))

def validate(m,max_bytes):
    if not isinstance(m,dict) or set(m)!={'schema','bytes','sha256','parts'} or m['schema']!=SCHEMA:
        raise ValueError('multipart schema')
    if type(m['bytes']) is not int or not 0<m['bytes']<=max_bytes or not isinstance(m['sha256'],str) or not SHA.fullmatch(m['sha256']):
        raise ValueError('multipart database identity')
    rows=m['parts']
    if not isinstance(rows,list) or not 1<=len(rows)<=MAX_PARTS:raise ValueError('multipart part count')
    total=0
    for i,r in enumerate(rows):
        if not isinstance(r,dict) or set(r)!={'name','raw_bytes','raw_sha256','bytes','sha256'}:raise ValueError('multipart part shape')
        if any(not isinstance(r[k],str) or not SHA.fullmatch(r[k]) for k in ('sha256','raw_sha256')):raise ValueError('multipart digest')
        if r['name']!=f'part-{i:06d}-{r["sha256"]}.gz':raise ValueError('multipart part identity')
        if type(r['raw_bytes']) is not int or not 0<r['raw_bytes']<=MAX_PART_BYTES or type(r['bytes']) is not int or not 0<r['bytes']<2*GIB:raise ValueError('multipart part size')
        total+=r['raw_bytes']
        if total>m['bytes']:raise ValueError('multipart total')
    if total!=m['bytes']:raise ValueError('multipart total')
    return m

def write(source,destination,*,part_bytes=PART_BYTES):
    source,destination=Path(source),Path(destination)
    if destination.exists():raise FileExistsError(destination)
    if type(part_bytes) is not int or not 0<part_bytes<=MAX_PART_BYTES:raise ValueError('part size')
    total=source.stat().st_size
    if not total or (total+part_bytes-1)//part_bytes>MAX_PARTS:raise ValueError('source size')
    destination.parent.mkdir(parents=True,exist_ok=True)
    # gzip worst case is slightly larger than input; reserve conservatively.
    if total+total//100+MIB>headroom(destination.parent):raise OSError('multipart encoding headroom')
    h=hashlib.sha256();rows=[];n=0
    with tempfile.TemporaryDirectory(dir=destination.parent,prefix='multipart-') as scratch:
        tmp=Path(scratch)/'parts';tmp.mkdir()
        with source.open('rb') as src:
            while n<total:
                p=tmp/'working.gz';part=hashlib.sha256();count=0
                expected=min(part_bytes,total-n)
                with p.open('xb') as raw,gzip.GzipFile(fileobj=raw,mode='wb',mtime=0,filename='',compresslevel=5) as out:
                    while count<expected:
                        block=src.read(min(BLOCK,expected-count))
                        if not block:raise ValueError('source truncated')
                        out.write(block);part.update(block);h.update(block);count+=len(block);n+=len(block)
                sha=file_sha(p);name=f'part-{len(rows):06d}-{sha}.gz';size=p.stat().st_size
                p.rename(tmp/name)
                rows.append({'name':name,'raw_bytes':count,'raw_sha256':part.hexdigest(),'bytes':size,'sha256':sha})
            if src.read(1):raise ValueError('source grew')
        m=validate({'schema':SCHEMA,'bytes':n,'sha256':h.hexdigest(),'parts':rows},total)
        if file_sha(source)!=m['sha256']:raise ValueError('source changed')
        (tmp/'manifest.json').write_text(json.dumps(m,sort_keys=True,separators=(',',':'))+'\n')
        tmp.rename(destination)
    return m

def restore(manifest,output,download,*,max_bytes):
    m=validate(manifest,max_bytes);output=Path(output)
    if output.exists():raise FileExistsError(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    if m['bytes']+max(r['bytes'] for r in m['parts'])>headroom(output.parent):raise OSError('multipart restore headroom')
    h=hashlib.sha256();total=0
    with tempfile.TemporaryDirectory(dir=output.parent,prefix='multipart-restore-') as scratch:
        root=Path(scratch);tmp=root/'restored.sqlite'
        with tmp.open('xb') as out:
            for r in m['parts']:
                p=root/r['name'];download(r,p)
                if p.is_symlink() or p.stat().st_size!=r['bytes'] or file_sha(p)!=r['sha256']:raise ValueError('multipart transport mismatch')
                n=0;part=hashlib.sha256()
                with gzip.open(p,'rb') as src:
                    while block:=src.read(BLOCK):
                        n+=len(block);total+=len(block)
                        if n>r['raw_bytes'] or total>m['bytes']:raise ValueError('multipart expansion')
                        part.update(block);h.update(block);out.write(block)
                if n!=r['raw_bytes'] or part.hexdigest()!=r['raw_sha256']:raise ValueError('multipart raw mismatch')
                p.unlink()
            out.flush();os.fsync(out.fileno())
        if total!=m['bytes'] or h.hexdigest()!=m['sha256']:raise ValueError('multipart final digest')
        with closing(sqlite3.connect(tmp.resolve().as_uri()+'?mode=ro',uri=True)) as db:
            if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('multipart SQLite integrity')
        if output.exists():raise FileExistsError(output)
        tmp.rename(output)
    return h.hexdigest()
