"""Automate the live Pilot with synthetic input and record the Kit swapchain.
Set DEMO_LANG to zh-TW or en and VIDEO_OUT to an empty directory.
"""

import asyncio
import ctypes
import gc
import json
import os
import subprocess
import time
import traceback
from pathlib import Path

import carb.input as ci
import omni.appwindow
import omni.kit.app
import omni.kit.renderer.capture as capture
import omni.usd
from nycu.mos_app_extension import MosAppExtension
from pxr import Gf

APP = omni.kit.app.get_app()
OUT = Path(os.environ["VIDEO_OUT"])

now = time.perf_counter


def log(event, **fields):
    status = Path("/proc/self/status").read_text().splitlines()
    mem = {
        line.split(":")[0]: int(line.split()[1]) / 1024
        for line in status
        if line.startswith(("VmRSS:", "VmHWM:", "VmSwap:"))
    }
    item = dict(event=event, epoch=time.time(), pid=os.getpid(), **mem, **fields)
    print("BENCH", json.dumps(item), flush=True)
    with (OUT / "events.jsonl").open("a") as f:
        f.write(json.dumps(item) + "\n")


async def wait(n=1):
    for _ in range(n):
        await APP.next_update_async()


class Observer:
    """Request rendered Kit frames for the optional demo recorder."""

    def __init__(self):
        self.capture = capture.acquire_renderer_capture_interface()
        self.requests = 0
        self.row = None
        self.errors = 0
        self.get_ptr = ctypes.pythonapi.PyCapsule_GetPointer
        self.get_ptr.argtypes = (ctypes.py_object, ctypes.c_char_p)
        self.get_ptr.restype = ctypes.c_void_p

    def request(self):
        self.requests += 1
        # Readbacks can complete out of order. Keep the original update's ID
        # and timestamp separately from the asynchronous delivery timestamp.
        seq, requested = self.requests, now()
        self.capture.capture_next_frame_swapchain_callback(
            lambda *args: self.read(seq, requested, *args)
        )


async def drive(vp, phase):
    """Exercise the existing mouse + W bindings via Kit's input provider."""
    window = omni.appwindow.get_default_app_window()
    provider = ci.acquire_input_provider()
    me, ke = ci.MouseEventType, ci.KeyboardEventType

    def mouse(event, x):
        provider.buffer_mouse_event(window.get_mouse(), event, (x / 960, 0.5), 0, (x, 320))

    def key(event):
        provider.buffer_keyboard_key_event(window.get_keyboard(), event, ci.KeyboardInput.W, 0)

    inputs = ci.acquire_input_interface()
    initial = vp.view.GetInverse().ExtractRotationMatrix()
    mouse(me.MOVE, 480)
    await wait(5)
    assert tuple(inputs.get_mouse_coords_pixel(window.get_mouse())) == (480, 320)
    try:
        mouse(me.RIGHT_BUTTON_DOWN, 480)
        await wait(5)
        if phase != "during":
            for step in range(1, 36):
                mouse(me.MOVE, 480 + step * (1 if phase == "before" else -1))
                await asyncio.sleep(0.029)
        mouse(me.MOVE, 495 if phase != "after" else 440)
        await wait(5)
        assert inputs.get_mouse_value(window.get_mouse(), ci.MouseInput.RIGHT_BUTTON)
        start = vp.view.GetInverse().ExtractTranslation()
        key(ke.KEY_PRESS)
        await wait(3)
        # Continue the right drag while W is down so Kit polls flight input.
        mouse(me.MOVE, 501 if phase != "after" else 434)
        await wait(5)
        assert inputs.get_keyboard_value(window.get_keyboard(), ci.KeyboardInput.W)
        await asyncio.sleep(0.08)
    finally:
        key(ke.KEY_RELEASE)
        await wait(3)
        mouse(me.RIGHT_BUTTON_UP, 495)
    await asyncio.sleep(0.5)
    end = vp.view.GetInverse().ExtractTranslation()
    distance = (end - start).GetLength()
    rotated = not Gf.IsClose(initial, vp.view.GetInverse().ExtractRotationMatrix(), 1e-5)
    print(f"{phase} rotated={rotated}", flush=True)
    print(f"{phase} travel={distance:.6f} from={start} to={end}", flush=True)
    return distance, rotated


