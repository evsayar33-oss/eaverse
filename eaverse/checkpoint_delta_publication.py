"""One bounded dual-publication pilot. Full checkpoints remain authoritative.

The immutable bundle name pins both full archives, even after normal rotation.
The producer does not choose a delta for restore or delete any pilot evidence.
"""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile
import zipfile

GIB = 1024**3
FULL = re.compile(r'state-([0-9]{20})-([0-9a-f]{64})\.sqlite\.zst')
ANY_FULL = re.compile(r'state-([0-9]{20})-([0-9a-f]{64})\.sqlite\.(gz|zst)')
PILOT = re.compile(r'delta-pilot-v1-([0-9a-f]{64})-([0-9a-f]{64})-([0-9a-f]{64})\.zip')
PREFIX = 'delta-pilot-v1-'
SCHEMA = 'EAVERSE.checkpoint.dual-pilot.v1'


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def pilot_assets(items):
    found = [x for x in items if x['name'].startswith(PREFIX)]
    if len(found)>1 or any(not PILOT.fullmatch(x['name']) for x in found):
        raise ValueError('invalid or multiple dual-pilot assets; preserve full archives')
    return found


def protected_full_hashes(items):
    return {sha for x in pilot_assets(items) for sha in PILOT.fullmatch(x['name']).groups()[:2]}


def validate_manifest(m):
    if set(m) != {'schema','anchor','target','receipt'} or m['schema']!=SCHEMA:
        raise ValueError('dual-pilot manifest schema')
    a,t=m['anchor'],m['target']
    for row in (a,t):
        if set(row)!={'name','bytes'} or not FULL.fullmatch(row['name']) or type(row['bytes']) is not int or not 0<row['bytes']<2*GIB:
            raise ValueError('invalid full checkpoint pin')
    aa,tt=FULL.fullmatch(a['name']),FULL.fullmatch(t['name'])
    if int(tt.group(1))<=int(aa.group(1)) or aa.group(2)==tt.group(2):
        raise ValueError('dual-pilot generation order')
    r=m['receipt']
    from . import checkpoint_delta_reader as reader
    reader.validate(r, 2*GIB-1)
    if r['base_archive_sha256']!=aa.group(2) or r['base_archive_bytes']!=a['bytes']:
        raise ValueError('dual-pilot anchor pin mismatch')
    if r['delta_bytes']*5>t['bytes']*3:
        raise ValueError('dual-pilot must save at least 40 percent on target transfer')
    return aa.group(2),tt.group(2)


