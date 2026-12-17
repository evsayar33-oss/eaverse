"""Bounded experimental delta stream encodings; not a production checkpoint reader."""
from contextlib import contextmanager
import gzip
import resource
import subprocess
import hashlib
import os
import time
from pathlib import Path


@contextmanager
def writer(raw, codec, max_bytes):
    if codec == 'gzip':
        with gzip.GzipFile(fileobj=raw, mode='wb', filename='', mtime=0, compresslevel=5) as out:
            yield out
        return
    if codec != 'zstd' or max_bytes <= 0:
        raise ValueError('invalid delta codec or budget')
    # This pilot runs in a single-threaded Linux process. Bound the child output
    # independently of the Python caller's periodic file-size checks.
    def limits():
        resource.setrlimit(resource.RLIMIT_FSIZE, (max_bytes, max_bytes))
    proc = subprocess.Popen(['zstd', '-q', '-5', '--long=27', '-T2', '-c'],
                            stdin=subprocess.PIPE, stdout=raw, stderr=subprocess.DEVNULL,
                            preexec_fn=limits)
    try:
        yield proc.stdin
        proc.stdin.close()
        if proc.wait(timeout=120) != 0:
            raise ValueError('zstd delta output budget or compression failure')
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        raise
    finally:
        if not proc.stdin.closed:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass


@contextmanager
def reader(path, codec):
    if codec == 'gzip':
        with gzip.open(path, 'rb') as src:
            yield src
        return
    if codec != 'zstd':
        raise ValueError('invalid delta codec')
    proc = subprocess.Popen(['zstd', '-q', '-d', '--long=27', '-c', str(path)],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        yield proc.stdout
        if proc.wait(timeout=120) != 0:
            raise ValueError('zstd delta decode failure')
    except BaseException:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        raise
    finally:
        proc.stdout.close()


def decoded_identity(path, max_bytes):
    """Bounded digest of the original delta instruction stream."""
    h=hashlib.sha256();size=0
    with reader(path,"zstd") as src:
        while chunk:=src.read(1024*1024):
            size+=len(chunk)
            if size>max_bytes:raise ValueError("delta instruction stream exceeds bound")
            h.update(chunk)
    return size,h.hexdigest()


def recompress_smaller(path, *, max_raw_bytes, min_bytes=16*1024*1024, timeout=45):
    """Try a stronger encoding of the SAME delta stream, never change semantics.

    The existing valid patch remains authoritative unless the alternative is at
    least 5% smaller and independently decodes to exactly the same stream.
    No extra remote assets, format change or deletion.
    """
    path=Path(path);original=path.stat().st_size
    result=dict(status="UNCHANGED",original_bytes=original,selected_bytes=original)
    if original<min_bytes or original<2 or max_raw_bytes<=0:return result
    limit=original*95//100
    candidate=path.with_name(path.name+".recompressed")
    if candidate.exists():return result
    start=time.monotonic();decoder=encoder=None;created=False
    def output_limit():
        resource.setrlimit(resource.RLIMIT_FSIZE,(limit,limit))
    try:
        with candidate.open("xb") as out:
            created=True
            decoder=subprocess.Popen(["zstd","-q","-d","--long=27","-c",str(path)],
                stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
            encoder=subprocess.Popen(["zstd","-q","-9","--long=27","-T2","-c"],
                stdin=decoder.stdout,stdout=out,stderr=subprocess.DEVNULL,preexec_fn=output_limit)
            decoder.stdout.close()
            if encoder.wait(timeout=timeout)!=0:raise ValueError("alternative compressed output rejected")
            if decoder.wait(timeout=max(1,timeout-(time.monotonic()-start)))!=0:
                raise ValueError("original compressed stream rejected")
        size=candidate.stat().st_size
        if not 0<size<=limit:raise ValueError("alternative is not smaller")
        if decoded_identity(path,max_raw_bytes)!=decoded_identity(candidate,max_raw_bytes):
            raise ValueError("alternative decoded stream mismatch")
        os.replace(candidate,path)
        result.update(status="SELECTED",selected_bytes=size)
    except (OSError,ValueError,subprocess.SubprocessError):
        result["status"]="FALLBACK_ORIGINAL"
    finally:
        for proc in (encoder,decoder):
            if proc is not None:
                if proc.poll() is None:proc.kill()
                proc.wait()
                if proc.stdout is not None:proc.stdout.close()
        if created:candidate.unlink(missing_ok=True)
    result["elapsed_seconds"]=round(time.monotonic()-start,3)
    return result