async def screenshot(tag):
    path = OUT / (tag + ".png")
    capture.acquire_renderer_capture_interface().capture_next_frame_swapchain(str(path))
    for _ in range(600):
        await wait()
        if path.exists() and path.stat().st_size:
            break
    assert path.exists()
    await wait(3)
    log("snapshot", tag=tag, size=path.stat().st_size)


class Recorder(Observer):
    def read(self, seq, requested, buf, size, width, height, fmt):
        if seq == 1:
            print("MOVIE FORMAT", fmt, width, height, flush=True)
        assert (width, height) == (960, 640)
        self.buffers[seq] = (requested, ctypes.string_at(self.get_ptr(buf, None), size))

    async def record(self):
        self.buffers = {}
        self.active = True
        last = 0
        log("recording", clock=now())
        while self.active:
            if now() - last >= 0.045:
                last = now()
                if self.requests >= 9000:
                    raise RuntimeError("Demo capture exceeded its frame budget")
                self.request()
            await wait()
        await wait(25)
        assert len(self.buffers) == self.requests
        with (OUT / "times").open("x") as f:
            for k in sorted(self.buffers):
                print(k, self.buffers[k][0], file=f)
        log("recorded", count=self.requests)


def encode(buffers):
    import bisect

    ts = [buffers[k][0] for k in range(1, len(buffers) + 1)]
    assert ts == sorted(ts)
    args = [
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-f",
        "rawvideo",
        "-pixel_format",
        "rgba",
        "-video_size",
        "960x640",
        "-framerate",
        "30",
        "-i",
        "-",
        "-c:v",
        "libx264",
        "-threads",
        "8",
        "-crf",
        "15",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(OUT / "Pilot-demo.mp4"),
    ]
    p = subprocess.Popen(args, stdin=subprocess.PIPE)
    for j in range(int((ts[-1] - ts[0]) * 30) + 1):
        p.stdin.write(buffers[bisect.bisect_right(ts, ts[0] + j / 30)][1])
    p.stdin.close()
    assert p.wait() == 0
    log("encoded", duration=ts[-1] - ts[0], longest_capture=max(b - a for a, b in zip(ts, ts[1:])))


LANG = os.environ["DEMO_LANG"]


async def tap(key=ci.KeyboardInput.ENTER):
    provider = ci.acquire_input_provider()
    device = omni.appwindow.get_default_app_window().get_keyboard()
    for kind in (ci.KeyboardEventType.KEY_PRESS, ci.KeyboardEventType.KEY_RELEASE):
        provider.buffer_keyboard_key_event(device, kind, key, 0)
        await wait(4)


async def until(predicate, pilot, timeout=100):
    end = now() + timeout
    while not predicate():
        if pilot.failed or now() > end:
            raise RuntimeError(f"Pilot state not reached, page={pilot.page}, failed={pilot.failed}")
        await wait()


