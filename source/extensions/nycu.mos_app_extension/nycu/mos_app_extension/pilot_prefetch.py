"""Bounded session cache for self-contained Pilot USDZ files (Linux)."""

import asyncio
import hashlib
import logging
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LOG = logging.getLogger(__name__)
CHUNK = 4 * 1024 * 1024


def _identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


class ScenePrefetch:
    """One worker owns all file operations. Only publish complete, verified copies."""

    def __init__(self, root, limit=2 << 30, reserve=10 << 30):
        self.root = Path(root)
        self.limit = limit
        self.reserve = reserve
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pilot-usdz")
        self.stop = threading.Event()
        self.pending = None
        self.folder = None
        self.lock = None
        self.active = None
        self.staged = None

    def _initialize(self):
        import fcntl

        if self.folder is not None:
            return
        if not self.root.is_absolute():
            raise ValueError("Pilot SSD directory must be absolute")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        # A separate namespace and a non-blocking lock prevent two apps evicting each other.
        folder = self.root / "e3dqa-pilot-usdz-v1"
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
            raise OSError("Pilot cache directory must be private")
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            marker = folder / ".pilot-slot-owner"
            if not marker.exists():
                if any(folder.iterdir()):
                    raise OSError("Refusing to adopt nonempty cache directory")
                with marker.open("x") as file:
                    file.write("E3DQA Pilot v1")
            if marker.is_symlink() or marker.read_text() != "E3DQA Pilot v1":
                raise OSError("Unknown cache owner")
            # Recover only our own slot names left by an interrupted session.
            for slot in ("0", "1"):
                for suffix in (".usdz", ".part"):
                    (folder / (slot + suffix)).unlink(missing_ok=True)
        except BaseException:
            os.close(fd)
            raise
        self.folder, self.lock = folder, fd

    def _copy(self, source):
        start = time.time()
        partial = None
        try:
            self._initialize()
            target = self.folder / ("1.usdz" if self.active == self.folder / "0.usdz" else "0.usdz")
            if target.exists() or target.with_suffix(".part").exists():
                raise OSError("Pilot SSD slot still occupied")
            used = self.active.stat().st_size if self.active else 0
            with source.open("rb") as src:
                ident = _identity(os.fstat(src.fileno()))
                size = ident[2]
                if size <= 0 or size + used > self.limit or shutil.disk_usage(self.folder).free < size + self.reserve:
                    raise OSError("Pilot SSD budget exceeded")
                partial = target.with_suffix(".part")
                digest = hashlib.sha256()
                with partial.open("xb") as dst:
                    # Reserve the space before the copy, including on filesystems with delayed allocation.
                    os.posix_fallocate(dst.fileno(), 0, size)
                    remaining = size
                    while remaining:
                        if self.stop.is_set():
                            return
                        data = src.read(min(remaining, CHUNK))
                        if not data:
                            raise OSError("Truncated USDZ")
                        digest.update(data)
                        dst.write(data)
                        remaining -= len(data)
                    dst.flush()
                    os.fsync(dst.fileno())
                if _identity(os.fstat(src.fileno())) != ident:
                    raise OSError("USDZ changed during preload")
            check = hashlib.sha256()
            with partial.open("rb") as local:
                while data := local.read(CHUNK):
                    if self.stop.is_set():
                        return
                    check.update(data)
            if check.digest() != digest.digest():
                raise OSError("USDZ verification failed")
            partial.replace(target)
            self.staged = (target, ident, _identity(target.stat()))
            LOG.info("Pilot SSD verified %d bytes in %.3fs", size, time.time() - start)
        except (OSError, ValueError, ImportError) as exc:
            LOG.warning("Pilot prefetch unavailable, using source: %s", exc)
        finally:
            if partial is not None:
                self._remove(partial)

    @staticmethod
    def _remove(path):
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            LOG.warning("Pilot cache cleanup failed: %s", exc)

    def schedule(self, source):
        if self.pending is None and not self.stop.is_set():
            self.pending = source
            self.worker.submit(self._copy, Path(source))

    def _select(self, source):
        if self.staged:
            path, original, local = self.staged
            try:
                if _identity(Path(source).stat()) == original and _identity(path.stat()) == local:
                    return str(path)
            except OSError as exc:
                LOG.warning("Pilot SSD revalidation failed: %s", exc)
        return source

    async def resolve(self, source):
        if source != self.pending:
            return source
        return await asyncio.get_running_loop().run_in_executor(self.worker, self._select, source)

    def _retire(self, opened):
        if self.active:
            self._remove(self.active)
        self.active = None
        if self.staged:
            path = self.staged[0]
            if str(path) == opened:
                self.active = path
            else:
                self._remove(path)
            self.staged = None

    def opened(self, path):
        # The previous stage must remain readable until Kit has switched stages.
        self.pending = None
        self.worker.submit(self._retire, path)

    def _cleanup(self):
        self._retire(None)
        if self.lock is not None:
            os.close(self.lock)
            self.lock = None

    def close(self):
        if not self.stop.is_set():
            self.stop.set()
            self.worker.submit(self._cleanup)
            self.worker.shutdown(wait=False)
