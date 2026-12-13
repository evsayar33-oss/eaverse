import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from eaverse import storage_codec as codec


class StorageCodecTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'state.sqlite'
        self.payload=json.dumps({'spec':'uzun süreli araştırma '*500,'number':1.23456789012345})
        with sqlite3.connect(self.path) as db:
            db.executescript('''CREATE TABLE native_paper_candidates(version TEXT,asset TEXT,id TEXT,record TEXT,qualification TEXT,forward TEXT,PRIMARY KEY(version,asset,id));
                CREATE TABLE direction_checks(asset TEXT,id TEXT,snapshot TEXT,result TEXT,PRIMARY KEY(asset,id));''')
            db.execute('INSERT INTO native_paper_candidates VALUES(?,?,?,?,?,?)',('v','A','i',self.payload,'{"risk_policy":"frozen"}','{"observed_bars":31}'))
            db.execute('INSERT INTO native_paper_candidates VALUES(?,?,?,?,?,?)',('v','B','j',None,None,None))
            db.execute('INSERT INTO direction_checks VALUES(?,?,?,?)',('A','i','s',self.payload))

    def test_lossless_roundtrip_and_sql_json_unchanged(self):
        one=codec.compact(self.path,vacuum_threshold=0)
        self.assertEqual(one['tables']['native_paper_candidates']['rows'],2)
        self.assertEqual(one['tables']['native_paper_candidates']['changed'],1)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT typeof(record) FROM native_paper_candidates WHERE asset="A"').fetchone()[0],'blob')
            self.assertEqual(db.execute("SELECT json_extract(qualification,'$.risk_policy'),json_extract(forward,'$.observed_bars') FROM native_paper_candidates WHERE asset='A'").fetchone(),('frozen',31))
            db.row_factory=codec.row_factory
            row=db.execute('SELECT * FROM native_paper_candidates WHERE asset="A"').fetchone()
            self.assertEqual(dict(row)['record'],self.payload)
            self.assertEqual(row['asset'],'A')
            self.assertEqual(db.execute('SELECT result FROM direction_checks').fetchone()[0],self.payload)
            self.assertIsNone(db.execute('SELECT record FROM native_paper_candidates WHERE asset="B"').fetchone()[0])
        two=codec.compact(self.path)
        self.assertEqual(two['tables']['native_paper_candidates']['changed'],0)
        self.assertEqual(one['tables']['native_paper_candidates']['sha256'],two['tables']['native_paper_candidates']['sha256'])
        three=codec.compact(self.path,expand=True,vacuum_threshold=0)
        self.assertEqual(three['tables']['native_paper_candidates']['sha256'],one['tables']['native_paper_candidates']['sha256'])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT record FROM native_paper_candidates WHERE asset="A"').fetchone()[0],self.payload)

    def test_corruption_stops_without_partial_mutation(self):
        with sqlite3.connect(self.path) as db:
            bad=bytearray(codec.pack(self.payload));bad[len(codec.MAGIC)+4]^=1
            db.execute('UPDATE direction_checks SET result=?',(bytes(bad),))
        with self.assertRaises(ValueError):codec.compact(self.path)
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT record FROM native_paper_candidates WHERE asset="A"').fetchone()[0],self.payload)
            self.assertEqual(db.execute('SELECT result FROM direction_checks').fetchone()[0],bytes(bad))

    def test_recovery_payloads_are_lossless_and_backwards_exportable(self):
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE exit_discovery_results(asset TEXT,rank INTEGER,frame TEXT,result TEXT,PRIMARY KEY(asset,rank,frame))")
            db.execute("CREATE TABLE strategy_recovery_receipts(version TEXT,asset TEXT,original_id TEXT,original_version TEXT,status TEXT,receipt TEXT,PRIMARY KEY(version,asset,original_id,original_version))")
            db.execute("INSERT INTO exit_discovery_results VALUES(?,?,?,?)",("A",1,"1d",self.payload))
            db.execute("INSERT INTO strategy_recovery_receipts VALUES(?,?,?,?,?,?)",("r","A","id","orig","MEASURED_EXPLORATORY",self.payload))
        proof=codec.compact(self.path,vacuum_threshold=0)
        self.assertGreater(proof["tables"]["strategy_recovery_receipts"]["payload_bytes_saved"],0)
        self.assertGreater(proof["tables"]["exit_discovery_results"]["payload_bytes_saved"],0)
        with sqlite3.connect(self.path) as db:
            db.row_factory=codec.row_factory
            self.assertEqual(db.execute("SELECT receipt FROM strategy_recovery_receipts").fetchone()[0],self.payload)
            self.assertEqual(db.execute("SELECT status FROM strategy_recovery_receipts").fetchone()[0],"MEASURED_EXPLORATORY")
            self.assertEqual(db.execute("SELECT result FROM exit_discovery_results").fetchone()[0],self.payload)
        restored=codec.compact(self.path,expand=True,vacuum_threshold=0)
        self.assertEqual(proof["tables"]["strategy_recovery_receipts"]["sha256"],restored["tables"]["strategy_recovery_receipts"]["sha256"])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT receipt FROM strategy_recovery_receipts").fetchone()[0],self.payload)

    def test_binary_and_small_values_unchanged(self):
        self.assertEqual(codec.unpack(b'opaque bytes'),b'opaque bytes')
        self.assertEqual(codec.pack('{}'),'{}')
        self.assertIsNone(codec.pack(None))

if __name__=='__main__':unittest.main()
