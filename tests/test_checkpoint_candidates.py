import tempfile
import unittest
from pathlib import Path
from eaverse.checkpoint_candidates import ArchiveCandidates


class ArchiveCandidatesTests(unittest.TestCase):
    def test_best_only_exact_tie_order_and_peak(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp); pool = ArchiveCandidates(); original = p/'source'; original.write_bytes(b'original')
            for i, size in enumerate((100, 80, 90, 80, 20)):
                def encode(src, dst, limit):
                    self.assertEqual(src.read_bytes(), b'original')
                    dst.write_bytes(bytes([i])*size)
                pool.add(str(i), original, p/str(i), encode, 1000)
                self.assertEqual(set(p.iterdir()), {original, pool.best})
                self.assertEqual(pool.best_label, min(pool.sizes, key=pool.sizes.get))
            self.assertEqual(pool.best.read_bytes(), bytes([4])*20)
            self.assertEqual(pool.max_completed_candidate_bytes, 180)
            self.assertEqual(len(pool.sizes), 5)

    def test_failed_or_over_budget_candidate_preserves_winner(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp); pool = ArchiveCandidates(); source = p/'source'; source.write_bytes(b'source')
            pool.add('ok', source, p/'ok', lambda s,t,l:t.write_bytes(b'ok'), 4)
            def bad(s,t,l):
                t.write_bytes(b'partial')
                raise OSError('encoder failed')
            for encoder in (bad, lambda s,t,l:t.write_bytes(b'oversize')):
                with self.assertRaises(OSError):pool.add('bad', source, p/'bad', encoder, 4)
                self.assertFalse((p/'bad').exists())
                self.assertEqual(pool.best.read_bytes(), b'ok')
            self.assertEqual(pool.sizes, {'ok':2})

    def test_preexisting_file_and_duplicate_label_never_removed(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp); pool = ArchiveCandidates(); source = p/'source'; source.write_bytes(b'evidence')
            encode = lambda s,t,l:t.write_bytes(b'valid')
            with self.assertRaises(FileExistsError):pool.add('x', source, source, encode, 100)
            pool.add('x', source, p/'best', encode, 100)
            with self.assertRaises(FileExistsError):pool.add('x', source, p/'other', encode, 100)
            self.assertEqual(source.read_bytes(), b'evidence')
            self.assertEqual(pool.best.read_bytes(), b'valid')

if __name__ == '__main__':unittest.main()
