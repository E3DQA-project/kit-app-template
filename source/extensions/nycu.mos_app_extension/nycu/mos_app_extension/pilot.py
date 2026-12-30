"""Bilingual Pilot onboarding and practice, isolated from MOS scoring."""

import asyncio
import os
from pathlib import Path
import traceback
from uuid import uuid4

import omni.ui as ui
import omni.usd

from .ui_theme import (
    PARTICIPANT_ACCENT, TEXT_PRIMARY, modal_frame_style, modal_window_flags,
    primary_button_style, text_field_style,
)

# Each page pairs a heading with short lines that fit without CJK word breaking.
PAGES = {
    "zh-TW": (
        ("姓名登記", "請輸入姓名或可辨識的名稱。", "本次為流程演練，名稱只在本次操作中使用。"),
        ("歡迎參加演練", "在評估中，你會自行探索場景，也會觀看預錄影片。",
         "每種模式都會先練習，再依觀察到的畫面評分。", "沒有標準答案，請依自己的感受判斷。",
         "有疑問請隨時向主持人求助。若感到不適，請立即停止。", "教學後會進行逐題練習，本次不收集正式評分。"),
        ("E   探索範圍與移動回饋", "往不同方向移動時，畫面能在多大範圍內保持穩定？",
         "留意從哪裡開始出現破洞、拉伸、漂浮或突然跳動。",
         "只在移動或轉向時才出現的物件變形或突然消失，請評在 E。", "即使起點附近很穩定，也要考慮能穩定移動多遠。"),
        ("F   呈現品質", "表面和細節是否清楚、乾淨、完整，容易辨認？",
         "留意模糊、塗抹、雜點、重影或明顯的接縫。", "風格化的畫面也可以很清晰，不必像照片。"),
        ("C   場景內部一致性", "這些物件放在一起，是否符合這個場所的情境與用途？",
         "物件的形狀、比例、結構和擺放方式合理嗎？",
         "空間配置、材質、風格與光照是否相互協調？",
         "請依場景本身的設定判斷。奇幻世界也可以自洽。", "對照範例待補，本頁暫不展示影片。"),
        ("E × F   分開觀察不同面向",),
        ("理解檢查   /   何時選「無法判定」？",
         "影片若只看得出轉向，難以判斷移動範圍，E 可選「無法判定」。",
         "若稍微移動就能看到物件破裂，請依嚴重程度評 E。",
         "每個面向分開判斷。若只是漏看，可以重播。",
         "接著請看一段新影片，自己評完三項，再對照觀察重點。",
         "這次作答不會儲存，也沒有標準分數。"),
        ("練習已完成", "所有練習評分已儲存，不列入正式結果。", "如需繼續，請聯絡主持人。"),
    ),
    "en": (
        ("Your name", "Enter your name or a recognizable identifier.",
         "Your name is used only during this rehearsal."),
        ("Welcome to the rehearsal", "You will explore scenes and watch recorded videos.",
         "In each mode, you will practice before rating what you observe.",
         "There are no right answers. Use your own judgment.",
         "Ask the facilitator for help at any time. Stop if you feel unwell.",
         "Practice ratings are saved separately from formal results."),
        ("E   Explorability", "How far can you move in different directions with a stable view?",
         "Notice where holes, stretching, floating or sudden jumps begin.",
         "If objects warp or vanish only as you move or turn, rate that under E.",
         "Consider the usable range, even if the starting view is stable."),
        ("F   Fidelity", "Are surfaces and details clear, clean, complete and recognizable?",
         "Look for blur, smearing, noise, double images or visible seams.",
         "Stylized scenes can be clear without looking photographic."),
        ("C   Coherence", "Do the objects belong together given the setting and its purpose?",
         "Do their shapes, proportions, construction and placement make sense?",
         "Do the layout, materials, style and lighting work together?",
         "Judge the scene on its own terms. A fantasy world can be coherent.",
         "Comparison example pending. No video on this page."),
        ("E × F   Judging each aspect separately",),
        ("Knowledge check   /   When to choose Unable to judge",
         "If you only see a turn and cannot judge travel range, use Unable to judge for E.",
         "If objects break apart with a small move, rate the severity under E.",
         "Judge each aspect separately. Replay if you missed something.",
         "Watch a new clip and rate all three aspects before reviewing the cues.",
         "There are no target scores. Your answers here are not saved."),
        ("Practice complete", "All practice ratings were saved separately from formal results.",
         "Please contact the facilitator for the next step."),
    ),
}


