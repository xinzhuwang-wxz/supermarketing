"""Cross-process file lock using operating-system ownership."""
from __future__ import annotations

import os
from pathlib import Path
import time


class FileLock:
    """OS-owned lock, released even when the process exits unexpectedly."""

    def __init__(self, path: Path):
        self.path = path
        self.stream = None

    def acquire(self, blocking: bool = True) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open("a+b")
        if os.name == "nt":
            import msvcrt
            self.stream.seek(0, os.SEEK_END)
            if not self.stream.tell():
                self.stream.write(b"0")
                self.stream.flush()
            while True:
                self.stream.seek(0)
                try:
                    msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
                    return True
                except OSError:
                    if not blocking:
                        self.close()
                        return False
                    time.sleep(0.05)
        else:
            import fcntl
            try:
                flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
                fcntl.flock(self.stream.fileno(), flags)
                return True
            except BlockingIOError:
                self.close()
                return False

    def close(self) -> None:
        if self.stream is not None:
            # Closing an OS file handle releases its lock on both platforms.
            self.stream.close()
            self.stream = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *_):
        self.close()
