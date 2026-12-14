import json,shutil,sqlite3,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from eaverse import recovery_bundle as r,storage_codec as c,checkpoint

@unittest.skipUnless(shutil.which("zstd"),"zstd unavailable")
class RecoveryBundleTests(unittest.TestCase):
    def test_exact_logical_restore_and_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);db=root/"original.sqlite";out=root/"bundle";target=root/"restored.sqlite"
            with sqlite3.connect(db) as a:
                a.execute("CREATE TABLE native_paper_candidates(version,asset,id,record)")
                a.execute("CREATE TABLE untouched(id, evidence)")
                a.execute("INSERT INTO untouched VALUES(?,?)",(1,b"unchanged"))
                for i in range(120):
                    a.execute("INSERT INTO native_paper_candidates VALUES(?,?,?,?)",("v","asset",str(i),c.pack(json.dumps({"history":"same observation"*200,"id":i}))))
            before=checkpoint.file_digest(db)
            receipt=r.pack(db,out)
            self.assertEqual(checkpoint.file_digest(db),before)
            self.assertLess(receipt["archive_bytes"],db.stat().st_size)
            r.restore(out,target)
            with sqlite3.connect(db) as a,sqlite3.connect(target) as b:
                self.assertEqual(c.digest(a,"native_paper_candidates","record","version,asset,id"),c.digest(b,"native_paper_candidates","record","version,asset,id"))
                self.assertEqual(list(a.execute("SELECT * FROM untouched")),list(b.execute("SELECT * FROM untouched")))
            with self.assertRaises(FileExistsError):r.restore(out,target)
            (out/"research.sqlite.zst").write_bytes(b"bad")
            with self.assertRaises(ValueError):r.restore(out,root/"bad.sqlite")
            self.assertFalse((root/"bad.sqlite").exists())

    def test_exact_fallback_skips_expansion_and_preserves_every_byte(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);db=root/"original.sqlite";out=root/"bundle";target=root/"restored.sqlite"
            with sqlite3.connect(db) as a:
                a.execute("CREATE TABLE native_paper_candidates(version,asset,id,record)")
                a.execute("INSERT INTO native_paper_candidates VALUES(?,?,?,?)",("v","asset","1",c.pack(json.dumps({"history":"same observation"*200}))))
            before=checkpoint.file_digest(db)
            with patch.object(c,"expansion_estimate",side_effect=AssertionError("expansion unavailable")):
                receipt=r.pack(db,out,exact=True)
            self.assertEqual(receipt["representation"],"exact_sqlite")
            self.assertIsNone(receipt["logical_codec_proof"])
            self.assertEqual(receipt["original_sha256"],before)
            r.restore(out,target)
            self.assertEqual(checkpoint.file_digest(target),before)
            self.assertEqual(checkpoint.file_digest(db),before)
