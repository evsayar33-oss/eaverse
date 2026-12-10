"""Keep only the best completed local checkpoint encoding during comparison."""
from pathlib import Path


class ArchiveCandidates:
    def __init__(self):
        self.sizes = {}
        self.best = None
        self.best_label = None
        self.max_completed_candidate_bytes = 0

    def add(self, label, source, target, encoder, limit):
        target = Path(target)
        if label in self.sizes or target.exists() or target.is_symlink():
            raise FileExistsError(target)
        try:
            encoder(source, target, limit)
            size = target.stat().st_size
            if not 0 < size <= limit:
                raise OSError('candidate size outside measured capacity')
        except BaseException:
            # Only a newly generated local comparison file may be removed.
            target.unlink(missing_ok=True)
            raise
        previous = self.sizes[self.best_label] if self.best_label is not None else 0
        self.max_completed_candidate_bytes = max(self.max_completed_candidate_bytes, previous + size)
        self.sizes[label] = size
        if self.best is None or size < previous:
            if self.best is not None:
                self.best.unlink()
            self.best, self.best_label = target, label
        else:
            target.unlink()
        return self.best
