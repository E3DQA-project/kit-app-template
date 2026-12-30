"""File lifecycle and fallback tests. No Kit runtime is required."""
import asyncio
import pathlib
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from pilot_prefetch import ScenePrefetch


class ScenePrefetchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = pathlib.Path(temp.name)
        self.source = self.root / "a.usdz"
        self.source.write_bytes(b"verified")
        self.second = self.root / "b.usdz"
        self.second.write_bytes(b"another")
        self.cache = self.new_cache()

    def new_cache(self, **kw):
        cache = ScenePrefetch(self.root / "cache", **kw)
        self.addCleanup(cache.worker.shutdown)
        self.addCleanup(cache.close)
        return cache

    async def ready(self, cache, source):
        cache.schedule(str(source))
        return pathlib.Path(await cache.resolve(str(source)))

    async def test_retains_active_until_switch_and_cleans(self):
        a = await self.ready(self.cache, self.source)
        self.assertNotEqual(a, self.source)
        self.cache.opened(str(a))
        b = await self.ready(self.cache, self.second)
        self.assertNotEqual(a, b)
        self.assertEqual(a.read_bytes(), b"verified")
        self.assertEqual(b.read_bytes(), b"another")
        self.cache.opened(str(b))
        c = await self.ready(self.cache, self.source)
        self.assertEqual(a, c)
        self.cache.close()
        self.cache.worker.shutdown()
        self.assertFalse(a.exists() or b.exists())
        self.assertEqual(self.source.read_bytes(), b"verified")

    async def test_source_replacement(self):
        local = await self.ready(self.cache, self.source)
        self.source.write_bytes(b"replaced")
        self.assertEqual(await self.cache.resolve(str(self.source)), str(self.source))
        self.assertEqual(local.read_bytes(), b"verified")

    async def test_local_damage(self):
        local = await self.ready(self.cache, self.source)
        local.write_bytes(b"bad")
        self.assertEqual(await self.cache.resolve(str(self.source)), str(self.source))

    async def test_combined_budget(self):
        cache = self.new_cache(limit=12)
        a = await self.ready(cache, self.source)
        cache.opened(str(a))
        self.assertEqual(await self.ready(cache, self.second), self.second)
        self.assertTrue(a.exists())

    async def test_insufficient_space(self):
        self.assertEqual(await self.ready(self.new_cache(reserve=1 << 60), self.source), self.source)

    async def test_other_session_cannot_evict(self):
        a = await self.ready(self.cache, self.source)
        self.assertEqual(await self.ready(self.new_cache(), self.second), self.second)
        self.assertEqual(a.read_bytes(), b"verified")

    async def test_unowned_directory(self):
        foreign = self.cache.root / "e3dqa-pilot-usdz-v1"
        foreign.mkdir(parents=True, mode=0o700)
        (foreign / "0.usdz").write_bytes(b"unrelated")
        self.assertEqual(await self.ready(self.cache, self.source), self.source)
        self.assertEqual((foreign / "0.usdz").read_bytes(), b"unrelated")

    async def test_cancel_during_copy(self):
        entered, release = threading.Event(), threading.Event()

        def block(*args):
            entered.set()
            release.wait(5)

        with patch("pilot_prefetch.os.posix_fallocate", block):
            self.cache.schedule(str(self.source))
            self.assertTrue(await asyncio.to_thread(entered.wait, 3))
            self.cache.close()
            release.set()
            self.cache.worker.shutdown()
        self.assertFalse(list(self.cache.root.rglob("*.part")))
        self.assertFalse(list(self.cache.root.rglob("*.usdz")))

    async def test_copy_error(self):
        with patch("pilot_prefetch.os.posix_fallocate", side_effect=OSError("disk full")):
            self.assertEqual(await self.ready(self.cache, self.source), self.source)
        self.assertFalse(list(self.cache.root.rglob("*.part")))

    async def test_stale_slot_recovery(self):
        old = await self.ready(self.cache, self.source)
        self.cache.close()
        self.cache.worker.shutdown()
        old.with_suffix(".part").write_bytes(b"interrupted")
        self.assertNotEqual(await self.ready(self.new_cache(), self.second), self.second)
        self.assertFalse(old.with_suffix(".part").exists())
