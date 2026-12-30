"""Pilot practice and configured evaluation blocks, isolated from legacy MOS."""

import asyncio
import ctypes
import json
import logging
import os
import subprocess
import time
from pathlib import Path

import carb.input as ci
import omni.appwindow
import omni.kit.app
import omni.ui as ui
import omni.usd
from omni.kit.viewport.utility import get_active_viewport_window
from omni.kit.widget.viewport.display_delegate import ViewportDisplayDelegate
from pxr import Gf, UsdGeom

from .pilot_prefetch import ScenePrefetch
from .pilot_trajectory import Trajectory
from .pilot_ratings import rating_labels, save_rating

WIDTH, HEIGHT, FPS = 832, 480, 24


def load_items(manifest=None):
    """The rehearsal list is independent of any formal experiment order."""
    path = Path(manifest) if manifest is not None else Path(os.environ.get("PILOT_ITEMS", Path(__file__).with_name("pilot_demo.json")))
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, list) or not entries:
        raise ValueError("Expected a non-empty practice list")
    items = []
    for entry in entries:
        mode, asset = entry["mode"], Path(entry["path"])
        suffix = {"video": ".mp4", "interactive": ".usdz"}[mode]
        if not asset.is_absolute() or asset.suffix.lower() != suffix or not asset.is_file():
            raise ValueError(f"Invalid {mode} practice asset: {asset}")
        items.append((mode, str(asset)))
    return items


async def wait(n=1):
    for _ in range(n):
        await omni.kit.app.get_app().next_update_async()


def decode(path, width=WIDTH, height=HEIGHT, count=600):
    # One short practice clip at a time. Reject other formats before decoding.
    info = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,nb_frames,r_frame_rate:frame=best_effort_timestamp_time",
                "-of",
                "json",
                str(path),
            ],
            timeout=45,
        )
    )
    stream = info["streams"][0]
    pts = [float(f["best_effort_timestamp_time"]) for f in info["frames"]]
    if (stream["width"], stream["height"], len(pts)) != (width, height, count) or any(
        abs(t - i / FPS) > 0.00001 for i, t in enumerate(pts)
    ):
        raise ValueError(f"Expected {count} frames at {FPS} Hz, {width}x{height}")
    args = [
        "ffmpeg",
        "-nostdin",
        "-loglevel",
        "error",
        "-xerror",
        "-i",
        str(path),
        "-map",
        "0:v:0",
        "-vsync",
        "0",
    ]
    raw = subprocess.check_output(args + ["-pix_fmt", "rgba", "-f", "rawvideo", "-"], timeout=90)
    if len(raw) != len(pts) * width * height * 4:
        raise ValueError("Truncated decode")
    return bytearray(raw)


async def play(provider, frames, width=WIDTH, height=HEIGHT):
    capsule = ctypes.pythonapi.PyCapsule_New
    capsule.restype = ctypes.py_object
    capsule.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p)
    base = ctypes.addressof(ctypes.c_ubyte.from_buffer(frames))
    start = time.perf_counter()
    stride = width * height * 4
    count = len(frames) // stride
    for index in range(count):
        provider.set_raw_bytes_data(
            capsule(base + index * stride, None, None), [width, height], strict=True
        )
        sent = time.perf_counter()
        deadline = start + (index + 1) / FPS
        if index == count - 1:
            deadline = max(deadline, sent + 1 / FPS)
        await wait()
        while time.perf_counter() < deadline:
            await wait()
    return count


class SharedDisplay(ViewportDisplayDelegate):
    def create(self, ui_frame, prev, *args, **kwargs):
        with ui_frame:
            with ui.ZStack():
                ui.Rectangle(style={"background_color": 0xFF181818})
                with ui.VStack(spacing=0):
                    ui.Spacer()
                    with ui.HStack(height=480, spacing=0):
                        ui.Spacer()
                        with ui.ZStack(width=832, height=480):
                            self.live = ui.Frame(width=832, height=480)
                            self.movie = ui.Frame(width=832, height=480, visible=False)
                        ui.Spacer()
                    ui.Spacer()
                with ui.VStack(spacing=0):
                    self.top = ui.Frame(height=72)
                    ui.Spacer()
                    self.bottom = ui.Frame(height=70)
        return super().create(self.live, prev)


