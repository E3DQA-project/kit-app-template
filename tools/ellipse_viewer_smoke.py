"""Run with Kit --exec in a disposable viewer instance. Never attach to a live study."""

import asyncio
import gc
import json
import math
import os
import tempfile
import traceback
from pathlib import Path

import omni.kit.app
import omni.kit.viewport.utility as vu
import omni.usd
from nycu.ellipse_calibration.extension import EllipseCalibration
from nycu.ellipse_calibration.model import fit_walk
from pxr import Gf, Usd
from usdz_folder_browser.extension import UsdzFolderBrowserExtension

app = omni.kit.app.get_app()


async def wait(n):
    for _ in range(n):
        await app.next_update_async()


def instance(cls):
    return next(obj for obj in gc.get_objects() if type(obj) is cls)


async def smoke():
    await wait(90)
    e = instance(EllipseCalibration)
    browser = instance(UsdzFolderBrowserExtension)
    scene = Path(os.environ["ELLIPSE_SMOKE_USDZ"]).resolve(strict=True)
    browser._state.files = [str(scene)]
    browser._state.index = 0
    browser._on_load()
    while (
        not browser.initialized_camera
        or browser.initialized_camera[0] != e.ctx.get_stage_id()
    ):
        await wait(1)
    await wait(80)
    vp = vu.get_active_viewport()
    vp.camera_path = "/BrowserCamera"
    stage = e.ctx.get_stage()
    layers = list(stage.GetSessionLayer().subLayerPaths)
    e.start("-Y")
    await e.job
    assert e.stage and e.rec.calibration_active, e.note.text
    await wait(60)
    assert e.manual and not e.s.playing and not e.walk.points
    assert e.marker[0] == e.frame.plane(e.scene["initial"]["position"])
    assert Gf.IsClose(
        e.cam.ComputeLocalToWorldTransform(vp.time), e.initial.transform, 1e-6
    )
    assert e.vp.camera_path == e.cam.GetPath()
    print("SMOKE: initial camera and white/blue marker overlap PASS", flush=True)
    # The right camera alone moves. Its USD projection must match overlay NDC.
    for h in (1.0, 2.5, 1.5):
        e.view_height.model.set_value(h)
        await wait(3)
        camera = e.top.GetCamera(Usd.TimeCode.Default())
        m = (
            camera.frustum.ComputeViewMatrix()
            * camera.frustum.ComputeProjectionMatrix()
        )
        u, v = e.anchor
        world = e.frame.world(u + e.span * 0.3, v - e.span * 0.2, e.s.orbit.height)
        ndc = m.Transform(Gf.Vec3d(*world))
        assert abs(ndc[0] - 0.6) < 1e-5 and abs(ndc[1] + 0.4) < 1e-5, ndc
        assert e.manual and not e.walk.points and e.cam.GetPath() == e.vp.camera_path
    e.indoor.set_value(False)
    assert abs(e.top.GetFocalLengthAttr().Get() - 20 * e.span) < 0.001
    e.indoor.set_value(True)
    print("SMOKE: indoor plane projection, height and high view PASS", flush=True)
    e.preview()
    assert e.aligned() and not e.walk.points
    e.rec._on_start_recording()
    assert not e.rec._recorder.is_recording
    e.slider.model.set_value(100)
    original = e.expected
    e.fields["a"].model.set_value(5.5)
    e.number("a", e.fields["a"].model)
    assert e.s.index == 100 and e.aligned() and e.expected != original
    assert not e.walk.points
    for offset in (1, 2, 3):
        with Usd.EditContext(stage, e.layer):
            moved = Gf.Matrix4d(e.expected)
            moved.SetTranslateOnly(
                e.expected.ExtractTranslation() + Gf.Vec3d(offset, 0, offset % 2)
            )
            e.op.Set(moved)
        await wait(3)
        assert e.manual and e.marker[0] == e.frame.plane(moved.ExtractTranslation())
    assert len(e.walk.points) == 4
    previous = e.s.orbit
    e.fit_walk()
    assert e.s.index == 100 and e.s.orbit != previous and e.aligned()
    fitted = e.s.orbit
    e.edit(a=fitted.a * 1.2)
    assert e.s.orbit.a > fitted.a and e.aligned()
    e.undo_fit()
    assert e.s.orbit == previous
    e.reset()
    assert e.marker[0] == e.frame.plane(e.scene["initial"]["position"])
    e.preview()
    assert len(e.walk.points) == 4
    e.clear_trail()
    assert not e.walk.points
    assert e.aligned()
    with tempfile.TemporaryDirectory() as folder:
        for i, x in enumerate((1, 4, 20)):
            row = dict(
                phase="formal",
                mode="interactive",
                asset=str(scene),
                participant_code=f"synthetic-{i}",
                session_id=str(i),
                item=1,
                trajectory=dict(
                    schema="usd-camera-world-v1",
                    up_axis="Y",
                    meters_per_unit=e.scene["units"],
                    samples=[
                        dict(position_xyz=p) for p in [(0, 0, 0), (x, 0, 1), (0, 0, -2)]
                    ],
                ),
            )
            (Path(folder) / f"{i}.json").write_text(json.dumps(row))
        e.open_mos()
        e.mos_folder.model.set_value(folder)
        e.import_mos()
        await e.mos_task
        assert len(e.mos_tracks) == 3, e.mos_note.text
        e.mos_tracks[1][2].set_value(False)
        e.mos_tracks[2][3].set_value(False)
        e.fit_mos()
        assert e.s.orbit == fit_walk([(0, 0), (1, -1), (4, -1), (0, 2)], previous)
        assert e.aligned() and not e.walk.points
        e.edit(a=e.s.orbit.a + 1)
        e.undo_fit()
        assert e.s.orbit == previous
        for _, _, _, fit in e.mos_tracks:
            fit.set_value(False)
        e.fit_mos()
        assert e.s.orbit == previous and "Select" in e.mos_note.text
        # Exercise the robust path with real importer and a single distant sample.
        row["trajectory"]["samples"] = [
            dict(position_xyz=[math.cos(i / 15), 0, math.sin(i / 15)])
            for i in range(100)
        ]
        row["trajectory"]["samples"].append(dict(position_xyz=[35, 0, 35]))
        (Path(folder) / "2.json").write_text(json.dumps(row))
        e.import_mos()
        await e.mos_task
        e.mos_tracks[0][3].set_value(False)
        e.mos_tracks[1][3].set_value(False)
        e.fit_mos(True)
        assert "Robust" in e.status.text and e.s.orbit.a < 1.1, e.status.text
        assert abs(e.top.GetFocalLengthAttr().Get() - 15) < 0.001
        e.edit(a=1.5)
        e.undo_fit()
        assert e.s.orbit == previous
        print("SMOKE: robust MOS fit, view height, edit and undo PASS", flush=True)
        previous_index = e.s.index
        e.select_shape("Superellipse")
        e.exponent.model.set_value(3.5)
        e.fit_mos(True)
        assert e.s.orbit.n == 3.5 and e.s.orbit.a < 1.2
        e.folder.model.set_value(folder)
        e.store()
        assert e.output("json").exists()
        e.select_shape("Ellipse")
        e.restore()
        assert e.s.orbit.n == 3.5 and e.shape_mode == "Superellipse"
        e.select_shape("Auto")
        e.fit_mos(True)
        assert "Auto" in e.status.text and e.s.orbit.a < 1.2
        e.undo_fit()
        assert e.s.orbit.n == 3.5
        e.select_shape("Ellipse")
        print(
            "SMOKE: superellipse slider, robust Auto, save/load and undo PASS",
            flush=True,
        )
        e.edit(**vars(previous))
        e.slider.model.set_value(previous_index)
        e.clear_mos()
        assert not e.mos_tracks
        e.mos_window.visible = False
        print(
            "SMOKE: MOS import, independent show/fit, edit, undo, empty selection PASS",
            flush=True,
        )
    with tempfile.TemporaryDirectory() as folder:
        e.folder.model.set_value(folder)
        e.edit(count=301, width=320, height_px=180)
        e.store()
        saved = e.expected
        e.edit(height=1.0)
        e.restore()
        assert e.s.index == 0 and not e.s.playing
        e.slider.model.set_value(100)
        assert e.expected == saved and e.aligned()
        e.play()
        await wait(10)
        e.pause()
        assert e.s.index > 100 and e.playback_trail.points and not e.walk.points
        original_orbit = e.s.orbit
        e.fit_walk()
        assert e.s.orbit == original_orbit and "turn" in e.status.text
        print(
            "SMOKE: manual fit, same frame, adjustment, undo, initial marker and playback exclusion PASS",
            flush=True,
        )
        visited = list(e.playback_trail.points)
        e.editor.focus()
        e.export()
        await wait(15)
        e.cancel()
        if e.job:
            await e.job
        assert not e.job and not list(Path(folder).glob("*.mp4")), e.status.text
        e.edit(count=8)
        e.export()
        await e.job
        assert e.output("mp4").is_file(), e.status.text
        assert list(e.playback_trail.points) == visited and not e.walk.points
        print(
            "SMOKE: trail, manual marker, playback, jumps and export isolation PASS",
            flush=True,
        )
    e.close()
    await wait(10)
    assert not e.rec.calibration_active and str(vp.camera_path) == "/BrowserCamera"
    assert list(stage.GetSessionLayer().subLayerPaths) == layers
    print(
        "SMOKE: same frame, save/load, guard, cancel, export, cleanup PASS", flush=True
    )
    e.rec._rec_capture_video_model.set_value(False)
    e.rec._on_start_recording()
    await wait(50)
    e.rec._on_stop_recording()
    trajectory = e.rec._in_memory_trajectory
    assert len(trajectory) > 1
    e.rec._loaded_trajectory = {
        "trajectory": trajectory,
        "fps": 15,
        "total_frames": len(trajectory),
    }
    e.rec._on_setup_replay()
    await wait(5)
    assert e.rec._baked_cam_path and str(vp.camera_path) == str(e.rec._baked_cam_path)
    print("SMOKE: Recorder and replay PASS", len(trajectory), flush=True)


async def run():
    try:
        await asyncio.wait_for(smoke(), 300)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        print("SMOKE FAILED", flush=True)
        app.post_quit(1)
    else:
        print("ELLIPSE SMOKE PASS", flush=True)
        app.post_quit()


asyncio.ensure_future(run())
