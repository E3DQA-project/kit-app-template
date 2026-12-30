"""Ungraded Pilot self-check. No reference scores or participant records."""
import asyncio
import logging
from pathlib import Path

import omni.ui as ui

from .pilot_practice import ACCENT, FG, MUTED, RatingRows, button, decode, play, rule, text

CLIP = Path("/mnt/NAS/pierce/E3DQA_dataset/kit-test-runs/results/20261228-pilot-comprehension-v1/media/check-0106.mp4")
LEFT = ui.Alignment.LEFT_CENTER
CUES = {
    "zh-TW": (
        ("E    可探索性", "橫移時，跟著藍色扶手椅和檯面邊緣看。", "檯面右端是否隨移動拉長？只在換視角時出現的變形，請評在 E。"),
        ("F    呈現品質", "比較盆栽的葉片、沙發接縫和廚房裡的物件。", "哪些細節能分辨？哪些即使停在同一個視角看，也糊在一起？"),
        ("C    場景內部一致性", "沙發、扶手椅和茶几的擺法適合在這間客廳坐下來交談嗎？", "花瓶和盆栽是否有合理的支撐？家具的大小和位置有沒有擋住通道？"),
    ),
    "en": (
        ("E    Explorability", "Follow the blue armchair and counter edge as the camera moves sideways.",
         "Does the edge stretch? Rate distortion that appears only as you move under E."),
        ("F    Fidelity", "Compare the leaves, sofa seams and objects in the kitchen.",
         "Which details stand out? Which blend together even in a single view?"),
        ("C    Coherence", "Do the sofa, armchair and coffee table make sense for a conversation in this room?",
         "Are the vase and plant supported? Does the furniture leave room to walk through?"),
    ),
}


class KnowledgeCheck(RatingRows):
    video = True

    def __init__(self, language, back, advance):
        self.language = language
        self.zh = language == "zh-TW"
        self.back = back
        self.advance = advance
        self.phase = "watch"
        self.after_play = "rating"
        self.allowed = ()
        self.scores = {}
        self.controls = {}
        self.frames = self.task = None
        self.watched = False

    def build(self):
        self.frame = ui.Frame(width=832)
        self.frame.set_build_fn(self.render)

    def render(self):
        with ui.VStack(spacing=0):
            ui.Spacer(height=10)
            with ui.HStack(height=30):
                text(self.tr("理解檢查    /    影片", "Knowledge check    /    Video"), 18, ACCENT, 30, LEFT)
                text("E3DQA    /    8   /   9", 16, ACCENT, 30, ui.Alignment.RIGHT_CENTER)
            rule()
            if self.phase == "watch":
                self.provider = ui.ByteImageProvider()
                ui.ImageWithProvider(self.provider, width=832, height=480)
                self.status = text(self.tr("載入中…", "Loading…"), 17, MUTED, 26)
                with ui.HStack(height=48):
                    button(self.tr("返回", "Back"), self.back, False, 140)
                    ui.Spacer()
                    self.replay = button(self.tr("重播", "Replay"), self.start, False, 160)
                    ui.Spacer(width=12)
                    label = (self.tr("回到觀察重點", "Back to cues") if self.after_play == "feedback"
                             else self.tr("自行評分", "Rate the clip"))
                    self.next = button(label, self.proceed)
                self.start()
            elif self.phase == "rating":
                ui.Spacer(height=14)
                text(self.tr("先自行評分", "Rate the clip"), 26, FG, 42, LEFT)
                text(self.tr("只根據影片判斷。資訊不足時，該項可選「無法判定」。",
                             "Rate only what you saw. Choose Unable to judge for any aspect with too little evidence."),
                     17, MUTED, 30, LEFT)
                self.controls = {}
                self.build_rating_rows()
                ui.Spacer(height=15)
                self.status = text("", 18, FG, 32, LEFT)
                text(self.tr("可修改答案。這一題不會儲存，也沒有標準分數。",
                             "You can revise your answers. They are not saved. There are no target scores."),
                     17, MUTED, 32, LEFT)
                ui.Spacer()
                with ui.HStack(height=48):
                    self.replay = button(self.tr("重播", "Replay"), self.watch_again, False, 160)
                    ui.Spacer()
                    self.submit = button(self.tr("揭示觀察重點", "Review cues"), self.reveal)
                    self.submit.enabled = False
                self.status.text = self.tr("已填寫 0 / 3", "0 / 3 answered")
                for key, value in self.scores.copy().items():
                    self.select_score(key, value)
            elif self.phase == "feedback":
                ui.Spacer(height=14)
                text(self.tr("回想你的判斷", "Reflect on your ratings"), 26, FG, 42, LEFT)
                text(self.tr("請對照你剛才看到的現象。三個面向可有不同判斷。",
                             "Compare these cues with what you saw. Each aspect can lead to a different judgment."),
                     17, MUTED, 32, LEFT)
                for title, first, second in CUES[self.language]:
                    ui.Spacer(height=16)
                    text(title, 21, ACCENT, 32, LEFT)
                    text(first, 18, FG, 30, LEFT)
                    text(second, 18, FG, 30, LEFT)
                    ui.Spacer(height=8)
                    rule()
                ui.Spacer()
                with ui.HStack(height=48):
                    self.replay = button(self.tr("再看一次", "Watch again"), self.watch_again, False, 160)
                    ui.Spacer()
                    self.next = button(self.tr("進入練習", "Start practice"), self.advance)
            ui.Spacer(height=12)

    def start(self):
        if self.phase != "watch" or self.task is not None:
            return
        self.watched = self.next.enabled = self.replay.enabled = False
        self.replay.text = self.tr("重播", "Replay")
        self.status.text = self.tr("載入中…", "Loading…")
        self.task = asyncio.ensure_future(self.show())

    async def show(self):
        try:
            if self.frames is None:
                self.frames = await asyncio.to_thread(decode, CLIP, 832, 480, 288)
            self.status.text = self.tr("播放中，結束後可重播。", "Playing. You can replay when the clip ends.")
            self.watched = await play(self.provider, self.frames) == 288
            self.status.text = self.tr("播放完畢", "Playback complete")
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("Knowledge check playback failed")
            self.status.text = self.tr("影片無法播放，請重試或聯絡主持人。", "Cannot play clip. Retry or ask for help.")
            self.replay.text = self.tr("重試", "Retry")
        finally:
            if self.task is asyncio.current_task():
                self.task = None
                self.next.enabled = self.watched
                self.replay.enabled = True

    def proceed(self):
        if self.phase == "watch" and self.watched and self.task is None:
            self.phase = self.after_play
            self.allowed = ("submit",) if self.phase == "rating" else ()
            self.frame.rebuild()

    def watch_again(self):
        if self.phase in ("rating", "feedback"):
            self.after_play = self.phase
            self.phase = "watch"
            self.allowed = ()
            self.watched = False
            self.frame.rebuild()

    def reveal(self):
        if self.phase == "rating" and set(self.scores) == set("EFC"):
            self.phase = "feedback"
            self.allowed = ()
            self.scores.clear()
            self.controls.clear()
            self.frame.rebuild()

    def close(self):
        self.phase = "closed"
        self.allowed = ()
        if self.task is not None:
            self.task.cancel()
            self.task = None
        self.frames = self.provider = None
        self.controls.clear()
        self.scores.clear()
