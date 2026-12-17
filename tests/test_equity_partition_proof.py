import sqlite3,tempfile,unittest
from pathlib import Path
from scripts import equity_partition_proof as P
class PartitionProofTests(unittest.TestCase):
    def test_scratch_only_exact_retention(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);src=root/"src.sqlite";out=root/"out.sqlite"
            with sqlite3.connect(src) as db:
                db.execute("CREATE TABLE a(asset TEXT,id INTEGER,payload BLOB,PRIMARY KEY(asset,id))")
                db.executemany("INSERT INTO a VALUES(?,?,?)",[("US:A",1,b"equity"),("BIST:B",2,b"equity"),("CRYPTO:C",3,b"keep"),(None,4,b"unknown")])
                db.execute("CREATE TABLE b(market TEXT PRIMARY KEY,payload TEXT)")
                db.executemany("INSERT INTO b VALUES(?,?)",[("US","drop"),("CRYPTO","keep")])
                db.execute("CREATE TABLE indirect(id INTEGER PRIMARY KEY,payload TEXT)")
                db.execute("INSERT INTO indirect VALUES(1,'keep dependency')")
            before=P.c.file_digest(src);r=P.measure(src,out)
            self.assertEqual(P.c.file_digest(src),before)
            self.assertEqual(r["retired_direct_rows_by_table"],{"a":2,"b":1})
            self.assertFalse(r["production_changed"]);self.assertFalse(r["migration_ready"])
            with sqlite3.connect(out) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM a").fetchone()[0],2)
                self.assertEqual(db.execute("SELECT payload FROM indirect").fetchone()[0],"keep dependency")
            with self.assertRaises(ValueError):P.measure(src,src)