async def onboarding(p):
    assert LANG in ("zh-TW", "en") and p.page == 0
    await screenshot("00-language")
    await asyncio.sleep(1.8)
    p._choose(LANG)
    await wait(10)
    assert not p.next_button.enabled
    await asyncio.sleep(0.65)
    for char in "Demo 01":
        p.name.set_value(p.name.get_value_as_string() + char)
        await asyncio.sleep(0.14)
    for page in range(1, 7):
        await wait(10)
        assert p.page == page
        if page in (3, 4):
            assert p.example is None and p.next_button.enabled
            assert p.next_button.text == ("觀看範例" if LANG == "zh-TW" else "View example")
            await screenshot(f"0{page}-definition")
            await asyncio.sleep(5)
            assert p.page == page and p.example is None
            await click(p.next_button)
            await until(lambda: p.example is not None, p)
        if page in (3, 4, 6):
            example = p.example
            assert not example.revealed and not example.next.enabled
            for stage in ("observe", "reveal"):
                await until(lambda: example.frames is not None or example.failed, p)
                assert not example.failed and len(example.frames) == 704 * 312 * 4 * 144
                await asyncio.sleep(3.1)
                assert all(bool(c.text) == (stage == "reveal") for c in example.captions)
                await screenshot(f"0{page}-{stage}")
                await until(lambda: example.task is None, p)
                assert example.next.enabled and example.replay.enabled
                log("example", page=page, stage=stage, lang=LANG, clip=example.clip)
                await asyncio.sleep(1.2)
                await click(example.next)
            continue
        assert p.next_button.enabled and p.example is None
        log("onboarding", page=page, lang=LANG)
        await screenshot(f"0{page}-tutorial")
        await asyncio.sleep([0, 1.1, 4, 3.6, 3.6, 3.6][page])
        p._advance()

    await until(lambda: p.page == 7 and p.next_button is not None, p)
    await wait(12)
    await screenshot("07-guide")
    await asyncio.sleep(8)
    await click(p.next_button)
    await until(lambda: p.check is not None and p.check.task is not None, p)
    check = p.check
    assert not check.next.enabled and not check.scores
    check.proceed()
    assert check.phase == "watch"
    await asyncio.sleep(4)
    await screenshot("07-watch")
    await until(lambda: check.task is None, p)
    assert check.watched and check.next.enabled
    await asyncio.sleep(1)
    await click(check.next)
    await wait(10)
    assert check.phase == "rating" and not check.submit.enabled
    await screenshot("07-rate")
    await asyncio.sleep(3)
    for key in "EFC":
        assert list(check.controls[key]) == [1, 2, 3, 4, 5, None]
    if LANG == "en":
        await click(check.controls["E"][None])
        check.reveal()
        assert check.phase == "rating" and not check.submit.enabled
        await click(check.replay)
        await until(lambda: check.task is not None, p)
        await until(lambda: check.task is None, p)
        await click(check.next)
        await wait(10)
        assert check.scores == {"E": None} and not check.submit.enabled
        log("check_replay_preserved")
    for key, value in zip("EFC", (3, 4, 4)):
        await click(check.controls[key][value])
        await asyncio.sleep(.9)
        assert check.submit.enabled == (key == "C")
    await screenshot("07-answered")
    await asyncio.sleep(1)
    await click(check.submit)
    await wait(12)
    assert check.phase == "feedback" and not check.scores and p.practice is None
    assert not list(OUT.glob("practice/*/*.json"))
    await screenshot("07-feedback")
    log("check_done", lang=LANG, frames=288)
    await asyncio.sleep(12)
    await click(check.next)


async def click(control):
    x = int(control.screen_position_x + control.computed_width / 2)
    y = int(control.screen_position_y + control.computed_height / 2)
    window = omni.appwindow.get_default_app_window()
    provider = ci.acquire_input_provider()
    me = ci.MouseEventType
    for kind in (me.MOVE, me.LEFT_BUTTON_DOWN, me.LEFT_BUTTON_UP):
        provider.buffer_mouse_event(window.get_mouse(), kind, (x / 960, y / 640), 0, (x, y))
        await wait(5)


