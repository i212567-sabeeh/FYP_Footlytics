"""Remove temporary outputs that a stopped process left behind."""

import logging
import os
import shutil
import time
from pathlib import Path

logger = logging.getLogger(__name__)

# Attempts delete their own temporaries on success or failure; only a killed
# process (power loss, out of memory, SIGKILL) leaves them. Running work writes
# far more often than this, so a day without any write means no owner remains.
STALE_AFTER_SECONDS = 24 * 60 * 60


def _newest_change(path: Path) -> float:
    """Latest modification time of the path or anything inside it.

    A directory's own time changes only when entries are added or removed, so a
    file still being written inside an old directory must keep it.
    """
    newest = path.lstat().st_mtime
    if path.is_dir() and not path.is_symlink():
        for root, directories, files in os.walk(path):
            for name in (*directories, *files):
                newest = max(newest, (Path(root) / name).lstat().st_mtime)
    return newest


def remove_stale_temporaries(
    storage_dir: Path, *, max_age: float = STALE_AFTER_SECONDS
) -> int:
    """Delete `.partial` outputs and upload temporaries untouched for max_age.

    Returns how many were removed. Published files are never candidates.
    """
    if not storage_dir.is_dir():
        return 0
    candidates = [
        *storage_dir.rglob("*.partial"),
        *storage_dir.glob("raw/matches/*/.temporary/*"),
    ]
    cutoff, removed = time.time() - max_age, 0
    for path in sorted(candidates):
        try:
            if not os.path.lexists(path) or _newest_change(path) > cutoff:
                continue  # Gone with a removed parent, or still in use.
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
            removed += 1
        except OSError:
            logger.warning("Could not remove stale temporary output %s", path.name)
    return removed
