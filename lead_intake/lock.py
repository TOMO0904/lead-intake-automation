"""A lock file so two scheduled runs never process the same rows at once."""

from __future__ import annotations

import os
import time
from pathlib import Path


class LockBusy(RuntimeError):
    pass


class RunLock:
    def __init__(self, path: str | Path, stale_after_minutes: int = 30) -> None:
        self.path = Path(path)
        self.stale_after = stale_after_minutes * 60
        self._held = False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                age = time.time() - self.path.stat().st_mtime
                if age > self.stale_after:  # left behind by a crashed run
                    self.path.unlink(missing_ok=True)
                    continue
                raise LockBusy(f"another run is in progress (lock file {self.path}, {age:.0f}s old)") from None
            with os.fdopen(fd, "w") as fh:
                fh.write(f"pid={os.getpid()} started={time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            self._held = True
            return
        raise LockBusy(f"could not take lock {self.path}")

    def release(self) -> None:
        if self._held:
            self.path.unlink(missing_ok=True)
            self._held = False

    def __enter__(self) -> "RunLock":
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()
