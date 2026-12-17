import sqlite3,tempfile,unittest
from pathlib import Path
from eaverse import scope_partition as S
class ScopePartitionTests(unittest.TestCase):
    def test_exact_cold_proof_and_scope_guard(self):
        with tempfile.TemporaryDirectory() as d:
            src=Path(d)/"original.sqlite";dst=Path(d)/"partition.sqlite"
            with sqlite3.connect(src) as db:
                db.execute("CREATE TABLE attempts(asset TEXT,id TEXT,record BLOB,PRIMARY KEY(asset,id))")
                db.executemany("INSERT INTO attempts VALUES(?,?,?)",[("US:A","x",b"old"),("CRYPTO:BTC-USD","y",b"keep")])
            sha=S.checkpoint.file_digest(src)
            p={"source_raw_sha256":sha,"all_pins_cold_verified":True,"scope":["US","BIST"],"generation":139,"archive_files":324}
            with self.assertRaises(ValueError):S.prepare(src,dst,{**p,"source_raw_sha256":"0"*64})
            self.assertFalse(dst.exists())
            r=S.prepare(src,dst,p);self.assertEqual(r["retired_rows"],{"attempts":1})
            self.assertEqual(S.checkpoint.file_digest(src),sha)
            with sqlite3.connect(dst) as db:
                self.assertEqual(S.active_markets(db,["US","CRYPTO","BIST"]),["CRYPTO"])
                self.assertTrue(S.is_retired(db,"US:A"))
                self.assertFalse(S.is_retired(db,"CRYPTO:BTC-USD"))
                self.assertEqual(db.execute("SELECT record FROM attempts").fetchone()[0],b"keep")
                with self.assertRaises(ValueError):S.assert_scope(db,["US"])
            with sqlite3.connect(src) as db:
                self.assertEqual(S.active_markets(db,["US","CRYPTO"]),["US","CRYPTO"])
                self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0],2)
