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

    def test_delta_raw_budget_separates_disk_and_asset_limits(self):
        from eaverse import checkpoint_delta as D
        cap={"free_bytes":20*G,"reserve_bytes":2*G}
        self.assertEqual(C.delta_raw_budget(cap,G//4,G//4),D.MAX_BLOCKS*4096)
        self.assertGreater(C.delta_raw_budget(cap,G//4,G//4),2*G)
        self.assertEqual(C.delta_raw_budget({"free_bytes":10*G,"reserve_bytes":2*G},G,G),5*G//4)
        self.assertEqual(C.delta_raw_budget({"free_bytes":G,"reserve_bytes":G},1,1),0)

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

    def test_transfer_selects_smallest_lossless_encoding_on_copy(self):
        import json,sqlite3
        from eaverse import storage_codec as codec
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/"db.sqlite"
            with sqlite3.connect(source) as db:
                db.execute("CREATE TABLE direction_checks(asset TEXT,id TEXT,snapshot TEXT,result TEXT,PRIMARY KEY(asset,id))")
                for i in range(100):
                    data=json.dumps({"shared":("research-detail-"*2000),"id":i})
                    db.execute("INSERT INTO direction_checks VALUES(?,?,?,?)",("BTC",str(i),"now",data))
            codec.compact(source,vacuum_threshold=0)
            before=C.file_digest(source)
            with sqlite3.connect(source) as db:
                logical=codec.digest(db,"direction_checks","result","asset,id")
            count,estimate=codec.expansion_estimate(source)
            self.assertEqual(count,100)
            self.assertGreater(estimate,source.stat().st_size)
            target=root/"transfer";target.mkdir()
            with patch.object(C.shutil,"disk_usage",return_value=Usage(14*G,4*G,10*G)):
                chosen=C.smallest_archive(source,target)
            self.assertEqual(C.file_digest(source),before)
            restored=root/"restored.sqlite"
            restored.write_bytes(gzip.decompress(chosen.read_bytes()))
            with sqlite3.connect(restored) as db:
                self.assertEqual(codec.digest(db,"direction_checks","result","asset,id"),logical)
            self.assertEqual(list(target.iterdir()),[chosen])

    def test_transfer_skips_optional_copy_without_disk_headroom(self):
        import sqlite3
        from eaverse import storage_codec as codec
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/"db.sqlite"
            with sqlite3.connect(source) as db:
                db.execute("CREATE TABLE direction_checks(asset TEXT,id TEXT,snapshot TEXT,result TEXT,PRIMARY KEY(asset,id))")
                db.execute("INSERT INTO direction_checks VALUES('BTC','id','now',?)",("a"*4096,))
            codec.compact(source,vacuum_threshold=0)
            target=root/"transfer";target.mkdir()
            with patch.object(C,"disk_capacity",return_value={"max_archive_bytes":1024**2,"free_bytes":2,"reserve_bytes":1}):
                chosen=C.smallest_archive(source,target)
            self.assertEqual(chosen.name,"state-packed")

    def test_zstd_roundtrip_and_legacy_restore(self):
        import hashlib,shutil,sqlite3
        if not shutil.which('zstd'):self.skipTest('zstd not installed')
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'source.sqlite';target=root/'target.sqlite'
            with sqlite3.connect(source) as db:
                db.execute('CREATE TABLE evidence(id INTEGER PRIMARY KEY,payload TEXT)')
                db.execute('INSERT INTO evidence VALUES(1,?)',('source evidence '*20000,))
            archive=root/'source.sqlite.zst'
            C.zstd_archive(source,archive,1024**2)
            name='state-00000000000000000002-'+C.file_digest(archive)+'.sqlite.zst'
            def download(*args):shutil.copyfile(archive,Path(args[-1],name))
            with patch.object(C,'assets',return_value=[{'name':name,'size':archive.stat().st_size}]),patch.object(C,'gh',side_effect=download),patch.object(C,'repository',return_value='test/repo'),patch.object(C.shutil,'disk_usage',return_value=Usage(14*G,4*G,10*G)):
                C.restore(target)
            self.assertEqual(C.file_digest(source),C.file_digest(target))
            with self.assertRaises(OSError):C.zstd_archive(source,root/'too-small.sqlite.zst',1)
            self.assertFalse((root/'too-small.sqlite.zst').exists())

    def test_preferred_archive_exact_and_periodic_full_search(self):
        import shutil,sqlite3
        if not shutil.which('zstd'):self.skipTest('zstd not installed')
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'source.sqlite'
            with sqlite3.connect(source) as db:
                db.execute("CREATE TABLE evidence(payload TEXT)")
                db.execute("INSERT INTO evidence VALUES(?)",("unchanged "*10000,))
            original=C.file_digest(source)
            target=root/'transfer';target.mkdir()
            previous=root/'prior.zst';C.zstd_archive(source,previous,1024**2)
            items=[{"name":"state-00000000000000000001-"+"a"*64+".sqlite.zst","size":previous.stat().st_size}]
            with patch.object(C.shutil,"disk_usage",return_value=Usage(14*G,4*G,10*G)):
                chosen=C.preferred_archive(source,target,items,2,allow_zstd=True)
                self.assertIsNotNone(chosen)
                with C.checkpoint_stream(chosen) as stream:
                    self.assertEqual(stream.read(),source.read_bytes())
                chosen.unlink()
                self.assertIsNone(C.preferred_archive(source,target,items,8,allow_zstd=True))
                self.assertIsNone(C.preferred_archive(source,target,[{**items[0],"size":1}],3,allow_zstd=True))
            self.assertEqual(C.file_digest(source),original)
            self.assertEqual(list(target.iterdir()),[])

    def test_zstd_optional_selection_never_larger_than_gzip(self):
        import shutil,sqlite3
        if not shutil.which('zstd'):self.skipTest('zstd not installed')
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);source=root/'db.sqlite'
            with sqlite3.connect(source) as db:
                db.execute('CREATE TABLE evidence(payload TEXT)')
                db.executemany('INSERT INTO evidence VALUES(?)',[(('a'*100000)+str(i),) for i in range(25)])
            target=root/'transfer';target.mkdir();before=C.file_digest(source)
            with patch.object(C.shutil,"disk_usage",return_value=Usage(14*G,4*G,10*G)):
                candidate=C.smallest_archive(source,target,allow_zstd=True)
            self.assertEqual(C.file_digest(source),before)
            baseline=root/'baseline.gz'
            C.gzip_archive(source,baseline,1024**2)
            self.assertLessEqual(candidate.stat().st_size,baseline.stat().st_size)
            self.assertEqual(list(target.iterdir()),[candidate])
            with C.checkpoint_stream(candidate if candidate.suffix=='.zst' else baseline) as stream:
                self.assertEqual(stream.read(),source.read_bytes())
