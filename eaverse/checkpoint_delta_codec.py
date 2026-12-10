"""Bounded experimental delta stream encodings; not a production checkpoint reader."""
from contextlib import contextmanager
import gzip
import resource
import subprocess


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