async def practice(p, session):
    await until(lambda: p.practice is not None, p)
    flow = p.practice
    assert not p.window.visible and flow.zh == (LANG == "zh-TW")
    for n, (mode, path) in enumerate(flow.items, 1):
        await until(lambda: flow.n == n and flow.phase == "loading", p)
        log("loading", item=n, mode=mode)
        await tap()
        assert flow.phase == "loading" and flow.action is None
        await screenshot(f"{n}-loading")
        await until(lambda: flow.allowed == ("start",), p)
        assert (
            p.session_id == session and p.language == LANG and p.name.get_value_as_string() == "Demo 01"
        )
        assert flow.phase == "ready" and tuple(flow.display.size) == (832, 480)
        assert tuple(flow.vp.frame_info["resolution"]) == (832, 480)
        assert abs(flow.vp.projection[0][0] - 1) < 0.001
        await wait(10)
        await screenshot(f"{n}-ready")
        log("prepared", item=n, mode=mode, early_ignored=True, canvas=list(flow.display.size))
        await asyncio.sleep(2.5)
        assert flow.phase == "ready" and flow.allowed == ("start",)
        await tap()
        for replay in range(2 if n == 2 else 1):
            await until(lambda: flow.phase == "active" and flow.replays == replay, p)
            log("active", item=n, mode=mode, replay=replay)
            t = now()
            await asyncio.sleep(0.55)
            await screenshot(f"{n}-active-{replay}")
            pose = flow.vp.view
            video = mode == "video"
            distance, rot = await drive(flow.vp, "during" if video else "before")
            if video:
                await tap()
                assert flow.phase == "active" and not rot and distance < 1e-5
                await until(lambda: "next" in flow.allowed, p)
                assert flow.played[-1] == (n, replay, 600)
                assert Gf.IsClose(pose, flow.vp.view, 1e-5)
                log("played", item=n, replay=replay, elapsed=now() - t, frames=600)
            else:
                assert rot and distance > 0.01
                await screenshot(f"{n}-moved")
                log("navigation", item=n, distance=distance, rotated=rot)
                await asyncio.sleep(1.4)
                await tap()
                await until(lambda: "next" in flow.allowed, p)
            await wait(8)
            assert flow.phase == "confirm"
            await screenshot(f"{n}-confirm-{replay}")
            await asyncio.sleep(1.9)
            again = n == 2 and replay == 0
            assert flow.phase == "confirm"
            log("confirm", item=n, replay=again)
            await tap(ci.KeyboardInput.SPACE if again else ci.KeyboardInput.ENTER)
        await until(lambda: flow.allowed == ("submit",), p)
        await wait(10)
        assert not flow.submit.enabled and not flow.scores
        await screenshot(f"{n}-rating")
        await tap()
        choices = (3, 4, 2) if mode == "interactive" else (
            (None, 2, 3) if n % 2 == 0 else (2, None, None))
        expected = [1, 2, 3, 4, 5] + ([None] if mode == "video" else [])
        assert all(list(flow.controls[k]) == expected for k in "EFC")
        anchors = ("非常差", "差", "普通", "好", "非常好") if flow.zh else (
            "Bad", "Poor", "Fair", "Good", "Excellent")
        for row in flow.controls.values():
            for i, anchor in enumerate(anchors, 1):
                assert row[i].text == f"{i}  {anchor}"
            if mode == "video":
                assert row[None].text == ("無法判定" if flow.zh else "Unable to judge")
        await click(flow.controls["E"][1])
        assert flow.scores == {"E": 1} and not flow.submit.enabled
        for key, value in zip("EFC", choices):
            await asyncio.sleep(0.55)
            await click(flow.controls[key][value])
            assert flow.scores[key] == value
        assert flow.submit.enabled
        await screenshot(f"{n}-filled")
        await asyncio.sleep(1)
        if os.environ.get("PILOT_TEST_SAVE_FAILURE") == "1" and n == 1:
            # An existing regular file cannot be used as a directory.
            destination = os.environ["PILOT_RATING_DIR"]
            os.environ["PILOT_RATING_DIR"] = str(OUT / "events.jsonl")
            try:
                await click(flow.submit)
                await until(lambda: flow.submit.enabled and flow.status.text.startswith(
                    "未儲存" if flow.zh else "Not saved"), p, 10)
                assert flow.phase == "rating" and flow.scores == dict(zip("EFC", choices))
                await screenshot("retry-after-failure")
                await asyncio.sleep(1.5)
            finally:
                os.environ["PILOT_RATING_DIR"] = destination
        await click(flow.submit)
        await until(lambda: flow.allowed == ("continue",), p, 15)
        record = json.loads(flow.saved_path.read_text())
        assert record["questionnaire"] == "efc-v3-rehearsal-4"
        assert record["scores"] == dict(zip("EFC", choices)) and record["session_id"] == session
        assert record["unable_to_judge"] == [k for k, v in zip("EFC", choices) if v is None]
        assert record["asset"] == path and record["phase"] == "practice" and record["mode"] == mode
        assert record["language"] == LANG and record["replays"] == flow.replays
        log("saved", item=n, mode=mode, scores=record["scores"])
        await screenshot(f"{n}-saved")
        await asyncio.sleep(1.4)
        await click(flow.submit)
    await until(lambda: p.page == 8 and p.practice_task is None, p)
    await wait(12)
    assert p.window.visible and p.practice is None and p.session_id == session
    await screenshot("08-complete")
    log("finished", lang=LANG, plays=flow.played)
    await asyncio.sleep(2.4)


async def run():
    try:
        await wait(80)
        ext = next(o for o in gc.get_objects() if isinstance(o, MosAppExtension))
        p = ext._pilot
        session = p.session_id
        assert not ext._participant and not ext._scenes and ext._prompt_win is None
        cam = Recorder()
        task = asyncio.ensure_future(cam.record())
        await wait(5)
        await onboarding(p)
        await practice(p, session)
        cam.active = False
        await task
        p._restart()
        await wait(12)
        assert p.page == 0 and p.session_id != session and not p.name.get_value_as_string()
        assert not ext._participant and not ext._scenes and not ext._scoring_win
        await asyncio.to_thread(encode, cam.buffers)
        log("complete", lang=LANG)
        APP.post_quit()
    except Exception:
        traceback.print_exc()
        APP.post_quit(1)


asyncio.ensure_future(run())
