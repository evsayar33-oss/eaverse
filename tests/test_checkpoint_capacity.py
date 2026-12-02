import gzip
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from collections import namedtuple
from eaverse import checkpoint as C

Usage=namedtuple("Usage","total used free")
G=C.GIB


class CapacityTests(unittest.TestCase):
    def test_capacity_follows_physical_space_and_existing_ledger(self):
        with patch("eaverse.checkpoint.shutil.disk_usage",return_value=Usage(14*G,4*G,10*G)):
            budget=C.disk_capacity(Path("runtime/state.sqlite"),current_bytes=G)
        self.assertEqual(budget["reserve_bytes"],14*G//10)
        self.assertEqual(budget["max_working_ledger_bytes"],(11*G-14*G//10)//3)
        self.assertGreater(budget["max_working_ledger_bytes"],768*1024**2)
        self.assertEqual(budget["max_archive_bytes"],2*G-1)
        with patch("eaverse.checkpoint.shutil.disk_usage",return_value=Usage(14*G,13*G,G)):
            low=C.disk_capacity(Path("runtime/state.sqlite"),current_bytes=G)
        self.assertEqual(low["max_archive_bytes"],0)

    def test_streaming_archive_limit_is_compressed_not_raw(self):
        raw=b"A"*10000
        out=io.BytesIO()
        with gzip.GzipFile(fileobj=C.BoundedArchive(out,100),mode="wb",filename="",mtime=0) as f:
            f.write(raw)
        self.assertEqual(gzip.decompress(out.getvalue()),raw)
        with self.assertRaises(OSError):
            C.BoundedArchive(io.BytesIO(),4).write(b"12345")

    def test_restore_with_exact_hash_and_dynamic_budget(self):
        import hashlib,sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/"source.sqlite"
            with sqlite3.connect(source) as db:
                db.execute("CREATE TABLE evidence(id INTEGER PRIMARY KEY, payload TEXT)")
                db.execute("INSERT INTO evidence VALUES(1,'unchanged')")
            packed=gzip.compress(source.read_bytes(),mtime=0)
            name="state-00000000000000000001-"+hashlib.sha256(packed).hexdigest()+".sqlite.gz"
            def download(*args):
                Path(args[-1],name).write_bytes(packed)
            asset={"name":name,"size":len(packed)}
            target=root/"restored.sqlite"
            room=Usage(14*G,4*G,10*G)
            with patch.object(C,"assets",return_value=[asset]),patch.object(C,"gh",side_effect=download),patch.object(C,"repository",return_value="test/repo"),patch.object(C.shutil,"disk_usage",return_value=room):
                C.restore(target)
            self.assertEqual(target.read_bytes(),source.read_bytes())
