"""Kit adapter. Only the editor's SceneView owns the annotation geometry."""

import asyncio
import hashlib
import json
import math
import os
import shutil
import tempfile
import time
import uuid
import zipfile
from dataclasses import asdict, replace
from pathlib import Path

import carb.settings
import omni.ext
import omni.kit.app
import omni.kit.ui
import omni.kit.viewport.utility as vu
import omni.timeline
import omni.ui.scene as sc
import omni.usd
import scene_recorder
import usdz_folder_browser.extension as browser
from omni import ui
from omni.kit.widget.viewport import ViewportWidget
from pxr import Gf, Sdf, Usd, UsdGeom

from .model import Frame, Session, WalkTrail, check, dot, load, payload, save
from .mos import read_tracks
from .robust import fit_robust
from .shapes import MODES, fit_shape

ORANGE = 0xFF3685FF
TEAL = 0xFFCFED42
GOLD = 0xFF51CFFF
PINK = 0xFFB575FF
WHITE = 0xFFFFFFFF
BLUE = 0xFFFFA054


def complete_png(path, width, height):
    if not path.exists() or path.stat().st_size < 36:
        return False
    with path.open("rb") as f:
        f.seek(16)
        size = f.read(8)
        f.seek(-8, 2)
        return (
            size == width.to_bytes(4, "big") + height.to_bytes(4, "big")
            and f.read(4) == b"IEND"
        )


def fingerprint(path):
    check(
        path.suffix.lower() == ".usdz" and zipfile.is_zipfile(path),
        "Local packaged USDZ required",
    )
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def matrix(pose):
    pos, x, y, z = pose
    m = Gf.Matrix4d(*(x + (0,) + y + (0,) + z + (0,) + pos + (1,)))
    q = m.ExtractRotationQuat().GetNormalized()
    return Gf.Matrix4d().SetRotate(q).SetTranslateOnly(Gf.Vec3d(*pos))


def optics(camera):
    q = camera.transform.ExtractRotationQuat().GetNormalized()
    return {
        "position": list(camera.transform.ExtractTranslation()),
        "xyzw": [*q.GetImaginary(), q.GetReal()],
        "focal": camera.focalLength,
        "horizontal": camera.horizontalAperture,
        "vertical": camera.verticalAperture,
        "clipping": [camera.clippingRange.min, camera.clippingRange.max],
    }


def scene_info(stage, path, frame, initial, digest):
    root = stage.GetDefaultPrim() or stage.GetPrimAtPath("/World")
    check(root and root.IsValid(), "Missing content root")
    transform = UsdGeom.Xformable(root).ComputeLocalToWorldTransform(
        Usd.TimeCode.Default()
    )
    data = {
        "uri": path.as_uri(),
        "sha256": digest,
        "frame": asdict(frame),
        "stage_up": str(UsdGeom.GetStageUpAxis(stage)),
        "units": UsdGeom.GetStageMetersPerUnit(stage),
        "physical_scale_confirmed": False,
        "convention": "Matrix3D BrowserCamera corrected / USD -Z +Y / c2w xyzw",
        "root": str(root.GetPath()),
        "transform": [list(row) for row in transform],
        "initial": optics(initial),
    }
    return json.loads(json.dumps(data, allow_nan=False))