def size_viewport(win):
    widget = win.viewport_widget
    api = win.viewport_api
    widget.fill_frame = widget.expand_viewport = api.fill_frame = False
    api.resolution_scale = 1.0
    widget.set_resolution((WIDTH, HEIGHT))
    api.resolution = (WIDTH, HEIGHT)


async def open_scene(path, win):
    """Apply the Matrix rehearsal camera on the session layer only."""
    ctx = omni.usd.get_context()
    vp = win.viewport_api
    ok, error = await ctx.open_stage_async(path)
    if not ok:
        raise RuntimeError(str(error))
    stage = ctx.get_stage()
    if not any(p.GetAttribute("omni:nurec:isNuRecVolume").Get() for p in stage.Traverse()):
        raise ValueError("Expected a NuRec stage")
    stage.SetEditTarget(stage.GetSessionLayer())
    # Matrix ERP centre convention used for the R3 route previews.
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.Xformable(stage.GetPrimAtPath("/World")).MakeMatrixXform().Set(
        Gf.Matrix4d(1, 0, 0, 0, 0, -1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1)
    )
    camera = UsdGeom.Camera.Define(stage, "/PilotCamera")
    camera.CreateHorizontalApertureAttr(20.955)
    camera.CreateVerticalApertureAttr(20.955 * HEIGHT / WIDTH)
    camera.CreateFocalLengthAttr(20.955 / 2)
    camera.CreateClippingRangeAttr(Gf.Vec2f(0.001, 100000))

    def center():
        camera.MakeMatrixXform().Set(Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(0, 0, 5.000001)))
        vp.camera_path = "/PilotCamera"

    center()
    size_viewport(win)
    await asyncio.wait_for(vp.wait_for_rendered_frames(12), 180)
    center()
    size_viewport(win)
    await asyncio.wait_for(vp.wait_for_rendered_frames(20), 60)


BG, FG, MUTED, LINE, ACCENT = 0xFF202020, 0xFFF5F5F5, 0xFFBDBDBD, 0xFF474747, 0xFFDEDEDE
CENTER = ui.Alignment.CENTER
FLAGS = (
    ui.WINDOW_FLAGS_NO_TITLE_BAR
    | ui.WINDOW_FLAGS_NO_RESIZE
    | ui.WINDOW_FLAGS_NO_MOVE
    | ui.WINDOW_FLAGS_NO_SCROLLBAR
)


def text(label, size=18, color=FG, height=32, align=CENTER, **kwargs):
    return ui.Label(
        label, height=height, alignment=align, style={"color": color, "font_size": size}, **kwargs
    )


def rule():
    ui.Rectangle(height=1, style={"background_color": LINE})


def button(label, callback, primary=True, width=240):
    style = {
        "Button": {"background_color": ACCENT if primary else 0xFF383838, "border_radius": 6},
        "Button:hovered": {"background_color": 0xFFFFFFFF if primary else 0xFF535353},
        "Button:pressed": {"background_color": 0xFFAAAAAA if primary else 0xFF666666},
        "Button.Label": {"color": 0xFF171717 if primary else FG, "font_size": 18, "alignment": CENTER},
    }
    return ui.Button(label, width=width, height=48, style=style, clicked_fn=callback)


