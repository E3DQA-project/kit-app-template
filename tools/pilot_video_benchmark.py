"""Isolated CFR playback benchmark for the two December E3DQA route previews.

Use a fresh Kit process, e.g. VIDEO_OUT=$(mktemp -d) ./run_pilot.sh --no-window \
  --/app/window/width=960 --/app/window/height=640 --exec "$PWD/tools/pilot_video_benchmark.py"
VIDEO_AUDIT=1 adds a frame ID in padding above the unscaled image and reads back
the Kit swapchain. Do not equate either measurement with physical display scanout.
"""
import asyncio
import ctypes
import gc
import json
import os
from pathlib import Path
import statistics
import subprocess
import time
import traceback

import carb.input as ci
import omni.appwindow
import omni.kit.app
import omni.kit.renderer.capture as capture
import omni.ui as ui
import omni.usd
from omni.kit.viewport.utility import get_active_viewport_window
from pxr import Gf, UsdGeom, UsdLux
from nycu.mos_app_extension import MosAppExtension

APP = omni.kit.app.get_app()
OUT = Path(os.environ["VIDEO_OUT"])
AUDIT = os.getenv("VIDEO_AUDIT") == "1"
ROOT = Path("/mnt/NAS/pierce/E3DQA_dataset/kit-route-preview-results")
CLIPS = {
    "matrix": ROOT / "20261214-t_f9c8ac34/r3/orbit-tangent.mp4",
    "lyra": ROOT / "20261214-lyra-t_37f9dcfc/full/adapted-zigzag.mp4",
}
WIDTH, HEIGHT, FPS, COUNT = 832, 480, 24, 600
ROWS = HEIGHT + (16 if AUDIT else 0)
SIZE = WIDTH * ROWS * 4
now = time.perf_counter


def log(event, **fields):
    status = Path("/proc/self/status").read_text().splitlines()
    mem = {line.split(":")[0]: int(line.split()[1]) / 1024 for line in status
           if line.startswith(("VmRSS:", "VmHWM:", "VmSwap:"))}
    item = dict(event=event, epoch=time.time(), pid=os.getpid(), **mem, **fields)
    print("BENCH", json.dumps(item), flush=True)
    with (OUT / "events.jsonl").open("a") as f:
        f.write(json.dumps(item) + "\n")


def decode(path):
    # Use the existing smoke test's predecode strategy, one clip at a time.
    info = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
        "stream=width,height,nb_frames,r_frame_rate:frame=best_effort_timestamp_time",
        "-of", "json", str(path)], timeout=45))
    stream = info["streams"][0]
    pts = [float(f["best_effort_timestamp_time"]) for f in info["frames"]]
    if ((stream["width"], stream["height"], len(pts)) != (WIDTH, HEIGHT, COUNT)
            or any(abs(t - i / FPS) > 0.00001 for i, t in enumerate(pts))):
        raise ValueError("Expected 600 CFR frames at 24 Hz from zero")
    args = ["ffmpeg", "-nostdin", "-loglevel", "error", "-xerror", "-i", str(path),
            "-map", "0:v:0", "-vsync", "0"]
    if AUDIT:
        args += ["-vf", f"pad={WIDTH}:{ROWS}:0:16"]
    raw = subprocess.check_output(args + ["-pix_fmt", "rgba", "-f", "rawvideo", "-"], timeout=90)
    if len(raw) != COUNT * SIZE:
        raise ValueError("Truncated decode")
    frames = bytearray(raw)
    if AUDIT:
        mark_frames(frames)
    return frames


async def wait(n=1):
    for _ in range(n):
        await APP.next_update_async()


def timing(times):
    gaps = [(b-a)*1000 for a, b in zip(times, times[1:])]
    if not gaps:
        return {}
    return dict(p50=statistics.median(gaps), p95=statistics.quantiles(gaps, n=100)[94],
                longest=max(gaps), over_1_5=sum(g > 1500/FPS for g in gaps),
                over_2=sum(g > 2000/FPS for g in gaps), over_100ms=sum(g > 100 for g in gaps))


