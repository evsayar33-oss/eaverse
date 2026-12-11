import tempfile
import unittest
from pathlib import Path
from eaverse import checkpoint_delta_publication as p


class PublicationTests(unittest.TestCase):
    def manifest(self, delta):
        return {'schema':p.SCHEMA,'anchor':{'name':'state-00000000000000000001-'+'a'*64+'.sqlite.zst','bytes':1000},
                'target':{'name':'state-00000000000000000002-'+'b'*64+'.sqlite.zst','bytes':1000},
                'receipt':{'schema':'EAVERSE.checkpoint.delta.v1','block_size':4096,'base_archive_bytes':1000,'base_bytes':4000,
                           'base_archive_sha256':'a'*64,'base_sha256':'c'*64,'target_bytes':4000,'target_sha256':'d'*64,
                           'delta_bytes':delta.stat().st_size,'delta_sha256':p.digest(delta)}}

    def test_roundtrip_pins_and_tamper(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);d=root/'delta';d.write_bytes(b'delta evidence');m=self.manifest(d)
            bundle=p.pack_bundle(root,m,d);out=root/'out'
            self.assertEqual(p.read_bundle(bundle,out),m)
            self.assertEqual(out.read_bytes(),d.read_bytes())
            self.assertEqual(p.protected_full_hashes([{'name':bundle.name}]),{'a'*64,'b'*64})
            with self.assertRaises(FileExistsError):p.read_bundle(bundle,out)
            bundle.write_bytes(bundle.read_bytes()+b'x')
            with self.assertRaises(ValueError):p.read_bundle(bundle,root/'bad')
            self.assertFalse((root/'bad').exists())

    def test_no_benefit_or_invalid_anchor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);d=root/'delta';d.write_bytes(b'x'*601);m=self.manifest(d)
            with self.assertRaisesRegex(ValueError,'40 percent'):p.pack_bundle(root,m,d)
            m['receipt']['base_archive_sha256']='f'*64
            with self.assertRaisesRegex(ValueError,'anchor pin'):p.validate_manifest(m)

    def test_malformed_or_multiple_pilot_names_fail_closed(self):
        with self.assertRaises(ValueError):p.protected_full_hashes([{'name':p.PREFIX+'invalid.zip'}])
        name=p.PREFIX+'a'*64+'-'+'b'*64+'-'+'c'*64+'.zip'
        with self.assertRaises(ValueError):p.protected_full_hashes([{'name':name},{'name':name}])
        self.assertEqual(p.protected_full_hashes([{'name':'ordinary.zip'}]),set())

    def test_pair_uses_latest_and_two_publications_per_run(self):
        def item(n,sha,suffix='zst'):
            return {'name':f'state-{n:020}-{sha*64}.sqlite.{suffix}','size':1000,'state':'uploaded'}
        a,b,c=item(7,'a'),item(8,'b'),item(9,'c')
        self.assertEqual(p.choose_pair([a,b]),(a,b))
        self.assertEqual(p.choose_pair([c,b,a]),(b,c))
        self.assertIsNone(p.choose_pair([b,a,item(10,'d','gz')]))
        self.assertIsNone(p.choose_pair([b,a,item(10,'d')]))
        self.assertIsNone(p.choose_pair([a,b,{'name':p.PREFIX+'a'*64+'-'+'b'*64+'-'+'c'*64+'.zip'}]))

if __name__=='__main__':unittest.main()
