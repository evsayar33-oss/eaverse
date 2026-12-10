import gzip
import shutil
import sqlite3
from pathlib import Path
import tempfile
import unittest
from eaverse import checkpoint_delta as d


class CheckpointDeltaTests(unittest.TestCase):
    def test_exact_reordered_pages_and_partial_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);base=root/'base';target=root/'target';delta=root/'delta';out=root/'out'
            a=b'a'*4096;b=b'b'*4096;c=b'c'*4096
            base.write_bytes(a+b+c+b'tail');target.write_bytes(c+a+b'X'*4096+b'tail')
            row=d.build(base,target,delta)
            self.assertEqual(row['reused_bytes'],8196)
            self.assertEqual(row['literal_bytes'],4096)
            self.assertEqual(d.restore(base,delta,out,max_bytes=20000)['sha256'],d.digest(target))
            self.assertEqual(out.read_bytes(),target.read_bytes())

    def test_wrong_base_and_corrupt_delta_do_not_leave_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);a=p/'a';b=p/'b';z=p/'delta';out=p/'out'
            a.write_bytes(b'a'*8192);b.write_bytes(b'a'*4096+b'b'*4096)
            d.build(a,b,z);a.write_bytes(b'c'*8192)
            with self.assertRaisesRegex(ValueError,'base mismatch'):
                d.restore(a,z,out,max_bytes=9000)
            self.assertFalse(out.exists())
            a.write_bytes(b'a'*8192)
            raw=gzip.decompress(z.read_bytes());z.write_bytes(gzip.compress(raw[:-1]+b'c'))
            with self.assertRaisesRegex(ValueError,'target mismatch'):
                d.restore(a,z,out,max_bytes=9000)
            self.assertFalse(out.exists())

    def test_bounds_and_existing_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);a=p/'a';b=p/'b';z=p/'delta';out=p/'out'
            a.write_bytes(b'a'*4096);b.write_bytes(b'b'*4096)
            with self.assertRaisesRegex(ValueError,'output budget'):
                d.build(a,b,z,max_bytes=1)
            self.assertFalse(z.exists())
            d.build(a,b,z)
            original=z.read_bytes()
            with self.assertRaises(FileExistsError):d.build(a,b,z)
            self.assertEqual(z.read_bytes(),original)
            with self.assertRaisesRegex(ValueError,'restore budget'):
                d.restore(a,z,out,max_bytes=100)
            out.write_bytes(b'keep')
            with self.assertRaises(FileExistsError):d.restore(a,z,out,max_bytes=4096)
            self.assertEqual(out.read_bytes(),b'keep')

    def test_real_sqlite_roundtrip_both_block_sizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);a=p/'a.sqlite';b=p/'b.sqlite'
            with sqlite3.connect(a) as db:
                db.execute('CREATE TABLE evidence(id INTEGER PRIMARY KEY, payload TEXT)')
                db.executemany('INSERT INTO evidence VALUES (?,?)',[(i,str(i)*300) for i in range(500)])
            shutil.copyfile(a,b)
            with sqlite3.connect(b) as db:
                db.execute('UPDATE evidence SET payload=? WHERE id=123',('new',))
                db.execute('INSERT INTO evidence VALUES (501,?)',('extra',))
            rows=d.benchmark(a,b,p,max_bytes=10*1024*1024,full_archive_bytes=b.stat().st_size)
            self.assertEqual(len(rows),2)
            self.assertTrue(all(x['target_sha256']==d.digest(b) and x['status']=='EXACT_ROUNDTRIP_VERIFIED' for x in rows))
            self.assertEqual({x.name for x in p.iterdir()},{'a.sqlite','b.sqlite'})


if __name__=='__main__':unittest.main()
