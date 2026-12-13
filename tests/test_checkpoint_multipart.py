import tempfile,unittest,sqlite3,shutil
from pathlib import Path
from unittest.mock import patch
from eaverse import checkpoint, checkpoint_multipart as m

class MultipartTests(unittest.TestCase):
    def test_workflow_uses_opt_in_multipart_cli(self):
        with patch.object(checkpoint, "save") as save:
            checkpoint.main(["save", "--zstd", "--multipart"])
            save.assert_called_once_with(Path("runtime/research.sqlite"), allow_zstd=True,
                                         allow_delta=False, allow_multipart=True)
        with patch.object(checkpoint, "save") as save:
            checkpoint.main(["save", "--zstd", "--delta"])
            save.assert_called_once_with(Path("runtime/research.sqlite"), allow_zstd=True,
                                         allow_delta=True, allow_multipart=False)
        with patch.object(checkpoint, "restore") as restore:
            checkpoint.main(["restore"])
            restore.assert_called_once_with(Path("runtime/research.sqlite"))

    def test_exact_restore_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as d,patch.object(m,'headroom',return_value=10*m.GIB):
            root=Path(d);db=root/'a.sqlite'
            with sqlite3.connect(db) as c:
                c.execute('create table x(v blob)')
                c.execute('insert into x values(?)',(bytes(range(256))*100,))
            parts=root/'parts';r=m.write(db,parts,part_bytes=4096)
            self.assertGreater(len(r['parts']),1)
            def download(row,p):shutil.copyfile(parts/row['name'],p)
            out=root/'out.sqlite'
            self.assertEqual(m.restore(r,out,download,max_bytes=db.stat().st_size),m.file_sha(db))
            self.assertEqual(out.read_bytes(),db.read_bytes())
            with self.assertRaises(ValueError):m.restore({**r,'parts':list(reversed(r['parts']))},root/'bad.sqlite',download,max_bytes=db.stat().st_size)
            (parts/r['parts'][0]['name']).write_bytes(b'bad')
            with self.assertRaises(ValueError):m.restore(r,root/'bad.sqlite',download,max_bytes=db.stat().st_size)
            self.assertFalse((root/'bad.sqlite').exists())
            self.assertTrue(db.exists())
    def test_capacity_failure_preserves_source(self):
        with tempfile.TemporaryDirectory() as d,patch.object(m,'headroom',return_value=1):
            root=Path(d);source=root/'source';source.write_bytes(b'original')
            with self.assertRaises(OSError):m.write(source,root/'parts')
            self.assertEqual(source.read_bytes(),b'original')
            self.assertFalse((root/'parts').exists())

if __name__=='__main__':unittest.main()
