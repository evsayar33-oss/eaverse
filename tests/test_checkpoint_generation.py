import tempfile,unittest,sqlite3,shutil
from pathlib import Path
from unittest.mock import patch
from eaverse import checkpoint as C,checkpoint_generation as G,checkpoint_delta as D,checkpoint_delta_reader as R

class GenerationTests(unittest.TestCase):
    def test_select_latest_and_protect_anchors(self):
        def full(i,sha):return {"name":f"state-{i:020}-{sha*64}.sqlite.zst","size":100}
        def delta(i,sha):return {"name":f"state-delta-v2-{i:020}-"+sha*64+"-"+"b"*64+"-"+"c"*64+".zip","size":50}
        a=full(10,"a");d=delta(11,"a")
        self.assertEqual(G.select([a,d])["kind"],"delta")
        with self.assertRaises(ValueError):G.select([d])
        with self.assertRaises(ValueError):G.select([a,d,d])
        self.assertNotIn(a,G.rotation([a,d,full(12,"d"),full(13,"e"),full(14,"f")]))
    def test_exact_delta_roundtrip_and_missing_anchor_fails(self):
        if not shutil.which("zstd"):self.skipTest("zstd required")
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);base=root/"base.sqlite";target=root/"target.sqlite"
            with sqlite3.connect(base) as db:
                db.execute("create table proof(x blob)")
                db.execute("insert into proof values(?)",(bytes(range(256))*1000,))
            shutil.copyfile(base,target)
            with sqlite3.connect(target) as db:db.execute("insert into proof values(?)",(b"new",))
            archive=root/"base.zst";C.zstd_archive(base,archive,1024**2)
            a={"name":"state-00000000000000000010-"+C.file_digest(archive)+".sqlite.zst","size":archive.stat().st_size}
            patchfile=root/"delta.zst";row=D.build(base,target,patchfile,max_bytes=1024**2,codec="zstd")
            r={k:row[k] for k in ("block_size","base_bytes","base_sha256","target_bytes","target_sha256","delta_bytes")}
            r.update(schema=R.SCHEMA,base_archive_bytes=a["size"],base_archive_sha256=C.file_digest(archive),delta_sha256=C.file_digest(patchfile))
            bundle=G.pack(root,11,a,r,patchfile)
            asset={"name":bundle.name,"size":bundle.stat().st_size};selected=G.select([a,asset])
            out=root/"out.sqlite"
            def download(item,path):shutil.copyfile(bundle if item["name"]==asset["name"] else archive,path)
            self.assertEqual(G.restore_delta(selected,out,download,max_bytes=1024**2),C.file_digest(target))
            self.assertEqual(out.read_bytes(),target.read_bytes())
            with self.assertRaises(ValueError):G.select([asset])
            bundle.write_bytes(b"bad")
            with self.assertRaises(ValueError):G.restore_delta(selected,root/"bad.sqlite",download,max_bytes=1024**2)
            self.assertFalse((root/"bad.sqlite").exists())