def mark_frames(frames):
    """Sixteen equal-width cells with a sync pattern, ten ID bits and a trailer."""
    white, black = b"\xff"*4, b"\x00\x00\x00\xff"
    for index in range(COUNT):
        code = f"101{index:010b}011"
        row = b"".join((white if bit == "1" else black) * (WIDTH//16) for bit in code)
        frames[index*SIZE:index*SIZE + WIDTH*16*4] = row*16


class Observer:
    """Read a narrow strip from each asynchronous swapchain callback; never save video."""
    def __init__(self):
        self.capture = capture.acquire_renderer_capture_interface()
        self.samples = []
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

    def read(self, seq, requested, buf, size, width, height, fmt):
        stamp = now()
        try:
            if width != 960 or height != 640 or size != width*height*4:
                raise ValueError((size, width, height, fmt))
            ptr = self.get_ptr(buf, None)
            if not ptr:
                raise ValueError("No swapchain pixels")
            # Sample cell centres, independent of RGBA vs BGRA channel order.
            if self.row is None:
                for y in (80, 79, 81, 559, 560, 561, 84, 76):
                    data = ctypes.string_at(ptr + (y*width + 64)*4, WIDTH*4)
                    bits = data[26*4::52*4]
                    if list(bits[:3] + bits[-3:]) == [255, 0, 255, 0, 255, 255]:
                        self.row = y
                        break
            row = ctypes.string_at(ptr + ((self.row or 80)*width + 64)*4, WIDTH*4)
            code = 0
            for pixel in row[26*4:52*16*4:52*4]:
                code = (code << 1) | int(pixel > 127)
            index = (code >> 3) & 1023
            valid = code >> 13 == 5 and code & 7 == 3 and index < COUNT
            self.samples.append((seq, requested, index if valid else -1, stamp))
            if len(self.samples) == 40:
                print("READBACK", self.row, self.samples[-1], flush=True)
        except Exception as exc:
            if not self.errors:
                print("Capture error:", repr(exc), flush=True)
            self.errors += 1

    async def finish(self, label):
        for _ in range(10):
            self.request()
            await wait()
        await wait(20)
        samples = sorted(self.samples)
        callback_order = sorted(samples, key=lambda sample: sample[3])
        inversions = sum(a[0] > b[0] for a, b in zip(callback_order, callback_order[1:]))
        (OUT / f"{label}-readback.json").write_text(json.dumps(samples))
        # Discard the previous pass's last image still in the render pipeline.
        seen = []
        for _, stamp, index, _ in samples:
            if index < 0 or (not seen and index == COUNT-1):
                continue
            if not seen or index != seen[-1][1]:
                seen.append((stamp, index))
        ids = [i for _, i in seen]
        missing = sorted(set(range(COUNT)) - set(ids))
        log("readback", label=label, requests=self.requests, received=len(samples),
            errors=self.errors, invalid=sum(i < 0 for _, _, i, _ in samples),
            callback_inversions=inversions, reversals=sum(a > b for a, b in zip(ids, ids[1:])),
            unique=len(set(ids)), missing=missing[:20], ordered=ids == list(range(COUNT)),
            first=ids[:1], last=ids[-1:], **timing([t for t, _ in seen]))
        if not ids or len(samples) != self.requests or self.errors:
            raise RuntimeError("Incomplete swapchain measurement")


async def play(provider, frames, label):
    capsule = ctypes.pythonapi.PyCapsule_New
    capsule.restype = ctypes.py_object
    capsule.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p)
    base = ctypes.addressof(ctypes.c_ubyte.from_buffer(frames))
    audit = Observer() if AUDIT else None
    stamps = []
    log("start", label=label)
    start = now()
    for index in range(COUNT):
        provider.set_raw_bytes_data(capsule(base + index*SIZE, None, None),
                                    [WIDTH, ROWS], strict=True)
        stamps.append(now() - start)
        while True:
            if audit:
                audit.request()
            await wait()
            if now() - start >= (index + 1) / FPS:
                break
    while now() - start < stamps[-1] + 1 / FPS:
        if audit:
            audit.request()
        await wait()
    elapsed = now() - start
    late = [1000*(t-i/FPS) for i, t in enumerate(stamps)]
    log("ended", label=label, elapsed=elapsed, sent=len(stamps), max_late_ms=max(late),
        late_one_frame=sum(x > 1000/FPS for x in late), **timing(stamps))
    (OUT / f"{label}-sent.json").write_text(json.dumps(stamps))
    if audit:
        await audit.finish(label)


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
        mouse(me.MOVE, 495)
        await wait(5)
        assert inputs.get_mouse_value(window.get_mouse(), ci.MouseInput.RIGHT_BUTTON)
        start = vp.view.GetInverse().ExtractTranslation()
        key(ke.KEY_PRESS)
        await wait(3)
        # Continue the right drag while W is down so Kit polls flight input.
        mouse(me.MOVE, 501)
        await wait(5)
        assert inputs.get_keyboard_value(window.get_keyboard(), ci.KeyboardInput.W)
        await asyncio.sleep(0.5)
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


async def scene():
    ctx = omni.usd.get_context()
    await ctx.new_stage_async()
    stage = ctx.get_stage()
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    cube = UsdGeom.Cube.Define(stage, "/TestCube")
    cube.CreateDisplayColorAttr([(0.1, 0.5, 0.9)])
    UsdLux.DomeLight.Define(stage, "/TestLight").CreateIntensityAttr(500)
    camera = UsdGeom.Camera.Define(stage, "/TestCam")
    camera.AddTranslateOp().Set(Gf.Vec3d(0, 0, 9))
    win = get_active_viewport_window()
    win.visible = True
    win.focus()
    vp = win.viewport_api
    camera.CreateFocalLengthAttr(28)
    vp.camera_path = "/TestCam"
    await asyncio.wait_for(vp.wait_for_rendered_frames(10), 480)
    await wait(30)
    assert str(vp.camera_path) == "/TestCam"
    return win, vp


async def test_clip(name, path, win, vp):
    log("loading", clip=name, path=str(path))
    started = now()
    frames = await asyncio.to_thread(decode, path)
    log("decoded", clip=name, seconds=now()-started, bytes=len(frames))
    pose = vp.view
    provider = ui.ByteImageProvider()
    film = ui.Window("Video benchmark", width=960, height=640, position_x=0, position_y=0,
                     flags=ui.WINDOW_FLAGS_NO_TITLE_BAR | ui.WINDOW_FLAGS_NO_RESIZE)
    try:
        with film.frame:
            with ui.VStack():
                ui.Spacer()
                with ui.HStack(height=ROWS):
                    ui.Spacer()
                    ui.ImageWithProvider(provider, width=WIDTH, height=ROWS)
                    ui.Spacer()
                ui.Spacer()
        film.focus()
        await wait(15)
        _, (travel, turned) = await asyncio.gather(play(provider, frames, name+"-first"),
                                                  drive(vp, "during"))
        assert travel < 1e-5 and not turned
        await play(provider, frames, name+"-replay")
    finally:
        film.destroy()
        win.focus()
    await asyncio.wait_for(vp.wait_for_rendered_frames(10), 30)
    preserved = Gf.IsClose(pose, vp.view, 1e-5)
    del film, provider, frames
    gc.collect()
    await wait(15)
    log("released", clip=name, preserved=preserved)
    distance, rotated = await drive(vp, "after")
    log("returned", clip=name, distance=distance, rotated=rotated)
    assert preserved and distance > 1e-5 and rotated and str(vp.camera_path) == "/TestCam"


async def run():
    try:
        log("init", audit=AUDIT)
        await wait(80)
        ext = next(o for o in gc.get_objects() if isinstance(o, MosAppExtension))
        assert ext._pilot and ext._pilot.page == 0 and not ext._participant
        ext._pilot.window.visible = False
        for name, path in CLIPS.items():
            win, vp = await scene()
            distance, rotated = await drive(vp, "before")
            assert distance > 1e-5 and rotated
            await test_clip(name, path, win, vp)
        assert not ext._participant and not ext._scenes
        log("complete")
    except Exception:
        traceback.print_exc()
        APP.post_quit(1)
        return
    APP.post_quit()


asyncio.ensure_future(run())
