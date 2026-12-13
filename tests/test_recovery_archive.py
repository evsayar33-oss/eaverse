import gzip,hashlib,json,tempfile,unittest
from pathlib import Path
from eaverse.recovery_archive import extract

class ArchiveRestore(unittest.TestCase):
    def test_strict_digest_identity_and_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"test.gz"
            r={"version":"v","asset":"A","id":"i","spec":"{}"}
            with gzip.open(p,"wt") as f:f.write(json.dumps({"type":"technical","row":r})+"\n")
            sha=hashlib.sha256(p.read_bytes()).hexdigest()
            self.assertEqual(extract(p,sha,1,("v","A","i")),r)
            for args in (("bad",1,("v","A","i")),(sha,2,("v","A","i")),(sha,1,("v","A","other"))):
                with self.assertRaises(ValueError):extract(p,*args)
