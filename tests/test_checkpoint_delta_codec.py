import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from eaverse.checkpoint_delta_codec import reader, writer, recompress_smaller


@unittest.skipUnless(shutil.which('zstd'), 'requires zstd CLI')
class CodecTests(unittest.TestCase):
    def test_exact_stream_roundtrip(self):
        data = (b'changed page\x00' * 4096 + bytes(range(256))) * 10
        with tempfile.TemporaryDirectory() as tmp:
            for codec in ('gzip', 'zstd'):
                path = Path(tmp)/codec
                with path.open('xb') as raw, writer(raw, codec, 1024*1024) as out:
                    out.write(data[:123]); out.write(data[123:])
                with reader(path, codec) as src:
                    self.assertEqual(src.read(), data)

    def test_recompression_preserves_concatenated_stream_exactly(self):
        data=bytes(range(256))*4096
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"patch.zst"
            frame=subprocess.check_output(["zstd","-q","-1","-c"],input=data)
            path.write_bytes(frame*10)
            before=path.stat().st_size
            proof=recompress_smaller(path,max_raw_bytes=len(data)*10,min_bytes=0)
            self.assertEqual(proof["status"],"SELECTED")
            self.assertLessEqual(path.stat().st_size,before*95//100)
            with reader(path,"zstd") as src:self.assertEqual(src.read(),data*10)
            self.assertFalse(path.with_name(path.name+".recompressed").exists())

    def test_recompression_failure_keeps_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"patch.zst";original=b"invalid compressed delta"*1000
            path.write_bytes(original)
            proof=recompress_smaller(path,max_raw_bytes=100000,min_bytes=0)
            self.assertEqual(proof["status"],"FALLBACK_ORIGINAL")
            self.assertEqual(path.read_bytes(),original)
            self.assertFalse(path.with_name(path.name+".recompressed").exists())

    def test_zstd_output_limit_and_corrupt_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'patch.zst'
            with self.assertRaises((ValueError, BrokenPipeError)):
                with path.open('xb') as raw, writer(raw, 'zstd', 1) as out:
                    out.write(bytes(range(256))*100)
            self.assertLessEqual(path.stat().st_size, 1)
            path.write_bytes(b'not zstd')
            with self.assertRaisesRegex(ValueError, 'decode failure'):
                with reader(path, 'zstd') as src:
                    src.read()


if __name__ == '__main__':
    unittest.main()
