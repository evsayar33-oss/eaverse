import json
from pathlib import Path
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import unittest
from eaverse import checkpoint_delta_reader as r


@unittest.skipUnless(shutil.which('zstd'),'zstd required')
class ReaderTests(unittest.TestCase):
    def fixture(self, p):
        base=p/'base';target=p/'target';anchor=p/'anchor.zst';delta=p/'delta.zst'
        with sqlite3.connect(base) as db:
            db.execute('CREATE TABLE proof(x)');db.execute('INSERT INTO proof VALUES(1)')
        shutil.copyfile(base,target)
        with sqlite3.connect(target) as db:db.execute('UPDATE proof SET x=2')
        header=dict(block_size=4096,base_bytes=base.stat().st_size,target_bytes=target.stat().st_size,
                    base_sha256=r.digest(base),target_sha256=r.digest(target))
        b=base.read_bytes();t=target.read_bytes();encoded=json.dumps(header).encode()
        raw=r.MAGIC+struct.pack('>I',len(encoded))+encoded
        for i in range(0,len(t),4096):
            part=t[i:i+4096]
            raw+=b'R'+struct.pack('>Q',i) if part==b[i:i+4096] else b'D'+part
        for path,data in ((anchor,b),(delta,raw)):
            path.write_bytes(subprocess.check_output(['zstd','-q','-c'],input=data))
        receipt=dict(schema=r.SCHEMA,**header,base_archive_bytes=anchor.stat().st_size,
                     base_archive_sha256=r.digest(anchor),delta_bytes=delta.stat().st_size,delta_sha256=r.digest(delta))
        return anchor,delta,target,receipt

    def test_exact_restore_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);a,z,t,receipt=self.fixture(p);out=p/'out'
            self.assertEqual(r.restore_pair(a,z,out,receipt,max_bytes=1024**2),r.digest(t))
            self.assertEqual(out.read_bytes(),t.read_bytes())
            with self.assertRaises(FileExistsError):r.restore_pair(a,z,out,receipt,max_bytes=1024**2)

    def test_bad_receipt_or_corrupt_asset_never_publishes(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);a,z,t,receipt=self.fixture(p);out=p/'out'
            for change in ({'target_sha256':'0'*64},{'target_bytes':1},{'delta_sha256':'0'*64}, {'target_bytes':True}):
                with self.assertRaises(ValueError):r.restore_pair(a,z,out,{**receipt,**change},max_bytes=1024**2)
                self.assertFalse(out.exists())
            z.write_bytes(b'bad')
            with self.assertRaises(ValueError):r.restore_pair(a,z,out,receipt,max_bytes=1024**2)
            self.assertFalse(out.exists())

    def test_disk_budget_and_unknown_schema_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);a,z,t,receipt=self.fixture(p);out=p/'out'
            for change,limit in (({},1),({'extra':1},1024**2),({'schema':'other'},1024**2)):
                with self.assertRaises(ValueError):r.restore_pair(a,z,out,{**receipt,**change},max_bytes=limit)
                self.assertFalse(out.exists())

if __name__=='__main__':unittest.main()