class EllipseCalibration(omni.ext.IExt):
    def on_startup(self, ext_id):
        self.ctx = omni.usd.get_context()
        self.stage = None
        self.job = None
        self.mos_window = self.mos_task = None
        self.mos_tracks = []
        self.editor = None
        self.layer = None
        self.widget = None
        self.subscription = None
        self.launcher = ui.Window(
            "Ellipse Calibration", width=310, height=126, position_x=1140, position_y=86
        )
        with self.launcher.frame, ui.VStack(spacing=4):
            self.note = ui.Label(
                "Load a USDZ in E3DQA Scene Browser.", word_wrap=True, height=42
            )
            with ui.HStack(height=25):
                for axis in ("-Y", "+Y", "+Z", "-Z"):
                    ui.Button("Up " + axis, clicked_fn=lambda a=axis: self.start(a))
            ui.Label("Choose world up to enter • scene units", height=20)
        self.events = self.ctx.get_stage_event_stream().create_subscription_to_pop(
            self.stage_event, name="ellipse stage"
        )
        self.menu = omni.kit.ui.get_editor_menu().add_item(
            "Window/Ellipse Calibration", lambda *_: self.show(), toggle=False
        )

    def show(self):
        win = self.editor or self.launcher
        win.visible = True
        win.focus()

    def stage_event(self, event):
        if (self.stage or self.job) and event.type in (
            int(omni.usd.StageEventType.CLOSING),
            int(omni.usd.StageEventType.OPENING),
        ):
            self.close()

    def on_shutdown(self):
        self.events = self.menu = None
        self.close()
        self.launcher.destroy()

    def start(self, axis):
        if self.job or self.stage:
            return
        try:
            ready = browser.UsdzFolderBrowserExtension.initialized_camera
            check(
                ready and ready[0] == self.ctx.get_stage_id(),
                "Load scene + camera via Scene Browser first",
            )
            self.initial = ready[1]
            self.path = Path(self.ctx.get_stage_url()).resolve()
            self.frame = Frame(
                v={
                    "-Y": (0, 0, 1),
                    "+Y": (0, 0, -1),
                    "+Z": (0, 1, 0),
                    "-Z": (0, -1, 0),
                }[axis],
                n={
                    "-Y": (0, -1, 0),
                    "+Y": (0, 1, 0),
                    "+Z": (0, 0, 1),
                    "-Z": (0, 0, -1),
                }[axis],
            )
            self.frame.validate()
            self.axis = axis
            self.note.text = "Checking scene fingerprint..."
            self.job = asyncio.ensure_future(self.open_scene(ready[0]))
        except Exception as exc:  # noqa: BLE001 - report Kit errors at the UI boundary
            self.note.text = str(exc)

    async def open_scene(self, stage_id):
        try:
            before = self.signature()
            digest = await asyncio.to_thread(fingerprint, self.path)
            check(
                before == self.signature(),
                "Source changed while hashing",
            )
            check(stage_id == self.ctx.get_stage_id(), "Scene changed")
            self.rec = scene_recorder.SceneRecorderExtension.get_instance()
            check(
                self.rec
                and not self.rec._recorder.is_recording
                and (not self.rec.replay_export or self.rec.replay_export.done())
                and not omni.timeline.get_timeline_interface().is_playing(),
                "Stop recording or replay first",
            )
            self.vp = vu.get_active_viewport()
            check(self.vp is not None, "Open the original viewport first")
            self.previous = (
                self.vp.camera_path,
                self.vp.fill_frame,
                self.vp.full_resolution,
                self.vp.resolution_scale,
            )
            self.stage = self.ctx.get_stage()
            self.rec.calibration_active = True
            settings = carb.settings.get_settings()
            self.guides = {}
            for key in (
                f"/persistent/app/viewport/{self.vp.id}/guide/grid/visible",
                f"/persistent/app/viewport/{self.vp.id}/guide/axis/visible",
                f"/persistent/app/viewport/{self.vp.id}/guide/selection/visible",
                "/app/viewport/grid/enabled",
                "/app/viewport/show/camera",
                "/app/viewport/show/lights",
            ):
                self.guides[key] = settings.get(key)
            for key in self.guides:
                settings.set(key, False)
            self.source_stat = self.path.stat()
            self.scene = scene_info(
                self.stage, self.path, self.frame, self.initial, digest
            )
            self.layer = Sdf.Layer.CreateAnonymous("ellipse.usda")
            self.stage.GetSessionLayer().subLayerPaths.insert(0, self.layer.identifier)
            base = "/Ellipse_" + uuid.uuid4().hex[:8]
            with Usd.EditContext(self.stage, self.layer):
                self.cam = UsdGeom.Camera.Define(self.stage, base + "_Observation")
                self.top = UsdGeom.Camera.Define(self.stage, base + "_Editor")
                self.op = self.cam.AddTransformOp()
                self.top_op = self.top.AddTransformOp()
            self.s = Session()
            self.playback_trail = WalkTrail()
            self.walk = WalkTrail()
            self.shape_mode = "Ellipse"
            self.before_fit = None
            self.aerial = True
            initial_xy = self.frame.plane(self.scene["initial"]["position"])
            self.span = max(16.0, 2.3 * max(map(abs, initial_xy)))
            self.anchor = (0.0, 0.0)
            self.drag = None
            self.syncing = False
            self.blocked = False
            self.pending = None
            self.manual = False
            self.build()
            self.launcher.visible = False
            self.note.text = "Camera initialized."
            self.vp.fill_frame = False
            self.vp.resolution_scale = 1.0
            self.update_top()
            self.sync()
            self.show_initial()
            self.subscription = (
                omni.kit.app.get_app()
                .get_update_event_stream()
                .create_subscription_to_pop(self.tick, name="ellipse preview")
            )
        except Exception as exc:  # noqa: BLE001 - report Kit errors at the UI boundary
            import traceback

            traceback.print_exc()
            self.job = None
            self.close()
            self.note.text = str(exc)
        finally:
            if self.job is asyncio.current_task():
                self.job = None

    def close(self):
        if self.mos_task:
            self.mos_task.cancel()
            self.mos_task = None
        if self.mos_window:
            self.mos_window.destroy()
            self.mos_window = None
        self.mos_tracks = []
        if self.job:
            self.job.cancel()
            self.job = None
        self.subscription = None
        if self.editor:
            window, self.editor = self.editor, None
            window.set_visibility_changed_fn(None)
            if self.widget:
                self.widget.destroy()
                self.widget = None
            window.destroy()
        if self.stage:
            self.rec.calibration_active = False
            settings = carb.settings.get_settings()
            for key, value in self.guides.items():
                if settings.get(key) is False:
                    if value is None:
                        settings.destroy_item(key)
                    else:
                        settings.set(key, value)
            if self.ctx.get_stage() == self.stage:
                path, fill, size, scale = self.previous
                self.vp.camera_path = path
                self.vp.resolution_scale = scale
                self.vp.resolution = size
                self.vp.fill_frame = fill
            if self.layer:
                paths = self.stage.GetSessionLayer().subLayerPaths
                if self.layer.identifier in paths:
                    paths.remove(self.layer.identifier)
            self.stage = self.layer = self.cam = self.top = self.op = self.top_op = None
        self.launcher.visible = True
        self.note.text = "Load scene, then confirm the up axis."

    def build(self):
        self.editor = ui.Window(
            "Exploration envelope", width=772, height=768, position_x=797, position_y=62
        )
        self.editor.set_visibility_changed_fn(
            lambda visible: None if visible else self.close()
        )
        self.fields = {}
        with self.editor.frame:  # noqa: SIM117 - mirror the Kit widget hierarchy
            with ui.VStack(spacing=5):
                with ui.HStack(height=22, spacing=4):
                    ui.Label(
                        f"{self.path.parent.name}  /  Up {self.axis}",
                        width=145,
                        tooltip=f"Stage {self.scene['stage_up']}  /  U +X  V {self.frame.v}  /  scene units",
                    )
                    for mode in MODES:
                        ui.Button(
                            mode,
                            width=103 if mode == "Superellipse" else 72,
                            clicked_fn=lambda m=mode: self.select_shape(m),
                        )
                    ui.Label("n", width=14)
                    self.exponent = ui.FloatSlider(
                        min=1.0,
                        max=8.0,
                        precision=2,
                        width=141,
                        tooltip="Drag to set n manually. 1 = diamond, 2 = ellipse, 8 = rounded box.",
                    )
                    self.exponent.model.add_value_changed_fn(self.change_n)
                    self.shape_note = ui.Label(
                        "",
                        tooltip="Selected fit mode and current area in square scene units",
                    )
                with ui.HStack(height=484, spacing=10):
                    with ui.ZStack(width=484, height=484):
                        self.widget = ViewportWidget(
                            camera_path=str(self.top.GetPath()), resolution=(640, 640)
                        )
                        self.overlay = sc.SceneView()
                        self.pad = ui.Rectangle(
                            style={"background_color": 0x00000000},
                            mouse_pressed_fn=self.press,
                            mouse_moved_fn=self.move,
                            mouse_released_fn=self.release,
                        )
                    with ui.VStack(spacing=3):
                        ui.Label(
                            "ENVELOPE   /   semi-axes", style={"color": TEAL}, height=20
                        )
                        for key, label in [
                            ("cx", "Center U"),
                            ("cy", "Center V"),
                            ("a", "Major a"),
                            ("b", "Minor b"),
                            ("heading", "Heading (deg)"),
                            ("height", "Orbit height"),
                            ("phase", "Phase (deg)"),
                            ("direction", "Direction +/-1"),
                            ("fps", "Frames / sec"),
                            ("count", "Frames"),
                            ("fov", "HFOV (deg)"),
                            ("width", "Width px"),
                            ("height_px", "Height px"),
                        ]:
                            with ui.HStack(height=24):
                                ui.Label(label, width=134)
                                val = getattr(self.s.orbit, key)
                                field = (
                                    ui.IntField()
                                    if type(val) == int
                                    else ui.FloatField(precision=4)
                                )
                                field.model.set_value(val)
                                field.model.add_end_edit_fn(
                                    lambda m, k=key: self.number(k, m)
                                )
                                self.fields[key] = field
                        with ui.HStack(height=26):
                            ui.Button("Reframe", clicked_fn=self.fit)
                            ui.Button("Zoom out", clicked_fn=self.zoom)
                            ui.Button("Switch view", clicked_fn=self.switch_view)
                        with ui.HStack(height=34, spacing=4):
                            ui.Button(
                                "Fit walk",
                                clicked_fn=self.fit_walk,
                                tooltip="Enclose manual walking samples only. Then drag the mint and pink handles.",
                                style={"Button": {"background_color": 0xFF236A93}},
                            )
                            ui.Button(
                                "Undo fit",
                                clicked_fn=self.undo_fit,
                                tooltip="Restore the ellipse from before the last fit.",
                            )
                        with ui.HStack(height=20):
                            for label, color in [
                                ("Initial", BLUE),
                                ("Start", GOLD),
                                ("Now", WHITE),
                            ]:
                                ui.Label(label, style={"color": color})
                with ui.HStack(height=25, spacing=5):
                    self.indoor = ui.SimpleBoolModel(True)
                    ui.CheckBox(self.indoor, width=18)
                    ui.Label("Indoor", width=49)
                    ui.Label("View height", width=86)
                    self.view_height = ui.FloatSlider(
                        min=0.25,
                        max=6.0,
                        precision=2,
                        tooltip="Above orbit plane, scene units. Auto-adjusts field of view.",
                    )
                    self.view_height.model.set_value(1.5)
                    self.indoor.add_value_changed_fn(self.change_view_height)
                    self.view_height.model.add_value_changed_fn(self.change_view_height)
                    ui.Label("Robust keep %", width=105)
                    self.keep = ui.IntSlider(min=90, max=99, width=90)
                    self.keep.model.set_value(95)
                    ui.Button(
                        "Robust walk", width=110, clicked_fn=lambda: self.fit_walk(True)
                    )
                with ui.HStack(height=22, spacing=5):
                    self.projection = ui.Label("", style={"color": GOLD})
                    ui.Button("MOS tracks", width=92, clicked_fn=self.open_mos)
                    self.show_trail = ui.SimpleBoolModel(True)
                    ui.CheckBox(self.show_trail, width=20)
                    self.show_trail.add_value_changed_fn(lambda _: self.draw())
                    ui.Label("Walk trail", width=80, style={"color": ORANGE})
                    ui.Button("Clear trail", width=96, clicked_fn=self.clear_trail)
                self.readout = ui.Label("", height=20)
                self.slider = ui.IntSlider(min=0, max=299, height=23)
                self.slider.model.add_value_changed_fn(self.scrub)
                with ui.HStack(height=28, spacing=4):
                    for title, fn in [
                        ("Initial", self.reset),
                        ("Preview", self.preview),
                        ("Play", self.play),
                        ("Pause", self.pause),
                        ("Save", self.store),
                        ("Load", self.restore),
                        ("Rebind", lambda: self.restore(True)),
                        ("Export", self.export),
                        ("Cancel", self.cancel),
                        ("Exit", self.close),
                    ]:
                        ui.Button(title, clicked_fn=fn)
                with ui.HStack(height=24):
                    ui.Label("Output folder", width=116)
                    self.folder = ui.StringField()
                    self.folder.model.set_value(
                        str(Path.home() / "EllipseCalibration" / self.path.parent.name)
                    )
                self.status = ui.Label(
                    "Positive rotation U to V   /   select a handle or edit a value",
                    height=40,
                    word_wrap=True,
                    style={"color": TEAL},
                )

    def handles(self):
        o = self.s.orbit
        r = math.radians(o.heading)
        c, s = math.cos(r), math.sin(r)
        return {
            "center": (o.cx, o.cy),
            "a": (o.cx - o.a * c, o.cy - o.a * s),
            "b": (o.cx - o.b * s, o.cy + o.b * c),
            "turn": (
                o.cx + (o.a + 0.07 * self.span) * c,
                o.cy + (o.a + 0.07 * self.span) * s,
            ),
        }

    def draw(self):
        def point(xy):
            return [2 * (xy[i] - self.anchor[i]) / self.span for i in range(2)] + [0.0]

        def mark(xy, color, size):
            sc.Points([point(xy)], colors=[color], sizes=[size])

        o = self.s.orbit
        handles = self.handles()
        self.overlay.scene.clear()
        with self.overlay.scene:
            outline = replace(o, phase=0)
            curve = [point(outline.xy(i * o.count / 256)) for i in range(257)]
            sc.Curve(
                curve,
                curve_type=sc.Curve.CurveType.LINEAR,
                colors=[TEAL] * len(curve),
                thicknesses=[2.5] * len(curve),
            )
            for key in ("a", "b", "turn"):
                sc.Line(
                    point(handles["center"]),
                    point(handles[key]),
                    color=PINK if key == "turn" else TEAL,
                    thickness=1.5,
                )
            for track, color, show, _ in self.mos_tracks:
                if show.as_bool:
                    if len(track.line) == 1:
                        mark(track.line[0], color, 6)
                    else:
                        sc.Curve(
                            [point(p) for p in track.line],
                            curve_type=sc.Curve.CurveType.LINEAR,
                            colors=[color] * len(track.line),
                            thicknesses=[2.5] * len(track.line),
                        )
            if self.show_trail.as_bool:
                for trail, tint in (
                    (self.playback_trail, 0xFF95C0FF),
                    (self.walk, ORANGE),
                ):
                    for stroke in trail.strokes():
                        positions = [point(p) for p in stroke]
                        for color, width in ((0xCC151515, 6), (tint, 3.5)):
                            sc.Curve(
                                positions,
                                curve_type=sc.Curve.CurveType.LINEAR,
                                colors=[color] * len(stroke),
                                thicknesses=[width] * len(stroke),
                            )
            for key, xy in handles.items():
                mark(xy, 0xFF262222, 18)
                mark(xy, PINK if key == "turn" else TEAL, 13)
            mark(self.frame.plane(self.scene["initial"]["position"]), BLUE, 21)
            mark(o.xy(0), GOLD, 17)
            xy, forward = self.marker
            mark(xy, 0xFF151515, 13)
            mark(xy, WHITE, 9)
            sc.Line(
                point(xy),
                point(tuple(x + 0.045 * self.span * d for x, d in zip(xy, forward))),
                color=WHITE,
                thickness=3,
            )

    def clear_trail(self):
        self.walk.points.clear()
        self.walk.jump(self.marker[0])
        self.playback_trail.points.clear()
        self.playback_trail.jump(self.marker[0])
        self.draw()

    def track(self, transform, *, jump=False):
        xy = self.frame.plane(transform.ExtractTranslation())
        look = -transform.GetRow3(2)
        marker = (xy, (dot(look, self.frame.u), dot(look, self.frame.v)))
        for trail, active in (
            (self.walk, self.manual),
            (self.playback_trail, self.s.playing),
        ):
            if jump or not active:
                trail.jump(xy)
            else:
                trail.visit(xy, self.span / 968)
        if not jump and marker == self.marker:
            return
        self.marker = marker
        self.draw()

    def mouse(self, x, y):
        return (
            self.anchor[0]
            + ((x - self.pad.screen_position_x) / self.pad.computed_width - 0.5)
            * self.span,
            self.anchor[1]
            - ((y - self.pad.screen_position_y) / self.pad.computed_height - 0.5)
            * self.span,
        )

    def press(self, x, y, button, *_):
        if self.job or button != 0:
            return
        xy = self.mouse(x, y)
        for key, p in self.handles().items():
            if math.dist(xy, p) < self.span * 0.035:
                self.drag = (key, xy, self.s.orbit)
                break

    def release(self, *_):
        self.drag = None

    def move(self, x, y, *_):
        if self.job or not self.drag:
            return
        key, start, o = self.drag
        x, y = self.mouse(x, y)
        d = (x - o.cx, y - o.cy)
        r = math.radians(o.heading)
        if key == "center":
            change = {"cx": o.cx + x - start[0], "cy": o.cy + y - start[1]}
        elif key == "turn":
            change = {"heading": math.degrees(math.atan2(d[1], d[0]))}
        else:
            axis = (
                (-math.cos(r), -math.sin(r))
                if key == "a"
                else (-math.sin(r), math.cos(r))
            )
            change = {key: max(0.0001, dot(d, axis))}
        self.edit(**asdict(replace(o, **change)))

    def number(self, key, model):
        if not self.syncing:
            value = (
                model.as_int
                if type(getattr(self.s.orbit, key)) == int
                else model.as_float
            )
            self.edit(**{key: value})

    def edit(self, **values):
        if self.job:
            self.sync()
            return
        try:
            self.s.edit(**values)
            self.pending = None
            self.render()
        except ValueError as exc:
            self.status.text = str(exc)
            self.sync()

    def open_mos(self):
        if self.mos_window:
            self.mos_window.visible = True
            self.mos_window.focus()
            return
        self.mos_window = ui.Window(
            "MOS trajectories", width=392, height=576, position_x=390, position_y=86
        )
        with self.mos_window.frame:
            with ui.VStack(spacing=6):
                ui.Label(
                    "PILOT   /   " + self.path.parent.name,
                    height=22,
                    style={"color": TEAL},
                )
                with ui.HStack(height=26, spacing=5):
                    self.mos_folder = ui.StringField(
                        tooltip="Paste the Pilot formal results folder"
                    )
                    self.mos_folder.model.set_value(
                        os.environ.get("PILOT_FORMAL_DIR", "")
                    )
                    ui.Button("Import", width=76, clicked_fn=self.import_mos)
                self.mos_note = ui.Label(
                    "Paste a formal results folder. Only this scene is loaded.",
                    height=34,
                    word_wrap=True,
                )
                with ui.HStack(height=20):
                    ui.Label("Show", width=52)
                    ui.Label("Fit", width=45)
                    ui.Label("Participant  /  trajectory")
                    ui.Label("Samples", width=80)
                with ui.ScrollingFrame(
                    horizontal_scrollbar_policy=ui.ScrollBarPolicy.SCROLLBAR_ALWAYS_OFF
                ):
                    self.mos_rows = ui.Frame()
                self.mos_total = ui.Label("No trajectories loaded", height=20)
                with ui.HStack(height=30, spacing=6):
                    ui.Button("Clear MOS", width=90, clicked_fn=self.clear_mos)
                    ui.Button(
                        "Fit selected",
                        clicked_fn=self.fit_mos,
                        style={"Button": {"background_color": 0xFF236A93}},
                    )

                    ui.Button(
                        "Robust fit",
                        clicked_fn=lambda: self.fit_mos(True),
                        tooltip="Use the Robust keep % from the editor. Each participant has equal total weight.",
                        style={"Button": {"background_color": 0xFF705628}},
                    )

    def import_mos(self):
        if self.job or self.mos_task:
            return
        self.mos_note.text = "Reading Pilot records..."
        self.mos_task = asyncio.ensure_future(self.load_mos())

    async def load_mos(self):
        try:
            self.verify_scene()
            tracks, summary = await asyncio.to_thread(
                read_tracks, self.mos_folder.model.as_string, self.scene, self.frame
            )
            self.verify_scene()
            if tracks:
                self.set_tracks(tracks)
            self.mos_note.text = summary + (
                "" if tracks else ". Current selection unchanged."
            )
        except (OSError, ValueError, RuntimeError) as exc:
            self.mos_note.text = str(exc)
        finally:
            self.mos_task = None

    def clear_mos(self):
        if not self.mos_task:
            self.set_tracks([])
            self.mos_note.text = "Imported tracks cleared."

    def set_tracks(self, tracks):
        self.mos_tracks = []
        colors = (
            0xFFFFBE65,
            0xFF8F75FF,
            0xFF5CEAFF,
            0xFFFF99CD,
            0xFF88EF91,
            0xFFFFE988,
        )
        with self.mos_rows:
            with ui.VStack(spacing=2):
                for i, track in enumerate(tracks):
                    color = colors[i % len(colors)]
                    show, fit = ui.SimpleBoolModel(True), ui.SimpleBoolModel(True)
                    self.mos_tracks.append((track, color, show, fit))
                    with ui.HStack(height=25):
                        ui.CheckBox(show, width=52)
                        ui.CheckBox(fit, width=45)
                        ui.Label(track.label, style={"color": color})
                        ui.Label(str(track.count), width=80)
                    show.add_value_changed_fn(self.mos_selection)
                    fit.add_value_changed_fn(self.mos_selection)
        self.mos_selection()

    def mos_selection(self, *_):
        shown = sum(show.as_bool for _, _, show, _ in self.mos_tracks)
        selected = sum(fit.as_bool for _, _, _, fit in self.mos_tracks)
        self.mos_total.text = f"{shown} visible     /     {selected} selected for fit"
        self.draw()

    def fit_mos(self, robust=False):
        if self.job or self.mos_task:
            return
        selected = [track for track, _, _, fit in self.mos_tracks if fit.as_bool]
        if not selected:
            self.mos_note.text = "Select at least one track in the Fit column."
            return
        self.apply_fit(
            (p for track in selected for p in track.boundary),
            f"{len(selected)} MOS tracks",
            groups=[(track.person, track.positions) for track in selected]
            if robust
            else None,
        )
        self.mos_note.text = self.status.text

    def fit_walk(self, robust=False):
        self.apply_fit(
            (xy for _, xy in self.walk.points),
            f"{len(self.walk.points)} manual points",
            manual=True,
            groups=[(0, [xy for _, xy in self.walk.points])] if robust else None,
        )

    def select_shape(self, mode):
        if self.job:
            return
        self.shape_mode = mode
        if mode == "Auto":
            self.sync()
            self.status.text = (
                "Auto selected. Fit or Robust fit will choose n by enclosing area."
            )
        else:
            self.edit(
                n=2.0
                if mode == "Ellipse"
                else (4.0 if self.s.orbit.n == 2 else self.s.orbit.n)
            )
            self.status.text = f"{mode} selected. Fit to recompute the bounds."

    def change_n(self, model):
        if not self.syncing and not self.job:
            self.shape_mode = "Superellipse"
            self.edit(n=round(model.as_float, 2))
            self.status.text = (
                "Manual n. Fit again to resize around the selected tracks."
            )

    def apply_fit(self, points, source, manual=False, groups=None):
        if self.job:
            return
        try:
            if groups is None:
                fitted = fit_shape(points, self.s.orbit, self.shape_mode)
                message = f"Fitted {source} + 3% margin. Drag mint handles to resize or pink to rotate."
            else:
                percent = self.keep.model.as_int
                fitted, coverage = fit_robust(
                    groups, self.s.orbit, percent, self.shape_mode
                )
                message = f"Robust {percent}%  /  {source}  /  {coverage:.1%} weighted coverage after margin."
        except ValueError as exc:
            self.status.text = str(exc)
            return
        self.before_mode = self.shape_mode
        self.before_fit = {
            key: getattr(self.s.orbit, key)
            for key in ("cx", "cy", "a", "b", "heading", "n")
        }
        self.edit(**{key: getattr(fitted, key) for key in self.before_fit})
        self.fit()
        if manual:
            self.show_trail.set_value(True)
        self.status.text = f"{self.shape_mode} n={fitted.n:g}  /  {message}"

    def undo_fit(self):
        if self.job or not self.before_fit:
            return
        self.shape_mode = self.before_mode
        self.edit(**self.before_fit)
        self.before_fit = None
        self.fit()
        self.status.text = "Restored the previous shape."

    def fit(self):
        if self.job:
            return
        o = self.s.orbit
        self.anchor = (o.cx, o.cy)
        self.span = 2.7 * o.a
        self.update_top()
        self.draw()

    def zoom(self):
        if self.job:
            return
        self.span *= 1.5
        self.update_top()
        self.draw()

    def switch_view(self):
        if self.job:
            return
        self.aerial = not self.aerial
        self.update_top()

    def change_view_height(self, *_):
        if self.stage and self.top:
            self.update_top()

    def update_top(self):
        f = self.frame
        indoor = self.aerial and self.indoor.as_bool
        distance = self.view_height.model.as_float if indoor else self.span * 2
        self.view_height.enabled = indoor
        with Usd.EditContext(self.stage, self.layer):
            self.top_op.Set(
                matrix(
                    (
                        f.world(*self.anchor, self.s.orbit.height + distance),
                        f.u,
                        f.v,
                        f.n,
                    )
                )
            )
            # Distance * aperture / focal length must equal the overlay span.
            self.projection.text = (
                ("INDOOR" if indoor else "AERIAL")
                + "   /   True scale at orbit height only"
                if self.aerial
                else "ORTHOGRAPHIC   /   RTX may not display Gaussian splats"
            )
            self.top.GetProjectionAttr().Set(
                "perspective" if self.aerial else "orthographic"
            )
            self.top.GetFocalLengthAttr().Set(distance * 10)
            self.top.GetHorizontalApertureAttr().Set(self.span * 10)
            self.top.GetVerticalApertureAttr().Set(self.span * 10)
            self.top.GetClippingRangeAttr().Set(
                Gf.Vec2f(min(0.001, distance / 10), max(self.span * 10, distance * 5))
            )

    def sync(self):
        self.syncing = True
        try:
            o = self.s.orbit
            self.exponent.model.set_value(float(o.n))
            self.shape_note.text = f"{self.shape_mode}   /   Area {o.area:.2f}"
            for key, field in self.fields.items():
                field.model.set_value(getattr(o, key))
            self.slider.max = o.count - 1
            self.slider.model.set_value(self.s.index)
            self.readout.text = f"Frame {self.s.index} / {o.count - 1}     |     {self.s.index / o.fps:.2f} s     |     Last pose {(o.count - 1) / o.fps:.2f} s     |     Video {o.count / o.fps:.2f} s"
        finally:
            self.syncing = False

    def render(self):
        o = self.s.orbit
        if self.manual:
            self.status.text = "Orbit preview. Initial returns to the blue marker."
        self.manual = False
        self.tracked_path = self.cam.GetPath()
        self.vp.fill_frame = False
        self.vp.resolution_scale = 1.0
        self.vp.resolution = (o.width, o.height_px)
        self.vp.camera_path = self.cam.GetPath()
        with Usd.EditContext(self.stage, self.layer):
            self.cam.GetHorizontalApertureAttr().Set(20.0)
            self.cam.GetVerticalApertureAttr().Set(20.0 * o.height_px / o.width)
            self.cam.GetFocalLengthAttr().Set(10 / math.tan(math.radians(o.fov / 2)))
            self.cam.GetClippingRangeAttr().Set(Gf.Vec2f(o.near, o.far))
        self.update_top()
        self.pose()

    def pose(self):
        self.expected = matrix(self.s.orbit.pose(self.s.index, self.frame))
        with Usd.EditContext(self.stage, self.layer):
            self.op.Set(self.expected)
        self.sync()
        self.track(self.expected, jump=not self.s.playing)

    def pause(self):
        self.s.playing = False

    def scrub(self, model):
        if not self.syncing:
            if not self.job:
                self.s.index = model.as_int
                self.preview()
            else:
                self.sync()

    def preview(self):
        if not self.job:
            self.pause()
            self.render()

    def reset(self):
        if not self.job:
            self.show_initial()

    def show_initial(self):
        """Seed manual walking at the corrected camera without visiting orbit frame 0."""
        self.status.text = "Initial camera. Walk freely, then choose Fit walk. Preview jumps to the selected orbit frame."
        self.pause()
        self.manual = True
        self.tracked_path = self.cam.GetPath()
        self.vp.camera_path = self.cam.GetPath()
        with Usd.EditContext(self.stage, self.layer):
            self.op.Set(self.initial.transform)
            self.cam.GetHorizontalApertureAttr().Set(self.initial.horizontalAperture)
            self.cam.GetVerticalApertureAttr().Set(self.initial.verticalAperture)
            self.cam.GetFocalLengthAttr().Set(self.initial.focalLength)
            self.cam.GetClippingRangeAttr().Set(
                Gf.Vec2f(self.initial.clippingRange.min, self.initial.clippingRange.max)
            )
        self.track(self.initial.transform, jump=True)
        self.vp.resolution = (
            self.s.orbit.width,
            round(
                self.s.orbit.width
                * self.initial.verticalAperture
                / self.initial.horizontalAperture
            ),
        )

    def play(self):
        if self.job or self.blocked:
            return
        try:
            self.verify_scene()
        except Exception as exc:  # noqa: BLE001 - report Kit errors at the UI boundary
            self.status.text = str(exc)
            return
        if self.s.index == self.s.orbit.count - 1:
            self.s.index = 0
        self.preview()
        self.started = time.monotonic() - self.s.index / self.s.orbit.fps
        self.s.playing = True

    def aligned(self):
        return self.vp.camera_path == self.cam.GetPath() and Gf.IsClose(
            self.cam.ComputeLocalToWorldTransform(self.vp.time), self.expected, 1e-6
        )

    def tick(self, event):
        if self.job:
            return
        if not self.manual and not self.aligned():
            self.manual = True
            self.pause()
            self.status.text = (
                "Preview returns to the selected frame. Play follows the ellipse."
            )
        if self.manual:
            path = self.vp.camera_path
            if not path:
                return
            camera = UsdGeom.Camera.Get(self.stage, path)
            if camera:
                self.track(
                    camera.ComputeLocalToWorldTransform(self.vp.time),
                    jump=path != self.tracked_path,
                )
                self.tracked_path = path
        elif self.s.playing:
            o = self.s.orbit
            index = min(o.count - 1, int((time.monotonic() - self.started) * o.fps))
            if index != self.s.index:
                self.s.index = index
                self.pose()
            if index == o.count - 1:
                self.pause()

    def signature(self):
        stat = self.path.stat()
        return stat.st_size, stat.st_mtime_ns, stat.st_ino

    def verify_scene(self):
        info = self.source_stat
        check(
            (info.st_size, info.st_mtime_ns, info.st_ino) == self.signature(),
            "Source changed. Reopen scene.",
        )
        live = scene_info(
            self.stage, self.path, self.frame, self.initial, self.scene["sha256"]
        )
        for key, value in self.scene.items():
            check(live[key] == value, "Scene changed: " + key)

    def output(self, suffix, version=None):
        version = version or (1 if self.s.orbit.n == 2 else 2)
        folder = self.folder.model.as_string.strip()
        check(folder, "Choose an output directory")
        return Path(folder).expanduser() / (
            self.path.stem + f".ellipse-calibration.v{version}." + suffix
        )

    def store(self):
        if self.job:
            return
        try:
            self.verify_scene()
            path = self.output("json")
            save(path, payload(self.s.orbit, self.scene), self.pending == path)
            self.pending = None
            self.status.text = "Saved " + str(path)
        except FileExistsError:
            self.pending = path
            self.status.text = "File exists. Click Save again to replace " + path.name
        except Exception as exc:  # noqa: BLE001 - report Kit errors at the UI boundary
            self.status.text = str(exc)

    def restore(self, rebind=False):
        if self.job:
            return
        self.pause()
        try:
            self.verify_scene()
            path = self.output("json")
            if not path.exists():
                path = self.output("json", 2 if self.s.orbit.n == 2 else 1)
            orbit = load(path, self.scene, rebind)
        except Exception as exc:  # noqa: BLE001 - report Kit errors at the UI boundary
            self.blocked = True
            self.status.text = "Play and export blocked. " + str(exc)
            return
        self.pending = None
        self.blocked = False
        self.before_fit = None
        self.shape_mode = "Ellipse" if orbit.n == 2 else "Superellipse"
        self.s.orbit = orbit
        self.s.index = 0
        self.render()
        self.fit()
        self.status.text = f"Loaded {path.name} • paused at frame 0"

    def export(self):
        if self.job or self.blocked:
            return
        try:
            self.verify_scene()
            check(shutil.which("ffmpeg"), "ffmpeg not found on PATH")
            path = self.output("mp4")
            check(not path.exists(), "Movie exists. Choose another output folder.")
            path.parent.mkdir(exist_ok=True, parents=True)
            self.preview()
            self.drag = None
            self.job = asyncio.ensure_future(self.capture(path))
            self.job.add_done_callback(self.capture_done)
        except Exception as exc:  # noqa: BLE001 - report Kit errors at the UI boundary
            self.status.text = str(exc)

    def capture_done(self, task):
        # A cancellation before the coroutine starts bypasses its finally block.
        if self.job is task:
            self.job = None
            self.status.text = "Export cancelled"

    def cancel(self):
        if self.job:
            self.job.cancel()

    async def capture(self, path):
        o = self.s.orbit
        old = self.s.index
        process = None
        try:
            with tempfile.TemporaryDirectory(dir=path.parent) as folder:
                for i in range(o.count):
                    self.s.index = i
                    self.pose()
                    self.status.text = f"Capturing observation   {i + 1} / {o.count}"
                    await asyncio.wait_for(self.vp.wait_for_rendered_frames(4), 60)
                    check(self.aligned(), "Camera moved during export")
                    dest = Path(folder) / f"{i:06}.png"
                    cap = vu.capture_viewport_to_file(self.vp, str(dest))
                    await asyncio.wait_for(cap.wait_for_result(), 60)
                    # Renderer acknowledges scheduling before the PNG writer finishes.
                    deadline = time.monotonic() + 30
                    while not complete_png(dest, o.width, o.height_px):
                        check(
                            time.monotonic() < deadline,
                            "PNG incomplete or resolution mismatch",
                        )
                        await omni.kit.app.get_app().next_update_async()
                    check(self.aligned(), "Camera moved during capture")
                movie = Path(folder) / "route.mp4"
                process = await asyncio.create_subprocess_exec(
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-framerate",
                    str(o.fps),
                    "-i",
                    folder + "/%06d.png",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-crf",
                    "17",
                    str(movie),
                )
                check(await process.wait() == 0, "ffmpeg failed")
                os.link(movie, path)
                self.status.text = "Exported " + str(path)
        except asyncio.CancelledError:
            if process and process.returncode is None:
                process.terminate()
                await process.wait()
            if self.job is asyncio.current_task():
                self.status.text = "Export cancelled"
        except Exception as exc:  # noqa: BLE001 - report Kit errors at the UI boundary
            self.status.text = "Export failed: " + str(exc)
        finally:
            if self.job is asyncio.current_task():
                self.job = None
                self.s.index = old
                self.render()