class RatingRows:
    """Shared Pilot prompts and controls. Persistence belongs to Practice only."""

    def tr(self, zh, en):
        return zh if self.zh else en

    def select_score(self, key, value):
        if self.phase != "rating" or self.allowed != ("submit",):
            return
        self.scores[key] = value
        for score, control in self.controls[key].items():
            control.style = self.score_style(score == value)
        self.submit.enabled = len(self.scores) == 3
        self.status.text = self.tr(f"已填寫 {len(self.scores)} / 3", f"{len(self.scores)} / 3 answered")

    @staticmethod
    def score_style(selected):
        return {
            "Button": {"background_color": 0xFFD6DD7A if selected else 0xFF414141, "border_radius": 5},
            "Button:hovered": {"background_color": 0xFFD6DD7A if selected else 0xFF666666},
            "Button.Label": {"color": BG if selected else FG, "font_size": 19, "alignment": CENTER},
        }

    def rating_questions(self):
        if self.video:
            exploration = self.tr(
                "就影片中的移動範圍，以及移動或轉向時的畫面穩定性而言，可探索性如何？",
                "How far does the camera travel, and how stable is the scene as the camera moves or turns?",
            )
        else:
            exploration = self.tr(
                "考量能探索的範圍，以及移動或轉向時的畫面穩定性，這個場景的可探索性如何？",
                "How far could you explore, and how stable was the scene as you moved or turned?",
            )
        return (
            ("E", self.tr("可探索性", "Explorability"), exploration),
            ("F", self.tr("呈現品質", "Fidelity"), self.tr(
                "場景中的物件表面、紋理與細節呈現得有多清晰、完整？",
                "How clear and complete are the surfaces, textures and fine details in this scene?",
            )),
            ("C", self.tr("場景內部一致性", "Coherence"), self.tr(
                "物件的結構、擺放和彼此關係，是否符合整體情境與空間用途？",
                "How well do the objects, their structure and their arrangement fit the setting and its purpose?",
            )),
        )

    def build_rating_rows(self):
        left = ui.Alignment.LEFT_CENTER
        labels = rating_labels(self.language, self.video)
        for key, title, question in self.rating_questions():
            ui.Spacer(height=10)
            text(key + "    " + title, 20, FG, 26, left)
            text(question, 17, MUTED, 30, left)
            self.controls[key] = {}
            with ui.HStack(height=44, spacing=8):
                for value, label in labels.items():
                    if value is None:
                        ui.Spacer(width=8)
                    self.controls[key][value] = ui.Button(
                        label, width=176 if value is None else 120 if self.video else 160,
                        height=44, style=self.score_style(False),
                        clicked_fn=lambda k=key, v=value: self.select_score(k, v))