def pack_bundle(root, manifest, delta):
    root,delta=Path(root),Path(delta)
    a,t=validate_manifest(manifest)
    r=manifest['receipt']
    if delta.stat().st_size!=r['delta_bytes'] or digest(delta)!=r['delta_sha256']:
        raise ValueError('delta file mismatch')
    raw=json.dumps(manifest,sort_keys=True,separators=(',',':'),allow_nan=False).encode()+b'\n'
    if len(raw)>16384:raise ValueError('manifest too large')
    usage=shutil.disk_usage(root)
    if delta.stat().st_size+65536>max(0,usage.free-max(GIB,usage.total//10)):
        raise ValueError('dual-pilot bundle measured disk capacity')
    tmp=root/'new-pilot.zip'
    with zipfile.ZipFile(tmp,'x',compression=zipfile.ZIP_STORED) as z:
        z.writestr('manifest.json',raw);z.write(delta,'delta.zst')
    return tmp.rename(root/f'{PREFIX}{a}-{t}-{digest(tmp)}.zip')


def read_bundle(path, out):
    path,out=Path(path),Path(out)
    pin=PILOT.fullmatch(path.name)
    if not pin or path.stat().st_size>=2*GIB or digest(path)!=pin.group(3):
        raise ValueError('dual-pilot bundle identity')
    if out.exists():raise FileExistsError(out)
    with zipfile.ZipFile(path) as z:
        if sorted(z.namelist())!=['delta.zst','manifest.json']:
            raise ValueError('dual-pilot ZIP entries')
        if any(x.compress_type!=zipfile.ZIP_STORED or x.compress_size!=x.file_size for x in z.infolist()):
            raise ValueError('dual-pilot ZIP encoding')
        if z.getinfo('manifest.json').file_size>16384:raise ValueError('manifest too large')
        m=json.loads(z.read('manifest.json'))
        if validate_manifest(m)!=pin.groups()[:2]:raise ValueError('dual-pilot full pin mismatch')
        r=m['receipt']
        if z.getinfo('delta.zst').file_size!=r['delta_bytes']:raise ValueError('dual-pilot delta size')
        usage=shutil.disk_usage(out.parent)
        if r['delta_bytes']>max(0,usage.free-max(GIB,usage.total//10)):
            raise ValueError('dual-pilot extraction measured disk capacity')
        created=False
        try:
            with z.open('delta.zst') as src,out.open('xb') as dst:
                created=True;shutil.copyfileobj(src,dst,1024*1024)
            if digest(out)!=r['delta_sha256']:raise ValueError('dual-pilot delta digest')
        except BaseException:
            if created:out.unlink(missing_ok=True)
            raise
    return m


def choose_pair(items):
    if pilot_assets(items):return None
    # Do not silently choose an older full checkpoint if the latest is gzip.
    full=sorted((x for x in items if x.get('state','uploaded')=='uploaded' and ANY_FULL.fullmatch(x['name'])),key=lambda x:x['name'],reverse=True)
    if len(full)<2 or not all(FULL.fullmatch(x['name']) for x in full[:2]):return None
    # A normal run may publish twice (evidence and delivery receipts).
    if int(FULL.fullmatch(full[0]['name']).group(1)) % 8 not in (0,1):return None
    if any(type(x.get('size')) is not int or not 0<x['size']<2*GIB for x in full[:2]):return None
    return full[1],full[0]


def publish():
    from . import checkpoint as c, checkpoint_delta as d, checkpoint_delta_reader as reader
    pair=choose_pair(c.release()['assets'])
    if pair is None:
        print('DELTA_DUAL_PILOT_NOT_DUE_OR_PRESENT',flush=True);return
    if not shutil.which('zstd'):raise ValueError('zstd unavailable')
    available=int(next(x.split()[1] for x in Path('/proc/meminfo').read_text().splitlines() if x.startswith('MemAvailable:')))*1024
    if available<2*GIB:raise ValueError('insufficient measured memory')
    with tempfile.TemporaryDirectory(prefix='eaverse-dual-pilot-') as tmp:
        root=Path(tmp);cap=c.disk_capacity(root/'base.sqlite')
        limit=min(2*GIB-1,(cap['free_bytes']-cap['reserve_bytes']-sum(x['size'] for x in pair))//5)
        if limit<=0:raise ValueError('insufficient measured scratch')
        raw=[];archives=[]
        for i,x in enumerate(pair):
            name=x['name'];p=root/name;dest=root/f'full-{i}.sqlite'
            subprocess.run(['gh','release','download',c.TAG,'-R',c.repository(),'--pattern',name,'--dir',tmp],check=True,timeout=120)
            if p.stat().st_size!=x['size'] or digest(p)!=FULL.fullmatch(name).group(2):raise ValueError('full archive integrity')
            with c.checkpoint_stream(p) as src,dest.open('xb') as out:
                while block:=src.read(1024*1024):
                    if out.tell()+len(block)>limit:raise ValueError('dual-pilot disk budget')
                    out.write(block)
            with closing(sqlite3.connect(dest.resolve().as_uri()+'?mode=ro',uri=True)) as db:
                if db.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('full archive SQLite integrity')
            raw.append(dest);archives.append(p)
        patch=root/'target.delta.zst'
        row=d.build(raw[0],raw[1],patch,block_size=4096,max_bytes=limit,codec='zstd')
        if row['delta_bytes']*5>pair[1]['size']*3:
            print('DELTA_DUAL_PILOT_NO_MEASURED_BENEFIT',flush=True);return
        r={k:row[k] for k in ('block_size','base_bytes','base_sha256','target_bytes','target_sha256','delta_bytes')}
        r.update(schema=reader.SCHEMA,base_archive_bytes=pair[0]['size'],base_archive_sha256=digest(archives[0]),delta_sha256=digest(patch))
        m=dict(schema=SCHEMA,anchor={'name':pair[0]['name'],'bytes':pair[0]['size']},target={'name':pair[1]['name'],'bytes':pair[1]['size']},receipt=r)
        bundle=pack_bundle(root,m,patch);patch.unlink()
        if read_bundle(bundle,patch)!=m:raise ValueError('dual-pilot manifest roundtrip')
        restored=root/'restored.sqlite'
        if reader.restore_pair(archives[0],patch,restored,r,max_bytes=limit)!=digest(raw[1]):raise ValueError('dual-pilot exact restore')
        current=c.release()['assets']
        if pilot_assets(current) or not all(any(y['name']==x['name'] and y['size']==x['size'] and y.get('state','uploaded')=='uploaded' for y in current) for x in pair):
            raise ValueError('dual-pilot publication source changed')
        subprocess.run(['gh','release','upload',c.TAG,str(bundle),'-R',c.repository()],check=True,timeout=180)
        actual=pilot_assets(c.release()['assets'])
        if len(actual)!=1 or actual[0]['name']!=bundle.name or actual[0]['size']!=bundle.stat().st_size or actual[0].get('state')!='uploaded' or actual[0].get('digest')!='sha256:'+digest(bundle):
            raise ValueError('dual-pilot remote publication not verified')
        print('DELTA_DUAL_PILOT_PUBLISHED '+json.dumps({'name':bundle.name,'manifest':m,'bundle_bytes':bundle.stat().st_size,'full_checkpoints_authoritative':True,'trade_authorized':False},sort_keys=True),flush=True)


if __name__=='__main__':publish()
