from __future__ import annotations

import errno
import os
from pathlib import Path
from typing import BinaryIO

import psutil


class AlreadyRunningError(RuntimeError):
    """Another process holds the daemon lock."""


def _lock(handle: BinaryIO) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle: BinaryIO) -> None:
    handle.seek(0)
    if os.name == "nt":
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class PidFile:
    """A numeric PID file protected by a persistent OS-locked sidecar.

    Never unlink the lock: replacing its inode lets two processes lock different
    files at the same path. The kernel releases the lock even after a crash.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self._lock_handle: BinaryIO | None = None
        self._pid_handle: BinaryIO | None = None
        self._owner_pid: int | None = None

    def acquire(self) -> None:
        if self._lock_handle is not None:
            raise RuntimeError("This PID lock is already acquired")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = self.lock_path.open("a+b")
        try:
            _lock(handle)
        except OSError as exc:
            handle.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise AlreadyRunningError("Screen Usage Tracker is already running") from exc
            raise
        self._lock_handle = handle
        try:
            self._pid_handle = self.path.open("a+b")
            self._owner_pid = os.getpid()
            self._pid_handle.seek(0)
            self._pid_handle.truncate()
            self._pid_handle.write(str(self._owner_pid).encode("ascii"))
            self._pid_handle.flush()
        except BaseException:
            self.release()
            raise

    def write(self) -> None:
        """Compatibility alias; writing now also acquires the instance lock."""
        self.acquire()

    def read(self) -> int | None:
        try:
            pid = int(self.path.read_text(encoding="utf-8").strip())
            return pid if pid > 0 else None
        except (OSError, UnicodeError, ValueError):
            return None

    def running_pid(self) -> int | None:
        """Require both a held OS lock and a live process; stale PIDs are idle."""
        pid = self.read()
        if pid is None:
            return None
        if self._lock_handle is None:
            try:
                handle = self.lock_path.open("r+b")
            except FileNotFoundError:
                return None
            with handle:
                try:
                    _lock(handle)
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                else:
                    _unlock(handle)
                    return None
        try:
            process = psutil.Process(pid)
            if process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                return pid
        except psutil.AccessDenied:
            # A locked file and an existing process are still evidence of life.
            return pid
        except psutil.NoSuchProcess:
            pass
        return None

    def release(self) -> None:
        if self._lock_handle is None:
            return
        try:
            if self._pid_handle is not None:
                try:
                    self._pid_handle.seek(0)
                    content = self._pid_handle.read().strip()
                    if content == str(self._owner_pid).encode("ascii"):
                        self._pid_handle.seek(0)
                        self._pid_handle.truncate()
                        self._pid_handle.flush()
                finally:
                    self._pid_handle.close()
        finally:
            try:
                _unlock(self._lock_handle)
            finally:
                self._lock_handle.close()
                self._lock_handle = None
                self._pid_handle = None
                self._owner_pid = None

    def remove(self) -> None:
        """Only release resources owned by this instance; never unlink a file."""
        self.release()

    def __enter__(self) -> PidFile:
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()
