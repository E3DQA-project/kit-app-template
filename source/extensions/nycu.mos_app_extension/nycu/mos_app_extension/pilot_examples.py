"""Practice-only paired clips. A and B are observation aids, never score keys."""
import asyncio
import logging
import os
from pathlib import Path

import omni.ui as ui

from .pilot_practice import decode, play
from .ui_theme import PARTICIPANT_ACCENT, TEXT_PRIMARY, primary_button_style

MEDIA = Path("/mnt/NAS/pierce/E3DQA_dataset/kit-test-runs/results/20261228-pilot-tutorial-v1/media")
CLIPS = {3: "01-E", 4: "02-F", 6: "04-EF"}
# Prompt, left and right observations, and a takeaway. No grade is suggested.
COPY = {
    "zh-TW": {
        3: ("同一間餐廳，試著追蹤移動時近處的桌緣和椅背。",
            "小幅移動時，桌椅輪廓較穩定。", "移動幅度加大後，桌椅拉伸、碎裂。",
            "除了起點的畫面，也要考慮能往哪些方向移動多遠，畫面仍然穩定。"),
        4: ("沿著街道兩側看，屋頂下方還能辨認出哪些細節？",
            "屋頂下方糊成一片，牆面難以辨認。", "窗戶、磚牆和樹木輪廓仍可辨認。",
            "觀察表面與細節是否清楚完整。風格化的畫面也可以很清晰。"),
        6: ("先看窗外的街景細節，再看移動時窗框的邊緣。你注意到什麼？",
            "街景細節多，窗框旁卻出現白縫。", "遠景細節少，窗框邊緣較連續。",
            "不必選出整體贏家。請分開判斷移動穩定性與細節，三項分數不必相同。"),
    },
    "en": {
        3: ("Same restaurant. Follow the nearby table edges and chair backs as the camera moves.",
            "Edges stay steadier with small movements.", "Larger movements stretch and split edges.",
            "Consider how far and in which directions you can move while the view stays stable."),
        4: ("Look along both streets. What details can you make out below the rooftops?",
            "Wall details blur together below the roofs.", "Windows, brickwork and trees remain visible.",
            "Judge clarity and completeness. Stylized scenes can also have clear details."),
        6: ("Look outside first, then follow the window frames as the camera moves. What changes?",
            "More street detail, but gaps by the frame.", "Less distant detail, but steadier edges.",
            "No overall winner is needed. Judge stability and detail separately. Your ratings may differ."),
    },
}


class Example:
    def __init__(self, page, language, title, back, advance):
        self.zh = language == "zh-TW"
        self.clip = CLIPS[page]
        self.copy = COPY[language][page]
        self.advance = advance
        self.frames = None
        self.task = None
        self.revealed = False
        self.failed = False
        self.provider = ui.ByteImageProvider()
        prompt, *_ = self.copy
        with ui.VStack(spacing=0):
            ui.Spacer(height=14)
            with ui.HStack(height=28):
                self.step = self.label("", 28, 17, PARTICIPANT_ACCENT)
                self.label(f"E3DQA    /    {page + 1}   /   9", 28, 16, PARTICIPANT_ACCENT,
                           align=ui.Alignment.RIGHT_CENTER)
            self.label(title, 38, 26)
            self.label(prompt, 32, 18)
            with ui.HStack(height=26):
                for side in "AB":
                    self.label(side, 26, 17, PARTICIPANT_ACCENT, ui.Alignment.CENTER)
            with ui.HStack(height=312):
                ui.Spacer()
                ui.ImageWithProvider(self.provider, width=704, height=312)
                ui.Spacer()
            with ui.HStack(height=34):
                self.captions = [self.label("", 34, 17, TEXT_PRIMARY, ui.Alignment.CENTER) for _ in "AB"]
            self.note = self.label("", 32, 17, PARTICIPANT_ACCENT, ui.Alignment.CENTER)
            ui.Spacer()
            with ui.HStack(height=44, spacing=12):
                ui.Button(self.tr("返回", "Back"), width=128, clicked_fn=back)
                ui.Spacer()
                self.replay = ui.Button(self.tr("重新播放", "Replay"), width=160, clicked_fn=self.start)
                self.next = ui.Button("", width=214, style=primary_button_style(), clicked_fn=self.proceed)
            ui.Spacer(height=16)
        self.start()

    def tr(self, zh, en):
        return zh if self.zh else en

    @staticmethod
    def label(value, height, size, color=TEXT_PRIMARY, align=ui.Alignment.LEFT_CENTER):
        return ui.Label(value, height=height, alignment=align, style={"font_size": size, "color": color})

    def proceed(self):
        if self.task is not None or self.failed:
            return
        if self.revealed:
            self.advance()
        else:
            self.revealed = True
            self.start()

    def start(self):
        if self.task is not None:
            return
        self.failed = False
        self.next.enabled = self.replay.enabled = False
        self.step.text = (self.tr("02   差異說明", "02   Compare details") if self.revealed
                          else self.tr("01   自行觀察", "01   Observe first"))
        self.next.text = (self.tr("繼續", "Continue") if self.revealed
                          else self.tr("揭示差異", "Reveal differences"))
        self.replay.text = self.tr("重新播放", "Replay")
        self.note.text = self.tr("載入中…", "Loading…")
        self.task = asyncio.ensure_future(self.show())

    async def show(self):
        try:
            if self.frames is None:
                path = Path(os.environ.get("PILOT_EXAMPLE_DIR", MEDIA)) / (self.clip + ".mp4")
                self.frames = await asyncio.to_thread(decode, path, 704, 312, 144)
            if self.revealed:
                for caption, detail in zip(self.captions, self.copy[1:3]):
                    caption.text = detail
                self.note.text = self.copy[3]
            else:
                self.note.text = self.tr("先觀察，不需評分。", "Observe without scoring.")
            await play(self.provider, self.frames, 704, 312)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("Pilot example unavailable: %s", self.clip)
            self.failed = True
            self.note.text = self.tr("範例載入失敗，請重試或聯絡主持人。", "Example unavailable. Retry or ask for help.")
            self.replay.text = self.tr("重試", "Retry")
        finally:
            if self.task is asyncio.current_task():
                self.task = None
                self.next.enabled = not self.failed
                self.replay.enabled = True

    def close(self):
        if self.task is not None:
            self.task.cancel()
            self.task = None
        self.frames = None
