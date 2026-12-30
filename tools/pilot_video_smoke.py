"""Isolated Kit feasibility probe. Run from the checkout in a fresh process:

./run_pilot.sh --no-window --/app/window/width=960 --/app/window/height=640 \
    --exec "$PWD/tools/pilot_video_smoke.py"

Uses system ffmpeg, a short synthetic CFR fixture and a disposable USD stage.
No rating, real participant, asset manifest or production player is involved.
"""

import asyncio
import ctypes
import gc
from pathlib import Path
import subprocess
import tempfile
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
WIDTH, HEIGHT, FPS, COUNT = 640, 360, 24, 48
FRAME_SIZE = WIDTH * HEIGHT * 4
OUT = Path(tempfile.mkdtemp(prefix="kit-playback-"))


def fixture():
    """Predecode only this bounded test clip. Check EOF and successful decoder exit."""
    path = str(OUT / "fixture.mp4")
    ffmpeg = ["ffmpeg", "-nostdin", "-loglevel", "error", "-xerror"]
    subprocess.run(ffmpeg + [
        "-f", "lavfi", "-i", f"testsrc2=s={WIDTH}x{HEIGHT}:r={FPS}",
        "-frames:v", str(COUNT), "-c:v", "libx264", "-threads", "2",
        "-pix_fmt", "yuv420p", path,
    ], check=True, timeout=20)
    raw = subprocess.check_output(ffmpeg + [
        "-i", path, "-pix_fmt", "rgba", "-f", "rawvideo", "-",
    ], timeout=20)
    if len(raw) != COUNT * FRAME_SIZE or raw[:FRAME_SIZE] == raw[-FRAME_SIZE:]:
        raise ValueError("Invalid or incomplete fixture")
    return bytearray(raw)


async def wait(n=1):
    for _ in range(n):
        await APP.next_update_async()


def snap(label):
    path = OUT / f"{label}.png"
    capture.acquire_renderer_capture_interface().capture_next_frame_swapchain(str(path))


async def play(provider, frames, run, ended):
    # The owner keeps the backing buffer alive until the playback window is gone.
    capsule = ctypes.pythonapi.PyCapsule_New
    capsule.restype = ctypes.py_object
    capsule.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p)
    base = ctypes.addressof(ctypes.c_ubyte.from_buffer(frames))
    start = time.monotonic()
    for index in range(COUNT):
        provider.set_raw_bytes_data(
            capsule(base + index * FRAME_SIZE, None, None), [WIDTH, HEIGHT], strict=True
        )
        if index in (6, 35):
            snap(f"play{run}-{index}")
        await wait()
        while time.monotonic() - start < (index + 1) / FPS:
            await wait()
    # Keep the last frame up for a full sample interval even on a slow host.
    await asyncio.sleep(1 / FPS)
    ended(run, index + 1, time.monotonic() - start)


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


async def run():
    try:
        print("Evidence:", OUT, flush=True)
        await wait(80)
        ext = next(o for o in gc.get_objects() if isinstance(o, MosAppExtension))
        pilot = ext._pilot
        assert pilot and pilot.page == 0 and not ext._participant
        pilot.window.visible = False
        frames = await asyncio.to_thread(fixture)
        win, vp = await scene()
        snap("scene")
        before, turned_before = await drive(vp, "before")
        pose = vp.view
        provider = ui.ByteImageProvider()
        film = ui.Window("Playback", width=960, height=640, position_x=0, position_y=0,
                         flags=ui.WINDOW_FLAGS_NO_TITLE_BAR | ui.WINDOW_FLAGS_NO_RESIZE)
        events = []

        def ended(run, count, elapsed):
            events.append((run, count))
            print(f"ENDED run={run} frames={count} elapsed={elapsed:.3f}", flush=True)

        try:
            with film.frame:
                with ui.VStack():
                    ui.Spacer()
                    ui.ImageWithProvider(provider, width=944, height=531)
                    ui.Spacer()
            film.focus()
            await wait(10)
            _, (during, turned_during) = await asyncio.gather(play(provider, frames, 1, ended), drive(vp, "during"))
            assert events == [(1, COUNT)]
            await play(provider, frames, 2, ended)
            assert events == [(1, COUNT), (2, COUNT)]
        finally:
            film.destroy()
            win.focus()
        await asyncio.wait_for(vp.wait_for_rendered_frames(10), 30)
        snap("returned")
        preserved = Gf.IsClose(pose, vp.view, 1e-5)
        after, turned_after = await drive(vp, "after")
        snap("moved")
        await asyncio.sleep(0.5)
        print("Pose preserved:", preserved, flush=True)
        assert turned_before and not turned_during and turned_after
        assert before > 1e-5 and during < 1e-5 and preserved and after > 1e-5
        assert str(vp.camera_path) == "/TestCam" and not ext._participant and not ext._scenes
        print("VIDEO SMOKE PASS", flush=True)
    except Exception:
        traceback.print_exc()
        APP.post_quit(1)
        return
    APP.post_quit()


asyncio.ensure_future(run())
