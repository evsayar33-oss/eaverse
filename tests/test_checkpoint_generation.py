import tempfile,unittest,sqlite3,shutil
from pathlib import Path
from unittest.mock import patch
from eaverse import checkpoint as C,checkpoint_generation as G,checkpoint_delta as D,checkpoint_delta_reader as R

class GenerationTests(unittest.TestCase):
    def test_full_rotation_gate_requires_remote_size_and_digest_or_readback(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);local=root/"local.gz";local.write_bytes(b"checkpoint")
            sha=C.file_digest(local)
            item={"name":"state.gz","size":local.stat().st_size,"digest":"sha256:"+sha}
            selected={"kind":"full","sha256":sha,"asset":item}
            with patch.object(C,"download_exact") as download:
                C.verify_published_checkpoint(selected,local,sha,local,root)
                download.assert_not_called()
                item["size"]+=1
                with self.assertRaisesRegex(ValueError,"identity mismatch"):
                    C.verify_published_checkpoint(selected,local,sha,local,root)
                download.assert_not_called()
            item["size"]=local.stat().st_size
            item.pop("digest")
            def corrupt_download(asset,dest,workspace):dest.write_bytes(b"corruption")
            with patch.object(C,"download_exact",side_effect=corrupt_download) as download:
                with self.assertRaisesRegex(ValueError,"readback mismatch"):
                    C.verify_published_checkpoint(selected,local,sha,local,root)
                download.assert_called_once()
            (root/"remote-checkpoint.readback").unlink()
            def exact_download(asset,dest,workspace):shutil.copyfile(local,dest)
            with patch.object(C,"download_exact",side_effect=exact_download) as download:
                C.verify_published_checkpoint(selected,local,sha,local,root)
                download.assert_called_once()
            self.assertFalse((root/"remote-checkpoint.readback").exists())
            selected["kind"]="delta";item["digest"]="sha256:"+sha
            with patch.object(C,"download_exact",side_effect=exact_download) as download:
                C.verify_published_checkpoint(selected,local,sha,local,root)
                download.assert_called_once()

    def test_retention_inventory_is_read_only_and_unknown_is_not_success(self):
        items=[{"name":"old","size":100},{"name":"new","size":200}]
        with patch.object(C,"release",return_value={"assets":items}),patch.object(C,"gh") as gh:
            result=C.report_retention_inventory()
            self.assertEqual(result["bytes"],300)
            self.assertEqual(result["assets"],2)
            self.assertFalse(result["delete_authorized"])
            gh.assert_not_called()
        with patch.object(C,"release",return_value={"assets":[{"size":None}]}):
            self.assertEqual(C.report_retention_inventory()["status"],"UNKNOWN")

    def test_select_latest_and_protect_anchors(self):
        def full(i,sha):return {"name":f"state-{i:020}-{sha*64}.sqlite.zst","size":100}
        def delta(i,sha):return {"name":f"state-delta-v2-{i:020}-"+sha*64+"-"+"b"*64+"-"+"c"*64+".zip","size":50}
        a=full(10,"a");d=delta(11,"a")
        self.assertEqual(G.select([a,d])["kind"],"delta")
        with self.assertRaises(ValueError):G.select([d])
        with self.assertRaises(ValueError):G.select([a,d,d])
        self.assertNotIn(a,G.rotation([a,d,full(12,"d"),full(13,"e")]))
    def test_raw_generation_over_release_limit_can_be_packed(self):
        # Metadata-only boundary regression; real bytes are verified by restore.
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);patchfile=root/"delta.zst";patchfile.write_bytes(b"fixture")
            a={"name":"state-00000000000000000010-"+"a"*64+".sqlite.zst","size":100}
            r=dict(schema=R.SCHEMA,block_size=4096,base_bytes=2*G.GIB+4096,
                   target_bytes=2*G.GIB+8192,base_sha256="b"*64,target_sha256="c"*64,
                   base_archive_bytes=100,base_archive_sha256="a"*64,
                   delta_bytes=patchfile.stat().st_size,delta_sha256=C.file_digest(patchfile))
            bundle=G.pack(root,11,a,r,patchfile)
            self.assertEqual(G.select([a,{"name":bundle.name,"size":bundle.stat().st_size}])["kind"],"delta")
            with self.assertRaises(ValueError):
                G.pack(root,12,a,{**r,"target_bytes":D.MAX_BLOCKS*4096+1},patchfile)
            with self.assertRaises(ValueError):
                G.pack(root,12,{**a,"size":2*G.GIB},{**r,"base_archive_bytes":2*G.GIB},patchfile)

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

    def test_multipart_manifest_last_and_exact_restore(self):
        from eaverse import checkpoint_multipart as M
        with tempfile.TemporaryDirectory() as d,patch.object(M,"headroom",return_value=10*M.GIB):
            root=Path(d);db=root/"source.sqlite"
            with sqlite3.connect(db) as con:
                con.execute("create table x(a)")
                con.execute("insert into x values(1)")
            remote=root/"remote";remote.mkdir();scratch=root/"scratch";scratch.mkdir()
            uploaded=[]
            def inventory(*,include_delta=False):
                return [{"name":p.name,"size":p.stat().st_size,"state":"uploaded","digest":"sha256:"+M.file_sha(p)} for p in remote.iterdir()]
            def upload(*args):
                self.assertEqual(args[:2],("release","upload"))
                p=Path(args[3]);shutil.copyfile(p,remote/p.name);uploaded.append(p.name)
                if G.multi.MANIFEST.fullmatch(p.name):self.assertTrue(all(G.multi.PART.fullmatch(n) for n in uploaded[:-1]))
                else:self.assertIsNone(G.select(inventory()))
                return ""
            def download(item,dest,workspace=None):shutil.copyfile(remote/item["name"],dest)
            with patch.object(C,"assets",side_effect=inventory),patch.object(C,"gh",side_effect=upload),patch.object(C,"download_exact",side_effect=download),patch.object(C,"repository",return_value="owner/repo"):
                C.publish_multipart(db,None,1,scratch)
            selected=G.select(inventory());self.assertEqual(selected["kind"],"multipart")
            self.assertTrue(G.multi.MANIFEST.fullmatch(uploaded[-1]))
            out=root/"out.sqlite"
            self.assertEqual(G.multi.restore_generation(selected,out,download,max_bytes=1024**2),M.file_sha(db))
            self.assertEqual(out.read_bytes(),db.read_bytes())
            with self.assertRaises(ValueError):G.multi.restore_generation({**selected,"parts":[]},root/"missing.sqlite",download,max_bytes=1024**2)
            self.assertFalse((root/"missing.sqlite").exists())
            self.assertEqual(G.rotation(inventory()),[])