class PilotWindow:
    def __init__(self):
        self.practice = None
        self.example = None
        self.check = None
        self.practice_task = None
        self.failed = False
        self.window = ui.Window("E3DQA Pilot", width=760, height=440,
                                flags=modal_window_flags(ui))
        self.window.frame.set_style(modal_frame_style())
        self.window.frame.set_build_fn(self._build)
        self._restart()

    def _restart(self):
        self.failed = False
        self.formal_manifest = os.environ.get("PILOT_FORMAL_ITEMS")
        self.formal_root = os.environ.get("PILOT_FORMAL_DIR")
        self.study = self.formal_manifest is not None or self.formal_root is not None
        self.formal_items = None
        self.resume_at = 1
        self.session_id = str(uuid4())
        self.language = None
        self.name = ui.SimpleStringModel("")
        self._subscription = self.name.subscribe_value_changed_fn(self._validate)
        self._show(0)

    def _close_example(self):
        if self.check is not None:
            self.check.close()
            self.check = None
        if self.example is not None:
            self.example.close()
            self.example = None

    def _show(self, page, *, show_example=False):
        self._close_example()
        self.window.frame.set_style(modal_frame_style())
        # E and F each have a reading step before their paired clips.
        self.showing_example = (show_example or page == 6) and not self.failed
        self.window.width, self.window.height = (880, 606) if self.showing_example else (760, 440)
        self.page = page
        self.next_button = None
        self.window.frame.rebuild()

    def _validate(self, model):
        if self.page == 1 and self.next_button is not None:
            self.next_button.enabled = bool(model.get_value_as_string().strip())

    def _choose(self, language):
        self.language = language
        self._show(1)

    def _advance(self):
        if self.page in (3, 4) and not self.showing_example:
            self._show(self.page, show_example=True)
            return
        if self.showing_example:
            if (self.example is None or self.example.task is not None
                    or not self.example.revealed or self.example.failed):
                return
        if self.page == 1:
            name = self.name.get_value_as_string().strip()
            if not name:
                return
            self.name.set_value(name)
        if self.page == 8 and self.study:
            if self.practice_task is None:
                self.failed = False
                self.next_button.enabled = False
                self.practice_task = asyncio.ensure_future(self._practice(formal=True))
            return
        if self.page == 7:
            if self.practice_task is not None:
                return
            if not self.failed and self.check is None:
                self.check = self._new_check()
                self.window.frame.set_style({"Frame": modal_frame_style()})
                self.next_button = None
                self.window.width, self.window.height = 888, 612
                self.window.frame.rebuild()
                return
            if self.check is not None and self.check.phase != "feedback":
                return
            if self.check is not None:
                self.check.close()
                self.check = None
            if self.failed:
                self.session_id = str(uuid4())
            self.failed = False
            if self.next_button is not None:
                self.next_button.enabled = False
            self.practice_task = asyncio.ensure_future(self._practice())
            return
        if 1 <= self.page < len(PAGES[self.language]):
            self._show(self.page + 1)

    def _new_check(self):
        from .pilot_check import KnowledgeCheck
        return KnowledgeCheck(self.language, self._back, self._advance)

    def _load_formal(self):
        from .pilot_practice import load_items
        if not self.formal_manifest or not self.formal_root or not Path(self.formal_root).is_absolute():
            raise ValueError("Set PILOT_FORMAL_ITEMS and an absolute PILOT_FORMAL_DIR")
        root = Path(self.formal_root)
        practice = Path(os.environ.get("PILOT_RATING_DIR", str(Path.home() / ".local/share/e3dqa/pilot-practice")))
        if root.resolve() == practice.resolve():
            raise ValueError("Practice and study output must be separate")
        items = load_items(self.formal_manifest)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        return items

    async def _practice(self, formal=False):
        try:
            from .pilot_practice import Practice, load_items

            if formal:
                if self.formal_items is None:
                    self.formal_items = await asyncio.to_thread(self._load_formal)
                self.practice = Practice(self.language, self.formal_items, self.session_id,
                                         formal_root=self.formal_root, start_at=self.resume_at,
                                         participant_code=self.name.get_value_as_string().strip())
            else:
                items = await asyncio.to_thread(load_items)
                self.practice = Practice(self.language, items, self.session_id)
            self.window.visible = False
            await self.practice.run()
        except asyncio.CancelledError:
            raise
        except Exception:
            self.failed = True
            if formal and self.practice is not None:
                self.resume_at = max(1, self.practice.n)
            traceback.print_exc()
        finally:
            if self.practice is not None:
                try:
                    await omni.usd.get_context().new_stage_async()
                finally:
                    self.practice.destroy()
                    self.practice = None
            self.practice_task = None
        if self.window is not None:
            self.window.visible = True
            self.window.focus()
            self._show((8 if self.failed else 9) if formal else (7 if self.failed else 8))

    def _build(self):
        self.window.position_x = max(0, (ui.Workspace.get_main_window_width() - self.window.width) / 2)
        self.window.position_y = max(0, (ui.Workspace.get_main_window_height() - self.window.height) / 2)
        if self.check is not None:
            with ui.HStack():
                ui.Spacer(width=28)
                self.check.build()
                ui.Spacer(width=28)
            return
        if self.showing_example:
            from .pilot_examples import Example
            self._close_example()
            with ui.HStack():
                ui.Spacer(width=28)
                self.example = Example(self.page, self.language, PAGES[self.language][self.page - 1][0],
                                       self._back, self._advance)
                self.next_button = self.example.next
                ui.Spacer(width=28)
            return
        with ui.HStack():
            ui.Spacer(width=32)
            with ui.VStack(spacing=12):
                ui.Spacer(height=16)
                header = {"color": PARTICIPANT_ACCENT, "font_size": 17}
                with ui.HStack(height=24):
                    ui.Label("E3DQA    /    PILOT", style=header)
                    progress = ("E3DQA" if self.study and self.page >= 8 else f"{self.page + 1}   /   9")
                    ui.Label(progress, alignment=ui.Alignment.RIGHT_CENTER, style=header)
                if self.page == 0:
                    self._languages()
                else:
                    self._content()
                ui.Spacer(height=16)
            ui.Spacer(width=32)

    def _languages(self):
        ui.Spacer()
        for title in ("請選擇偏好的語言", "Please select your preferred language"):
            ui.Label(title, height=40, style={"font_size": 26, "color": TEXT_PRIMARY})
        ui.Spacer()
        with ui.HStack(height=54, spacing=16):
            for code, label in (("zh-TW", "繁體中文"), ("en", "English")):
                ui.Button(label, clicked_fn=lambda lang=code: self._choose(lang),
                          style={**primary_button_style(), "font_size": 20})

    def _content(self):
        zh = self.language == "zh-TW"
        pages = PAGES[self.language]
        title, *lines = pages[min(self.page, len(pages)) - 1]
        if self.study and self.page == 1:
            title = "受試者代碼" if zh else "Participant code"
            lines = (["請輸入主持人提供的代碼，請勿輸入姓名。", "正式評分和互動相機軌跡會以此代碼儲存。"] if zh else
                     ["Enter the code provided by the facilitator. Do not enter your name.",
                      "Study ratings and interactive camera paths will be saved with this code."])
        elif self.study and self.page == 2:
            title = "歡迎參加評估" if zh else "Welcome to the study"
            lines[-1] = ("練習結束後才進入正式評分。正式互動題會記錄相機位置與朝向。" if zh else
                         "Practice comes first. Study exploration records camera position and orientation.")
        elif self.study and self.page == 8:
            title = "練習完成，準備正式評分" if zh else "Practice complete. Ready for the study?"
            lines = (["練習分數不列入正式結果。正式評分提交後無法修改。",
                      "互動題從開始到結束探索，會記錄相機位置、朝向與時間。",
                      "影片題不記錄相機軌跡。請準備好再開始。"] if zh else
                     ["Practice is excluded. Submitted study ratings cannot be changed.",
                      "During exploration we record camera position, orientation and time.",
                      "Video items do not record a camera path. Start when ready."])
            if self.failed:
                title = "正式評分暫停" if zh else "Study paused"
                lines = (["請聯絡主持人檢查題單與儲存位置，再重試本題。"] if zh else
                         ["Ask the facilitator to check the item list and storage, then retry."])
        elif self.study and self.page == 9:
            title = "正式評分已完成" if zh else "Study complete"
            lines = ["所有正式評分已儲存，謝謝你的參與。"] if zh else ["All study ratings saved. Thank you."]
        if self.failed and self.page == 7:
            title = "練習載入失敗" if zh else "Practice could not start"
            lines = (["請通知主持人檢查練習素材與顯示設定。", "重試會從第一題重新開始。"] if zh else
                     ["Ask the facilitator to check the practice assets and display.",
                      "Retry starts practice from the first item."])
        ui.Label(title, height=52, style={"font_size": 26, "color": TEXT_PRIMARY})
        for line in lines:
            ui.Label(line, height=30, style={"font_size": 18, "color": TEXT_PRIMARY})
        if self.page == 1:
            ui.StringField(model=self.name, height=46, style={**text_field_style(), "font_size": 20})
        ui.Spacer()
        with ui.HStack(height=46):
            if self.page < len(pages):
                ui.Button("返回" if zh else "Back", width=144, clicked_fn=self._back)
            ui.Spacer()
            done = self.page == (9 if self.study else len(pages))
            label = ("重新開始" if zh else "Start over") if done else ("繼續" if zh else "Continue")
            if self.page in (3, 4):
                label = "觀看範例" if zh else "View example"
            elif self.page == 7:
                label = ("重試" if zh else "Retry") if self.failed else ("觀看新影片" if zh else "Watch new clip")
            elif self.study and self.page == 8:
                label = ("重試" if zh else "Retry") if self.failed else ("開始正式評分" if zh else "Start study")
            self.next_button = ui.Button(label, width=200, style=primary_button_style(),
                                         clicked_fn=self._restart if done else self._advance)
            self._validate(self.name)

    def _back(self):
        if self.practice_task is None:
            self.failed = False
            if self.check is not None:
                self._show(7)
            elif self.page in (3, 4) and self.showing_example:
                self._show(self.page)
            else:
                self._show(self.page - 1)

    def destroy(self):
        self._close_example()
        if self.practice_task is not None:
            self.practice_task.cancel()
            if self.practice is not None:
                self.practice.destroy()
                self.practice = None
        self._subscription = None
        self.window.destroy()
        self.window = None