class Practice(RatingRows):
    def __init__(self, language, items, session_id, *, formal_root=None, participant_code=None, start_at=1):
        self.formal_root = formal_root
        self.formal = formal_root is not None
        self.participant_code = participant_code
        self.start_at = start_at
        self.trajectory = None
        self.session_id = session_id
        self.language = language
        self.zh = language == "zh-TW"
        self.items = items
        root = os.environ.get("PILOT_SSD_DIR")
        self.prefetch = ScenePrefetch(root) if root else None
        self.phase = "initial"
        self.n = 0
        self.replays = 0
        self.played = []
        self.win = get_active_viewport_window()
        self.win.visible = True
        self.vp = self.win.viewport_api
        self.widget = self.win.viewport_widget
        self.previous = self.widget.display_delegate
        self.was_fill = self.vp.fill_frame
        self.was_expand = self.widget.expand_viewport
        self.was_resolution = None if self.widget.fill_frame else self.widget.full_resolution
        self.was_scale = self.vp.resolution_scale
        size_viewport(self.win)
        self.display = SharedDisplay(self.vp)
        self.widget.display_delegate = self.display
        self.device = omni.appwindow.get_default_app_window().get_keyboard()
        self.inputs = ci.acquire_input_interface()
        self.action = None
        self.allowed = ()
        self.down = set()
        self.buttons = {}

        self.cover = ui.Window(
            "Item transition",
            width=ui.Workspace.get_main_window_width(),
            height=ui.Workspace.get_main_window_height(),
            position_x=0,
            position_y=0,
            flags=FLAGS,
        )
        self.block = ui.Window(
            "Film input",
            width=ui.Workspace.get_main_window_width(),
            height=ui.Workspace.get_main_window_height(),
            position_x=0,
            position_y=0,
            flags=FLAGS | ui.WINDOW_FLAGS_NO_BACKGROUND,
            visible=False,
        )
        with self.block.frame:
            ui.Rectangle(style={"background_color": 0x00000000})

        self.keys = asyncio.ensure_future(self.poll_keys())

    def choose(self, action):
        if action == "submit" and len(self.scores) != 3:
            return
        if action in self.allowed and self.action is None:
            self.action = action
            if action in self.buttons:
                self.buttons[action].text = {
                    "start": self.tr("即將開始", "Starting"),
                    "next": self.tr("已確認", "Confirmed"),
                    "replay": self.tr("即將重播", "Replaying"),
                }[action]
            self.allowed = ()

    async def poll_keys(self):
        previous = set()
        while True:
            await wait()
            held = {
                k
                for k in (ci.KeyboardInput.ENTER, ci.KeyboardInput.SPACE)
                if self.inputs.get_keyboard_value(self.device, k) > 0.5
            }
            if self.allowed:
                self.down.update(held - previous)
                for key in self.down - held:
                    if key == ci.KeyboardInput.SPACE:
                        self.choose("replay")
                    elif self.allowed and self.phase != "rating":
                        self.choose(self.allowed[0])
            self.down.intersection_update(held)
            previous = held

    def title(self):
        return (
            self.tr("影片觀看", "Video viewing")
            if self.video
            else self.tr("互動探索", "Interactive exploration")
        )

    def header(self):
        with ui.HStack(height=42):
            text(
                self.tr(
                    f"第 {self.n:02} / {len(self.items):02} 題",
                    f"Item {self.n:02} / {len(self.items):02}",
                ),
                17,
                MUTED,
                42,
                ui.Alignment.LEFT_CENTER,
                width=180,
            )
            text(self.title(), 21, FG, 42)
            text(self.tr("正式評分", "Main study") if self.formal else "E3DQA", 16, MUTED, 42, ui.Alignment.RIGHT_CENTER, width=180)

    def card(self, phase):
        self.phase = phase
        self.allowed = ()
        self.action = None
        self.down.clear()
        self.buttons.clear()
        self.cover.visible = True
        self.cover.focus()
        self.cover.frame.clear()
        finished = phase == "confirm"
        loading = phase == "loading"

        with self.cover.frame:
            with ui.ZStack():
                ui.Rectangle(style={"background_color": BG})
                with ui.HStack():
                    ui.Spacer()
                    with ui.VStack(width=832, spacing=0):
                        ui.Spacer(height=27)
                        self.header()
                        rule()
                        ui.Spacer()
                        text(
                            (
                                self.tr("本題結束", "Item complete")
                                if finished
                                else self.tr("準備下一題", "Next item")
                                if self.n > 1
                                else self.tr("開始前請確認", "Before you begin")
                            ),
                            18,
                            MUTED,
                            38,
                        )
                        title = (
                            (
                                self.tr("影片播放完畢", "Video finished")
                                if self.video
                                else self.tr("探索結束", "Exploration finished")
                            )
                            if finished
                            else self.title()
                        )
                        text(title, 36, FG, 72)
                        ui.Spacer(height=8)
                        if finished:
                            description = (
                                self.tr(
                                    "可以重新觀看本片，或確認後繼續。",
                                    "Replay this video or confirm to continue.",
                                )
                                if self.video
                                else self.tr(
                                    "請確認已完成本題探索。",
                                    "Confirm that you have finished exploring this scene.",
                                )
                            )
                        elif self.video:
                            description = self.tr(
                                "畫面會自動移動，請完整觀看。播放完畢後可以重播。",
                                "Watch the full video. The camera moves automatically. You can replay it afterward.",
                            )
                        else:
                            description = self.tr(
                                "按住滑鼠右鍵拖曳以轉向，搭配 W、A、S、D 移動。",
                                "Hold the right mouse button and drag to look around. Use W, A, S, D to move.",
                            )
                        text(description, 19, FG, 40)
                        ui.Spacer(height=30)
                        with ui.HStack(height=48, spacing=14):
                            ui.Spacer()
                            if loading:
                                text(
                                    self.tr("正在準備畫面…", "Preparing the next view…"),
                                    18,
                                    MUTED,
                                    48,
                                    width=270,
                                )
                            else:
                                if finished and self.video:
                                    self.buttons["replay"] = button(
                                        self.tr("重新播放", "Replay"),
                                        lambda: self.choose("replay"),
                                        False,
                                        190,
                                    )
                                label = (
                                    self.tr("進入評分", "Rate this item")
                                    if finished
                                    else (
                                        self.tr("開始播放", "Start video")
                                        if self.video
                                        else self.tr("開始探索", "Start exploring")
                                    )
                                )
                                action = "next" if finished else "start"
                                self.buttons[action] = button(label, lambda: self.choose(action))
                            ui.Spacer()
                        ui.Spacer(height=16)
                        hint = (
                            " "
                            if loading
                            else (
                                self.tr(
                                    "空白鍵  重播      Enter  確認",
                                    "Space to replay      Enter to confirm",
                                )
                                if finished and self.video
                                else self.tr("Enter  確認", "Enter to confirm")
                                if finished
                                else self.tr("準備好後，按 Enter 開始", "Press Enter when ready")
                            )
                        )
                        text(hint, 16, MUTED, 30)
                        ui.Spacer()
                        rule()
                        with ui.HStack(height=56, spacing=8):
                            for i in range(len(self.items)):
                                with ui.VStack():
                                    ui.Spacer()
                                    ui.Rectangle(
                                        height=4,
                                        style={"background_color": ACCENT if i < self.n else LINE},
                                    )
                                    ui.Spacer()
                    ui.Spacer()

    def bar(self, d):
        d.top.clear()
        d.bottom.clear()
        with d.top:
            with ui.HStack():
                ui.Spacer()
                with ui.VStack(width=832):
                    ui.Spacer()
                    self.header()
                    rule()
                ui.Spacer()
        with d.bottom:
            with ui.HStack():
                ui.Spacer()
                with ui.VStack(width=832):
                    rule()
                    with ui.HStack(height=54):
                        text(
                            self.tr("播放完畢後可重播", "Replay available after playback")
                            if self.video
                            else self.tr(
                                "右鍵拖曳  轉向      W A S D  移動",
                                "Right-drag to look around      W A S D to move",
                            ),
                            16,
                            MUTED,
                            52,
                            ui.Alignment.LEFT_CENTER,
                        )
                        text(
                            self.tr("播放中", "Playing")
                            if self.video
                            else self.tr("Enter  結束探索", "Enter to finish exploring"),
                            17,
                            FG,
                            52,
                            ui.Alignment.RIGHT_CENTER,
                            width=240,
                        )
                ui.Spacer()

    async def receive(self, *actions):
        self.action = None
        self.down.clear()
        self.allowed = actions
        while self.action is None:
            await wait()
        choice = self.action
        self.action = None
        if choice in self.buttons:
            await asyncio.sleep(0.2)
        return choice

    async def wait_for_release(self):
        mouse = omni.appwindow.get_default_app_window().get_mouse()
        movement = (ci.KeyboardInput.W, ci.KeyboardInput.A, ci.KeyboardInput.S, ci.KeyboardInput.D)
        while self.inputs.get_mouse_value(mouse, ci.MouseInput.RIGHT_BUTTON) or any(
            self.inputs.get_keyboard_value(self.device, key) for key in movement
        ):
            await wait()

    async def watch(self, frames):
        provider = ui.ByteImageProvider()
        display = self.display
        with display.movie:
            ui.ImageWithProvider(provider, width=WIDTH, height=HEIGHT)
        display.movie.visible = True
        display.live.visible = False
        self.block.visible = True
        self.cover.visible = False
        self.block.focus()
        try:
            count = await play(provider, frames)
            self.played.append((self.n, self.replays, count))
            self.card("confirm")
            await wait(3)
        finally:
            if self.block is not None:
                self.block.visible = False
                display.movie.visible = False
                display.live.visible = True
                display.movie.clear()

    async def rate(self):
        self.phase = "rating"
        self.buttons.clear()
        self.scores = {}
        self.controls = {}
        self.cover.frame.clear()
        left = ui.Alignment.LEFT_CENTER
        with self.cover.frame, ui.ZStack():
            ui.Rectangle(style={"background_color": BG})
            with ui.HStack():
                ui.Spacer()
                with ui.VStack(width=832):
                    ui.Spacer(height=18)
                    self.header()
                    rule()
                    text(self.tr("正式評分", "Study rating") if self.formal else self.tr("練習評分", "Practice rating"), 26, FG, 42, left)
                    guide = self.tr("請根據剛才的探索體驗，分別評估以下三個面向。",
                                    "Rate each aspect separately based on your exploration.")
                    if self.video:
                        guide = self.tr("請只根據影片評分。若影片提供的資訊不足，該項可選「無法判定」。",
                                        "Rate only what you saw in the video. Choose Unable to judge if evidence is insufficient.")
                    text(guide, 17, MUTED, 26, left)
                    self.build_rating_rows()
                    ui.Spacer(height=18)
                    rule()
                    ui.Spacer(height=16)
                    with ui.HStack(height=48):
                        self.status = text(self.tr("已填寫 0 / 3", "0 / 3 answered"), 18, FG, 48, left)
                        self.submit = button(self.tr("提交評分", "Submit rating") if self.formal else self.tr("提交練習評分", "Submit practice rating"),
                                             lambda: self.choose("submit"))
                        self.submit.enabled = False
                    text(self.tr("提交後無法修改本題評分。", "You cannot change this rating after submission.")
                         if self.formal else self.tr("送出前可修改，練習分數不列入正式結果。",
                                 "You can change your answers before submitting. Practice is excluded from results."),
                         16, MUTED, 42, left)
                    ui.Spacer()
                ui.Spacer()
        while True:
            await self.receive("submit")
            self.submit.enabled = False
            self.status.text = self.tr("儲存中…", "Saving…")
            try:
                self.saved_path = await asyncio.to_thread(
                    save_rating, self.session_id, self.language, self.n,
                    self.items[self.n - 1], self.replays, self.scores.copy(),
                    formal_root=self.formal_root, participant_code=self.participant_code,
                    trajectory=self.trajectory)
            except (OSError, ValueError):
                logging.getLogger(__name__).exception("Pilot rating save failed")
                self.status.text = self.tr("未儲存，請重試或聯絡主持人。", "Not saved. Retry or ask for help.")
                self.submit.enabled = True
                continue
            break
        self.phase = "saved"
        self.status.text = (self.tr("本題評分已儲存。", "Rating saved.") if self.formal else
                            self.tr("練習評分已儲存，不列入正式結果。", "Saved. Excluded from formal results."))
        finish = self.tr("完成評分", "Finish study") if self.formal else self.tr("完成練習", "Finish practice")
        self.submit.text = (finish if self.n == len(self.items)
                            else self.tr("下一題", "Next item"))
        self.submit.set_clicked_fn(lambda: self.choose("continue"))
        self.submit.enabled = True
        await self.receive("continue")
        self.controls.clear()

    async def explore(self):
        if not self.formal:
            await self.receive("finish")
            return
        stage = omni.usd.get_context().get_stage()
        track = Trajectory(self.vp.camera_path, UsdGeom.GetStageUpAxis(stage),
                           UsdGeom.GetStageMetersPerUnit(stage))
        self.action = None
        self.down.clear()
        self.allowed = ("finish",)
        while True:
            track.capture(self.vp)
            if self.action == "finish":
                self.action = None
                break
            await wait()
        self.trajectory = track.data

    async def run(self):
        for index in range(self.start_at, len(self.items) + 1):
            mode, path = self.items[index - 1]
            self.trajectory = None
            self.n = index
            self.video = mode == "video"
            self.replays = 0
            self.card("loading")
            await wait(8)
            if self.video:
                frames = await asyncio.to_thread(decode, path)
            else:
                selected = await self.prefetch.resolve(path) if self.prefetch else path
                try:
                    await open_scene(selected, self.win)
                except (RuntimeError, ValueError, OSError):
                    if selected == path:
                        raise
                    logging.getLogger(__name__).warning("SSD scene failed, retrying the source")
                    selected = path
                    await open_scene(path, self.win)
                if self.prefetch:
                    self.prefetch.opened(selected)
            self.bar(self.display)
            if tuple(self.display.size) != (WIDTH, HEIGHT):
                raise RuntimeError("Unexpected canvas size")
            if not self.video and tuple(self.vp.frame_info.get("resolution", ())) != (WIDTH, HEIGHT):
                raise RuntimeError("Unexpected viewport resolution")
            self.card("ready")
            if self.prefetch and self.prefetch.pending is None:
                for kind, source in self.items[index:]:
                    if kind == "interactive":
                        self.prefetch.schedule(source)
                        break
            await self.receive("start")
            await self.wait_for_release()
            while True:
                self.phase = "active"
                if self.video:
                    await self.watch(frames)
                    choice = await self.receive("next", "replay")
                    if choice == "replay":
                        self.replays += 1
                        continue
                    del frames
                else:
                    self.cover.visible = False
                    self.win.focus()
                    await self.explore()
                    self.card("confirm")
                    await self.receive("next")
                break
            await self.rate()
        self.phase = "complete"

    def destroy(self):
        if self.prefetch:
            self.prefetch.close()
        self.keys.cancel()
        self.buttons.clear()
        self.block.destroy()
        self.block = None
        self.cover.destroy()
        self.widget.display_delegate = self.previous
        self.vp.fill_frame = self.was_fill
        self.widget.expand_viewport = self.was_expand
        self.vp.resolution_scale = self.was_scale
        self.widget.set_resolution(self.was_resolution or (0, 0))
