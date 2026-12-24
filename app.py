"""Voice Hub: a small window plus a tray icon for dictation on Mouse 5.

Click Mouse 5 to start recording, speak, click Mouse 5 again to stop.
The text is typed at the text cursor. Closing the window hides it in the system
tray; the app keeps running. The look follows `design/design-spec.md`.
"""
from __future__ import annotations

import ctypes
import faulthandler
import html
import logging
import os
import secrets
import sys
import threading
import time
import winsound
from datetime import datetime
from pathlib import Path

from pynput import keyboard, mouse
from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QImage, QLinearGradient, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QSystemTrayIcon,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import audio_thread
import mic_bridge
import sounddevice as sd
import mic_volume
import speak_server
from clipboard import copy_text
from dictation import Dictation
from events import EventHub, post
from icons import ICON_PATH, draw_icon
from duck import Duck
from mic_bridge import MicMemory, reload_devices
import characters
from assistant_board import AssistantStore, expected
from assistant_window import DROPPED as VIEW_DROPPED, PLACES as VIEW_PLACES, Assistant
from overlay import DROPPED, PLACES, Overlay
from quiet import Quiet
from settings import Settings
from speaker import DEFAULT_VOICE, LINGER_SECONDS, SOURCE_NOTES, Speaker, join_voice, source_cost, split_voice, voice_names, voice_sources, voices_of
import groq
import service_status
import shortcuts
from transcriber import OLD_NAMES as OLD_SPEECH_NAMES, SAMPLE_RATE, Transcriber, speech_models
from chain_editor import ChainEditor
from words_page import WordsList
from model_settings import ModelList, ModelSettings
from service_status import IN_USE, NAMES as SERVICE_NAMES, SPEECH as GROQ_SPEECH, VOICE as GROQ_VOICE, ServiceStatus
from speaker import GROQ_LIMIT_HOLD_SECONDS, chain_voices, reads_arabic
from speech_options import MOST_LETTERS, MOST_PIECES
from transcriber import SPEECH_MODELS, chain_speech_models, default_speech_chain
from ui_widgets import (
    TONES,
    WheelGuard,
    HERO,
    Badge,
    Banner,
    Card,
    ChoiceRow,
    Folded,
    HeroCard,
    Segments,
    SliderRow,
    StatusDot,
    Sweep,
    SwitchRow,
    Waveform,
    app_tile,
    button,
    divider,
    glyph,
    label,
    style_sheet,
    ui_font,
    write_chevron,
)

APP_NAME = "Voice Hub"
LOG_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "voice-hub"

WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
VK_ESCAPE = 0x1B
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
LLKHF_INJECTED = 0x10  # a key sent by a program (such as our own Ctrl+V), not pressed by a person
SHORTCUT_ROWS = (("dictate_button", "Dictation", "What you say is typed at the cursor"),
                 ("request_button", "Request", "What you say is sent to programs that listen, not typed"))
SHORTCUT_HELP = "A talk button can be any mouse button but left and right, any key, or a key with Ctrl, Alt, Shift or Win."
MOUSE_5 = 2  # XBUTTON2, the "Forward" side button
MOUSE_4 = 1  # XBUTTON1, the "Back" side button
ERROR_ALREADY_EXISTS = 183

SIGN_NOT_MOVED = -100000  # the saved place of the sign when it was never dragged
NO_MICROPHONE = "No microphone is connected."
OUTPUTS = {"Speak out loud": "speak", "Show on screen, no sound": "show", "Speak and show": "both"}
SILENT = "Show on screen, no sound"
NO_CHARACTER = "No character"
FOLLOW_WINDOWS = "Follow Windows (the default microphone)"
CAPTION_TIMES = {"Long enough to read it": -1, "10 seconds": 10, "30 seconds": 30}
# The menu on the left. A page with several topics has tabs on top; see `_page_...` for what each holds.
TABS = ("Home", "Dictation", "Voice", "Models", "Sound and mic", "Connections")
TAB_ICONS = ("home", "mic", "voice", "sliders", "speaker", "plug")
VIEWS = {
    "Dictation": ("Talking", "Words", "Sign on screen"),
    "Voice": ("Voice", "Replies"),
    "Models": ("Speech to text", "Fallback order", "Groq"),
    "Sound and mic": ("Other sound", "Microphone"),
}
# Names `--tab=` also takes: every tab on top of a page, and the pages from before they were grouped.
PLACES_IN_WINDOW = {
    **{view: (page, index) for page, views in VIEWS.items() for index, view in enumerate(views)},
    **{page: (page, 0) for page in TABS},
    "Shortcuts": ("Dictation", 0), "While dictating": ("Dictation", 0), "Sign": ("Dictation", 2),
    "Speaking": ("Voice", 0), "Model settings": ("Models", 0), "Sound": ("Sound and mic", 0),
}

log = logging.getLogger("app")


class _Courier(QObject):
    """Carries work from background threads to the window's thread."""

    deliver = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.deliver.connect(self._run, Qt.QueuedConnection)

    def _run(self, work) -> None:
        try:
            work()
        except Exception:
            log.exception("window update failed")


class Window(QWidget):
    """The frameless, rounded main window. Closing it only hides it."""

    def __init__(self) -> None:
        super().__init__(None, Qt.FramelessWindowHint | Qt.Window)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setWindowTitle(APP_NAME)
        self.setFixedSize(820, 700)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, QColor("#13161E"))
        gradient.setColorAt(1, QColor("#0E1016"))
        p.setPen(QPen(QColor("#262C3A"), 1))
        p.setBrush(gradient)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        p.setPen(QPen(QColor("#1E2330"), 1))
        p.drawLine(QPointF(1, 40.5), QPointF(self.width() - 1, 40.5))  # under the title bar

    def closeEvent(self, event) -> None:
        event.ignore()
        self.hide()

    def mousePressEvent(self, event) -> None:
        # Dragging the title bar moves the window.
        if event.button() == Qt.LeftButton and event.position().y() <= 40:
            self.windowHandle().startSystemMove()


class App:
    def __init__(self, qt: QApplication, start_hidden: bool = False, open_tab: str = "") -> None:
        self._qt = qt
        self._courier = _Courier()
        self._dictation: Dictation | None = None
        self._processing = False
        self._problem = ""  # an error message shown on the home page until the next recording
        self._no_microphone = False
        self._escape_held = False  # an Escape that stopped the voice is still down
        self._capture: str | None = None  # the shortcut being recorded now: "dictate_button" or "request_button"
        self._swallow_keys: set[int] = set()  # keys taken by a shortcut; their repeats and key-up are hidden too
        self._swallow_mouse: set[int] = set()  # the same for mouse buttons
        self._settings = Settings(LOG_DIR / "settings.json")
        self._quiet = Quiet(LOG_DIR / "sound-state.json")
        self._quiet.recover()  # brings sound back if an earlier run was killed while muted
        self._mic_seen: int | None = None  # the microphone volume at the last check
        self._mic_before: int | None = None  # the volume before dictation raised it
        self._mic_changes: list[str] = []
        mic_bridge.preferred = self._settings.get("microphone") or ""  # before anything opens a microphone
        self._bridge = MicMemory()  # the last moments of the microphone, for the sound before a recording
        self._bridge.start()
        self._hub = EventHub()
        self._speaker = Speaker(self._hub)
        self._duck = Duck(LOG_DIR / "volume-state.json")
        self._duck.recover()  # puts volumes back if an earlier run was killed while they were down
        self._duck_timer = QTimer()
        self._duck_timer.setSingleShot(True)
        self._duck_timer.timeout.connect(self._raise_others)
        self._speaker.on_talking = lambda talking: self._post(
            lambda about=dict(self._speaker.about): self._on_talking(talking, about))
        saved_voice = self._settings.get("voice")
        if saved_voice.startswith("Groq: "):  # the name before there were two Groq voice models
            saved_voice = "Groq (English): " + saved_voice[len("Groq: "):]
            self._settings.set("voice", saved_voice)
        if self._settings.get("speech_model") in OLD_SPEECH_NAMES:
            self._settings.set("speech_model", OLD_SPEECH_NAMES[self._settings.get("speech_model")])
        self._speaker.voice = saved_voice if saved_voice in voice_names() else DEFAULT_VOICE
        self._speaker.speed = self._settings.get("voice_speed") / 100
        self._speaker.loudness = self._settings.get("voice_loudness") / 100
        self._speaker.fallback = bool(self._settings.get("groq_fallback"))
        self._apply_arabic()
        for key, default in (("dictate_button", shortcuts.DEFAULT_DICTATE), ("request_button", shortcuts.DEFAULT_REQUEST)):
            if not shortcuts.valid(self._settings.get(key)):
                self._settings.set(key, default)
        self._speaker.output = OUTPUTS.get(self._settings.get("voice_output"), "speak")
        self._speaker.muted = bool(self._settings.get("voice_muted"))
        # The assistant window: what the voice manager says and asks, its tasks, and all messages.
        self._reply_open = False  # read by the keyboard hook, so Escape can close a reply on screen
        self._store = AssistantStore(LOG_DIR / "assistant.json", self._hub.publish)
        self._assistant = Assistant(self._store, lambda: self._speaker.level, self._level)
        self._store.on_change = lambda what: self._post(lambda: self._on_store(what))
        self._hub.on_listeners = lambda count: self._post(lambda: self._assistant.set_program(count > 0))
        self._speaker.on_text = lambda text, about: self._post(lambda: self._assistant.show_reply(text, about, self._speaker.output == "show"))
        self._connect_assistant()
        self._sync_voice()
        self._speak_error = ""
        if not self._settings.get("speak_key"):
            self._settings.set("speak_key", secrets.token_urlsafe(24))
        if self._speaker.available:
            self._speaker.warm_up()
            try:
                speak_server.start(self._speaker, self._settings.get("speak_port"), self._settings.get("speak_key"), self._hub,
                                   self._shortcuts_in_words,
                                   on_spoken=self._on_spoken, assistant=self._store)
            except OSError as error:
                log.exception("could not open the speak address")
                self._speak_error = str(error)

        chevron = LOG_DIR / "ui-cache" / "chevron.png"
        write_chevron(chevron)
        qt.setStyleSheet(style_sheet(chevron))
        qt.setFont(ui_font())
        if ICON_PATH.is_file():
            qt.setWindowIcon(QIcon(str(ICON_PATH)))

        # Whether Groq works, from every real request and from the owner's checks; shown on the Home page.
        self._services = ServiceStatus()
        groq.report = self._services.report
        self._services.subscribe(lambda key: self._post(lambda key=key: self._on_service(key)))
        self._speaker.chain = list(self._settings.get("voice_chain"))
        self._speaker.on_voice = lambda voice: self._services.set_in_use("voice", voice)

        self._window = Window()
        self._wheel_guard = WheelGuard(self._window)
        self._loading_model = ""  # the speech model being loaded now
        # A setting that needs the model loaded again waits a moment for the next change, and for a recording to end.
        self._reload_timer = QTimer()
        self._reload_timer.setSingleShot(True)
        self._reload_timer.timeout.connect(self._reload_speech_model)
        self._build_window()
        if open_tab:
            if open_tab in PLACES_IN_WINDOW:
                self._open_place(*PLACES_IN_WINDOW[open_tab])
            else:
                log.warning("there is no tab called %s", open_tab)
        self._overlay = Overlay(self._level)
        if self._settings.get("sign_x") != SIGN_NOT_MOVED:
            self._overlay.place = (self._settings.get("sign_x"), self._settings.get("sign_y"))
        place = self._settings.get("sign_place")
        self._overlay.corner = place if place in PLACES and (place != DROPPED or self._overlay.place) else PLACES[0]
        self._overlay.on_moved = self._on_sign_dropped

        self._tray = QSystemTrayIcon(self._tray_icon(False), qt)
        self._tray.setToolTip(APP_NAME)
        menu = QMenu()
        menu.addAction("Open", self._show)
        self._tray_toggle = QAction("Start dictation", menu)
        self._tray_toggle.triggered.connect(lambda: self._toggle())
        menu.addAction(self._tray_toggle)
        menu.addAction("Stop the voice", self._stop_voice)
        menu.addAction("Open the assistant", self._assistant.open_full)
        self._tray_silent = QAction("Silent: show replies as text", menu)
        self._tray_silent.setCheckable(True)
        self._tray_silent.setChecked(self._settings.get("voice_output") == SILENT)
        self._tray_silent.toggled.connect(lambda on: self._set_output(SILENT if on else "Speak out loud"))
        menu.addAction(self._tray_silent)
        menu.addSeparator()
        menu.addAction("Quit", self._quit)
        self._tray_menu = menu  # the tray does not keep it alive by itself
        self._tray.setContextMenu(menu)
        self._tray.activated.connect(lambda reason: self._show() if reason != QSystemTrayIcon.Context else None)
        self._tray.show()

        if not start_hidden:  # started with Windows: stay in the tray until the user opens the window
            self._show()

        self._mouse = mouse.Listener(win32_event_filter=self._on_mouse_message)
        self._mouse.start()
        self._keys = keyboard.Listener(win32_event_filter=self._on_key_message)
        self._keys.start()

        threading.Thread(target=self._load_model, daemon=True).start()
        QTimer.singleShot(500, self._start_mic_watch)
        self._devices_mark = ""
        # Windows tells us when a device comes or goes. One plug gives several messages in a row,
        # so wait for them to settle. The same timer tries again when a change had to wait.
        self._devices_timer = QTimer()
        self._devices_timer.setSingleShot(True)
        self._devices_timer.timeout.connect(self._on_devices_settled)
        try:
            audio_thread.call(lambda: mic_volume.listen_devices(lambda: self._post(lambda: self._devices_timer.start(400))))
        except Exception:
            log.exception("could not watch for sound devices being plugged in or pulled out")
        self._devices_timer.start(400)  # the first look
        # A microphone chosen during a recording is switched to when the recording is over.
        self._mic_retry = QTimer()
        self._mic_retry.setSingleShot(True)
        self._mic_retry.timeout.connect(self._apply_microphone)
        # "Back in 12 min" counts down, and a hold that ran out says so.
        self._services_timer = QTimer()
        self._services_timer.timeout.connect(lambda: [self._paint_service(key) for key in SERVICE_NAMES])
        self._services_timer.start(30_000)
        QTimer.singleShot(3000, lambda: self._check_services(list(SERVICE_NAMES)))  # one tiny request each

    # ---- online services ----

    SERVICE_TONES = {"up": "ok", "limited": "warning", "down": "problem", "checking": "checking"}
    SERVICE_WORDS = {"up": "up", "limited": "on hold", "down": "down", "checking": "checking", "unknown": "not checked"}

    @staticmethod
    def _paint_pill(pill: QPushButton, tone: str | None) -> None:
        fill, border, dot, color = TONES[tone] if tone else ("#202634", "#2E3648", "#6F7B91", "#9CA7BC")
        pill.setStyleSheet(
            f"QPushButton {{ background: {fill}; border: 1px solid {border}; border-radius: 9px; color: {color}; min-height: 20px;"
            " font-size: 11.5px; font-weight: 500; padding: 3px 10px; }"
            f" QPushButton:hover {{ border-color: {dot}; }}"
        )
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(dot))
        painter.drawEllipse(2, 2, 12, 12)
        painter.end()
        pill.setIcon(QIcon(pixmap))

    def _paint_service(self, key: str) -> None:
        found = self._services.get(key)
        pill = self._service_pills[key]
        pill.setText(f"{SERVICE_NAMES[key]}: {self.SERVICE_WORDS[found.state]}")
        pill.setToolTip(self._services.tooltip(key))
        pill.setAccessibleName(pill.text())
        self._paint_pill(pill, self.SERVICE_TONES.get(found.state))

    def _paint_in_use(self) -> None:
        voice = self._services.in_use("voice") or "none yet"
        speech = self._services.in_use("speech") or (self._dictation.model if self._dictation is not None else "loading")
        self._in_use.setText(f"In use now: voice {voice}  ·  speech to text {speech}")

    def _on_service(self, key: str) -> None:
        """A service's status changed. The voice and dictation follow it: Groq on hold while its limit is used up."""
        if key == IN_USE:
            self._paint_in_use()
            return
        self._paint_service(key)
        found = self._services.get(key)
        hold, works = ((self._speaker.hold_groq, self._speaker.groq_works) if key == GROQ_VOICE
                       else (self._dictation.hold_groq, self._dictation.groq_works) if self._dictation is not None
                       else (None, None))
        if hold is not None and found.state == "limited":
            left = (found.until - time.time()) if found.until else 0
            hold(max(GROQ_LIMIT_HOLD_SECONDS, left))
        elif works is not None and found.state == "up":
            works()

    def _check_services(self, keys: list[str]) -> None:
        """Ask each service once, off the window's thread. The answers come back through `report`."""
        for key in keys:
            if self._services.get(key).state != "checking":
                threading.Thread(target=service_status.check, args=(self._services, key), daemon=True).start()

    def _post(self, work) -> None:
        """Run `work` on the window's thread. Safe to call from any thread."""
        self._courier.deliver.emit(work)

    def _level(self) -> float:
        """Loudness of the microphone for the meters, 0 to 1."""
        if self._dictation is None or not self._dictation.recording:
            return 0.0
        return min(1.0, (self._dictation.level * 7) ** 0.7)

    # ---- window ----

    def _build_window(self) -> None:
        root = QVBoxLayout(self._window)
        root.setContentsMargins(1, 1, 1, 1)
        root.setSpacing(0)

        bar = QHBoxLayout()
        bar.setContentsMargins(15, 0, 6, 0)
        bar.setSpacing(8)
        tile = QLabel()
        tile.setPixmap(app_tile())
        tile.setAttribute(Qt.WA_TransparentForMouseEvents)
        name = label(APP_NAME, "title")
        name.setAttribute(Qt.WA_TransparentForMouseEvents)
        bar.addWidget(tile)
        bar.addWidget(name)
        bar.addStretch(1)
        for text, kind, tip in (("–", "chrome", "Hide in the tray"), ("✕", "chromeClose", "Hide in the tray")):
            control = button(text, kind)
            control.setToolTip(tip)
            control.setCursor(Qt.ArrowCursor)
            control.clicked.connect(self._window.hide)
            bar.addWidget(control)
        holder = QWidget()
        holder.setFixedHeight(40)
        holder.setLayout(bar)
        holder.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        root.addWidget(holder)

        nav = QFrame()
        nav.setStyleSheet("QFrame#navTrack { background: #161A23; border: 1px solid #252B38; border-radius: 12px; }")
        nav.setObjectName("navTrack")
        nav.setFixedWidth(168)
        column = QVBoxLayout(nav)
        column.setContentsMargins(6, 6, 6, 6)
        column.setSpacing(2)
        self._nav = QButtonGroup(nav)
        self._pages = QStackedWidget()
        for index, (name_, icon) in enumerate(zip(TABS, TAB_ICONS)):
            tab = button("  " + name_, "nav")
            tab.setCheckable(True)
            both = QIcon()
            both.addPixmap(glyph(icon, "#8F9BB0", 14).pixmap(QSize(14, 14)), QIcon.Normal, QIcon.Off)
            both.addPixmap(glyph(icon, "#60A5FA", 14).pixmap(QSize(14, 14)), QIcon.Normal, QIcon.On)
            tab.setIcon(both)
            tab.setIconSize(QSize(14, 14))
            self._nav.addButton(tab, index)
            column.addWidget(tab)
            if index in (0, 3):  # Home is the daily page; then what you hear and say; then the surroundings
                column.addSpacing(6)
                column.addWidget(divider())
                column.addSpacing(6)
        column.addStretch(1)
        self._nav.idClicked.connect(self._on_nav)

        self._views: dict[str, tuple[Segments, QStackedWidget]] = {}
        for page, builds in zip(TABS, ((self._page_home,), (self._page_talking, self._page_words, self._page_sign), (self._page_voice, self._page_replies),
                                       (self._page_models, self._page_fallback, self._page_groq),
                                       (self._page_sound, self._page_microphone), (self._page_connections,))):
            built = [build() for build in builds]
            self._pages.addWidget(self._with_tabs(page, built) if len(built) > 1 else built[0])
        self._views["Models"][0].chosen.connect(lambda _index: self._show_model_list())
        middle = QHBoxLayout()
        middle.setContentsMargins(15, 12, 0, 0)
        middle.setSpacing(0)
        middle.addWidget(nav)
        middle.addWidget(self._pages, 1)
        root.addLayout(middle, 1)
        self._nav.button(0).setChecked(True)

        for kind in (QSlider, QComboBox):
            for control in self._window.findChildren(kind):
                self._guard_wheel(control)

        footer = label("Closing this window keeps the app running in the tray.", "footer")
        footer.setAlignment(Qt.AlignCenter)
        footer.setContentsMargins(16, 8, 16, 10)
        root.addWidget(footer)

    def _guard_wheel(self, control: QWidget) -> None:
        """The wheel changes a slider or a list only after a click on it (see WheelGuard)."""
        control.setFocusPolicy(Qt.StrongFocus)
        control.installEventFilter(self._wheel_guard)

    def _open_tab(self, index: int) -> None:
        self._nav.button(index).setChecked(True)
        self._pages.setCurrentIndex(index)

    def _on_nav(self, index: int) -> None:
        self._pages.setCurrentIndex(index)
        if TABS[index] == "Models":
            self._show_model_list()  # the page starts at the list, not at the model opened last

    def _open_place(self, page: str, view: int = 0) -> None:
        """Opens a page of the window, and one of the tabs on top of it."""
        self._open_tab(TABS.index(page))
        if page in self._views:
            segments, stack = self._views[page]
            segments.choose(view)
            stack.setCurrentIndex(view)

    def _with_tabs(self, page: str, built: list[QWidget]) -> QWidget:
        """One page with several topics: a row of tabs on top, one topic below it at a time."""
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        segments = Segments(list(VIEWS[page]))
        line = QHBoxLayout()
        line.setContentsMargins(15, 0, 15, 0)
        line.addWidget(segments)
        column.addLayout(line)
        stack = QStackedWidget()
        for view in built:
            stack.addWidget(view)
        segments.chosen.connect(stack.setCurrentIndex)
        column.addWidget(stack, 1)
        self._views[page] = (segments, stack)
        return holder

    @staticmethod
    def _page(intro: str = "", scroll: bool = False) -> tuple[QWidget, QVBoxLayout]:
        """An empty page with the standard margins. Returns the page and the layout to fill."""
        inner = QWidget()
        column = QVBoxLayout(inner)
        column.setContentsMargins(15, 0, 15, 0)
        column.setSpacing(12)
        if intro:
            column.addWidget(label(intro, "intro", wrap=True))
        if not scroll:
            return inner, column
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Named, so the rule does not also wipe the fill of the buttons inside.
        area.viewport().setObjectName("pageView")
        area.viewport().setStyleSheet("QWidget#pageView { background: transparent; }")
        inner.setStyleSheet("QWidget#pageInner { background: transparent; }")
        inner.setObjectName("pageInner")
        area.setWidget(inner)
        # The scroll bar takes 6 px. They come off the empty edge, so cards are equally wide on every page.
        area.verticalScrollBar().rangeChanged.connect(lambda _low, high: column.setContentsMargins(15, 0, 9 if high else 15, 0))
        return area, column

    def _page_home(self) -> QWidget:
        page, column = self._page()

        self._hero = HeroCard()
        hero = QVBoxLayout(self._hero)
        hero.setContentsMargins(20, 20, 20, 20)
        hero.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(8)
        self._dot = StatusDot()
        self._status = QLabel("Loading model...")
        self._status_badge = Badge("Mouse 5")
        top.addWidget(self._dot)
        top.addWidget(self._status)
        top.addStretch(1)
        top.addWidget(self._status_badge)
        hero.addLayout(top)
        hero.addSpacing(6)
        self._hint = QLabel("Please wait a moment.")
        self._hint.setWordWrap(True)
        hero.addWidget(self._hint)
        hero.addSpacing(10)
        services = QHBoxLayout()
        services.setSpacing(6)
        services.addWidget(label("ONLINE", "group"))
        self._service_pills: dict[str, QPushButton] = {}
        for key, name in SERVICE_NAMES.items():
            pill = QPushButton(name)
            pill.setObjectName("servicePill")
            pill.setCursor(Qt.PointingHandCursor)
            pill.setIconSize(QSize(8, 8))
            pill.clicked.connect(lambda _checked=False, key=key: self._check_services([key]))
            self._service_pills[key] = pill
            services.addWidget(pill)
        services.addStretch(1)
        again = QPushButton("Check now")
        again.setObjectName("servicePill")
        again.setCursor(Qt.PointingHandCursor)
        again.setToolTip("Ask each online service once more whether it works.")
        again.clicked.connect(lambda: self._check_services(list(SERVICE_NAMES)))
        services.addWidget(again)
        self._paint_pill(again, None)
        hero.addLayout(services)
        hero.addSpacing(4)
        self._in_use = label("", "quiet")
        self._in_use.setToolTip("What did the last piece of work. When one cannot be used, the next in the "
                                "fallback order on the Models page takes over.")
        hero.addWidget(self._in_use)
        self._paint_in_use()
        self._wave = Waveform(self._level)
        self._wave_gap = QWidget()
        self._wave_gap.setFixedHeight(12)
        self._sweep = Sweep()
        hero.addWidget(self._wave_gap)
        hero.addWidget(self._wave)
        hero.addWidget(self._sweep)
        hero.addSpacing(16)
        self._button = button("Start dictation", "primary", "mic")
        self._button.setProperty("cta", True)
        self._button.setMinimumHeight(44)
        self._button.setEnabled(False)
        self._button.clicked.connect(lambda: self._open_sound_settings() if self._no_microphone else self._toggle())
        hero.addWidget(self._button)
        column.addWidget(self._hero)

        history = Card()
        history.body.addWidget(label("What you said", "strong"))
        history.body.addSpacing(10)
        self._history = QTextEdit()
        self._history.setReadOnly(True)
        self._history.setPlaceholderText("Your dictated sentences will appear here.")
        history.body.addWidget(self._history, 1)
        column.addWidget(history, 1)

        self._paint_home("loading")
        return page

    def _cards(self, column: QVBoxLayout):
        """Two helpers for a settings page: `card(title)` adds a card, `switch(...)` adds an on/off row to it.

        `into` is a card, or the inside of a `Folded` card.
        """
        column.setSpacing(8)

        def card(title: str) -> Card:
            made = Card(title, radius=12, margins=(16, 12, 16, 8))
            column.addWidget(made)
            return made

        def switch(into, key: str, title: str, note: str = "", enabled: bool = True, first: bool = False) -> SwitchRow:
            body = into.inside if isinstance(into, Folded) else into.body
            if not first:
                body.addWidget(divider())
            row = SwitchRow(title, note, bool(self._settings.get(key)), enabled, below=True)
            row.toggled.connect(lambda on: self._settings.set(key, on))
            body.addWidget(row)
            return row

        return card, switch

    def _page_talking(self) -> QWidget:
        page, column = self._page("Press a talk button, speak, and press it again.", scroll=True)
        card, switch = self._cards(column)
        talk = card("Talk buttons")
        self._shortcut_values: dict[str, QLabel] = {}
        self._shortcut_buttons: dict[str, QPushButton] = {}
        for key, title, note in SHORTCUT_ROWS:
            row = QHBoxLayout()
            row.setContentsMargins(0, 7, 0, 7)
            row.setSpacing(12)
            texts = QVBoxLayout()
            texts.setSpacing(2)
            texts.addWidget(label(title, "strong"))
            texts.addWidget(label(note, "quiet", wrap=True))
            row.addLayout(texts, 1)
            value = label(self._shortcut_name(key), "value")
            row.addWidget(value)
            record = button("Change", "secondary")
            record.setFixedWidth(130)
            record.setAccessibleName(f"Change the button for: {title}")
            record.setFocusPolicy(Qt.NoFocus)  # Space or Enter must reach the recording, not press the button again
            record.clicked.connect(lambda _=False, key=key: self._record_shortcut(key))
            row.addWidget(record)
            talk.body.addLayout(row)
            talk.body.addWidget(divider())
            self._shortcut_values[key] = value
            self._shortcut_buttons[key] = record
        switch(talk, "assistant_shortcut", "Use the request button",
               "Off: that button or key works as usual in other programs", first=True)
        self._shortcut_note = label(SHORTCUT_HELP, "quiet", wrap=True)
        talk.body.addWidget(self._shortcut_note)
        talk.body.addSpacing(6)

        daily = card("While you talk")
        switch(daily, "type_live", "Type while I speak", "Off: everything is typed once, when you stop", first=True)
        switch(daily, "start_sound", "Beep when recording starts", "A short high tone once the microphone is open")
        switch(daily, "escape_cancels", "Escape cancels the recording", "Nothing is typed, copied, or sent")

        rare = Folded("Catching the first and last words, accidental clicks, keeping the sound.")
        self._talking_advanced = rare
        column.addWidget(rare)
        before = SliderRow("Keep what I said just before", "Starting to talk a moment before the microphone opens no longer cuts "
                           "the first word. The sound stays in memory only.",
                           0, 8, round(self._settings.get("catch_before_ms") / 250), lambda step: f"{step * 250} ms" if step else "Off")
        before.moved.connect(lambda step: self._settings.set("catch_before_ms", step * 250))
        rare.inside.addWidget(before)
        rare.inside.addWidget(divider())
        delay = SliderRow("Keep recording after I click Stop", "So the last word is not cut.",
                          0, 20, round(self._settings.get("stop_delay_ms") / 100), lambda step: f"{step * 100} ms" if step else "Off")
        delay.moved.connect(lambda step: self._settings.set("stop_delay_ms", step * 100))
        rare.inside.addWidget(delay)
        ignore = switch(rare, "ignore_short", "Ignore a recording stopped almost at once", "Prevents accidental clicks")
        short = SliderRow("Almost at once means", "", 3, 30, round(self._settings.get("short_seconds") * 10),
                          lambda step: f"under {step / 10:.1f} seconds", ends=("0.3 s", "3 s"))
        short.moved.connect(lambda step: self._settings.set("short_seconds", step / 10))
        short.setEnabled(bool(self._settings.get("ignore_short")))
        ignore.toggled.connect(short.setEnabled)
        rare.inside.addWidget(short)
        switch(rare, "keep_last_sound", "Keep the sound of my last recording on this PC", "To find out why a text was wrong. Only the newest one is kept")
        column.addStretch(1)
        return page

    def _shortcut_name(self, key: str) -> str:
        return shortcuts.describe(self._settings.get(key))

    def _shortcuts_in_words(self) -> dict:
        """For GET /settings/shortcuts. Called from the speak server's thread; only reads settings."""
        return {"dictate": self._shortcut_name("dictate_button"), "assistant": self._shortcut_name("request_button"),
                "assistant_enabled": bool(self._settings.get("assistant_shortcut"))}

    def _record_shortcut(self, key: str) -> None:
        """Record button: the next mouse button or key becomes this shortcut. Pressing it again cancels."""
        if self._capture == key:
            self._captured(key, None)
            return
        self._capture = key
        for other, record in self._shortcut_buttons.items():
            record.setText("Press it now..." if other == key else "Change")
        self._shortcut_note.setText("Press the mouse button, key or key combination now. Escape cancels.")

        def give_up() -> None:
            if self._capture == key:
                self._captured(key, None)

        QTimer.singleShot(15000, self._courier, give_up)

    def _captured(self, key: str, picked: dict | None) -> None:
        """A shortcut was recorded (or not: None). Saves it unless the other shortcut has it already."""
        self._capture = None
        for record in self._shortcut_buttons.values():
            record.setText("Change")
        other, other_title = next((name, title.lower()) for name, title, _ in SHORTCUT_ROWS if name != key)
        if picked is None:
            message = "Nothing changed."
        elif not shortcuts.valid(picked):
            message = "That cannot be a shortcut. Choose another key or button."
        elif shortcuts.same(picked, self._settings.get(other)):
            message = f"{shortcuts.describe(picked)} is already the {other_title} shortcut. Nothing changed."
        else:
            self._settings.set(key, picked)
            log.info("shortcut %s is now %s", key, shortcuts.describe(picked))
            message = f"Saved: {shortcuts.describe(picked)}."
            if "key" in picked and not picked.get("mods") and (0x30 <= picked["key"] <= 0x5A or picked["key"] == 0x20):
                message += " Note: that key no longer types anywhere while Voice Hub runs."
        self._shortcut_values[key].setText(self._shortcut_name(key))
        self._shortcut_note.setText(message)
        self._refresh()

    def _page_models(self) -> QWidget:
        """Speech to text: the list of models, or the settings of one of them in its place."""
        page, column = self._page("The model that turns your speech into text. Each one has its own settings.", scroll=True)
        card, _switch = self._cards(column)
        models = speech_models()
        wanted = self._settings.get("speech_model")
        self._model_list = ModelList(models, wanted if wanted in models or not models else models[0])
        self._model_list.picked.connect(self._on_speech_model)
        self._model_list.settings_wanted.connect(self._open_model_settings)
        listed = card("Speech models")
        listed.body.addWidget(self._model_list)
        self._model_message = label("", "quiet", wrap=True)
        self._model_message.hide()
        listed.body.addWidget(self._model_message)
        listed.body.addSpacing(4)
        column.addWidget(label("Groq models run on Groq's servers and use no memory here; the local model is then unloaded. "
                               "The others work without internet.", "quiet", wrap=True))
        column.addStretch(1)

        detail, inner = self._page(scroll=True)
        self._model_settings = ModelSettings(
            self._model_list.current(), lambda: self._settings.get("speech_options"),
            self._on_speech_options, self._speech_model_state, self._guard_wheel)
        self._model_settings.back.connect(self._show_model_list)
        inner.addWidget(self._model_settings)
        inner.addStretch(1)

        self._models_stack = QStackedWidget()
        self._models_stack.addWidget(page)
        self._models_stack.addWidget(detail)
        return self._models_stack

    def _page_groq(self) -> QWidget:
        page, column = self._page("Groq runs speech to text and voices on its own servers, over the internet.", scroll=True)
        card, switch = self._cards(column)
        online = card("Your key")
        online.body.addWidget(label("Your recordings and the text to speak are sent to Groq while a Groq model "
                                    "is selected. Get a key at console.groq.com.", "quiet", wrap=True))
        online.body.addSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(8)
        key_box = QLineEdit()
        key_box.setEchoMode(QLineEdit.Password)
        key_box.setPlaceholderText("Paste your Groq key here")
        save = button("Save", "primary")
        save.setFixedWidth(76)
        test = button("Test", "secondary")
        test.setFixedWidth(76)
        line.addWidget(key_box, 1)
        line.addWidget(save)
        line.addWidget(test)
        online.body.addLayout(line)
        online.body.addSpacing(4)
        key_state = label(" ", "saved", wrap=True)
        online.body.addWidget(key_state)
        online.body.addSpacing(4)

        def show_key_state(message: str = "") -> None:
            key_state.setText(message or ("A key is saved in the Windows password store." if groq.has_key() else "No key saved yet."))

        def save_key() -> None:
            try:
                groq.save_key(key_box.text())
            except OSError as error:
                show_key_state(str(error))
                return
            key_box.clear()
            show_key_state("Saved in the Windows password store." if groq.has_key() else "The key was removed.")

        def test_key() -> None:
            show_key_state("Checking...")
            threading.Thread(target=lambda: (lambda result: self._post(lambda: show_key_state(
                f"Not working: {result}" if result else "The key works.")))(groq.check()), daemon=True).start()

        save.clicked.connect(save_key)
        key_box.returnPressed.connect(save_key)
        test.clicked.connect(test_key)
        show_key_state()
        use = card("Dictation with Groq")
        at_end = switch(use, "groq_at_end", "Send the whole recording at the end",
                        "One request per recording uses less of your Groq allowance. Off: each sentence is sent when you pause", first=True)
        at_end.toggled.connect(lambda on: self._apply_fallback())
        column.addStretch(1)
        return page

    # ---- the settings of each speech model ----

    def _open_model_settings(self, name: str) -> None:
        """The settings of one speech model, in the place of the list."""
        self._model_settings.show_model(name)
        self._open_place("Models", 0)
        self._models_stack.setCurrentIndex(1)
        self._models_stack.currentWidget().verticalScrollBar().setValue(0)

    def _show_model_list(self) -> None:
        self._model_settings.flush()
        self._models_stack.setCurrentIndex(0)

    def _paint_models(self) -> None:
        """How each speech model is used now: in the list, and above its settings."""
        self._model_settings.refresh()
        badges: dict[str, tuple[str, str | None]] = {}
        if self._settings.get("groq_fallback"):
            chosen = self._model_list.current()
            chain = [name for name in list(self._settings.get("speech_chain")) or default_speech_chain() if name != chosen]
            badges = {name: (f"Fallback {index}", None) for index, name in enumerate(chain, 1)}
        if self._dictation is not None:
            badges[self._dictation.model] = ("In use", "ok")
        if self._loading_model:
            badges[self._loading_model] = ("Loading...", "checking")
        self._model_list.paint(badges, self._settings.get("speech_options"))

    def _say_model(self, message: str) -> None:
        """A line under the list of speech models, and on the Home page."""
        self._model_message.setText(message)
        self._model_message.setVisible(bool(message))
        if message:
            self._hint.setText(message)

    def _speech_model_state(self, name: str) -> tuple[str, str]:
        """How a speech model is used now, for the note above its settings."""
        if self._dictation is None:
            return "The speech model is still loading. Your changes are saved.", "checking"
        if self._loading_model == name:
            return "Loading this model with your settings. It takes a few seconds.", "checking"
        if name == self._dictation.model:
            if self._dictation.settings_refused:
                return ("The model could not work with these settings, so it runs on its defaults. "
                        "Change one, or reset them."), "problem"
            if self._reload_timer.isActive():
                return "Saved. The model loads again in a moment, after any recording that is running.", "checking"
            return "This is the model you use now. Changes count from the next sentence.", "ok"
        chain = list(self._settings.get("speech_chain")) or default_speech_chain()
        if self._settings.get("groq_fallback") and name in chain:
            return "This model is in your fallback order. It uses these settings when it steps in.", "checking"
        return "You do not use this model now. Its settings are saved for when you choose it.", "checking"

    def _on_speech_options(self, options: dict) -> None:
        self._settings.set("speech_options", options)
        log.info("speech model settings: %s", {key: sorted(own) for key, own in options.items()})
        self._apply_speech_options()

    def _apply_speech_options(self) -> None:
        """Hands the settings to the model in use. Those it only reads while loading make it load again."""
        if self._dictation is None:
            return
        refused = lambda name: self._post(self._paint_models)
        if self._dictation.set_options(self._settings.get("speech_options"), refused, self._expected_words()):
            self._reload_timer.start(1200)
        else:
            self._reload_timer.stop()
        self._paint_models()

    def _reload_speech_model(self) -> None:
        if self._dictation is None or self._recording() or self._processing or self._loading_model:
            self._reload_timer.start(1000)  # later; until then the model goes on with its old settings
        elif self._dictation.set_options(self._settings.get("speech_options"), words=self._expected_words()):
            self._load_speech_model(self._dictation.model)
        self._paint_models()

    def _apply_fallback(self) -> None:
        on = bool(self._settings.get("groq_fallback"))
        self._speaker.fallback = on
        self._speaker.chain = list(self._settings.get("voice_chain"))
        if self._dictation is not None:
            self._dictation.set_groq(on, bool(self._settings.get("groq_at_end")), list(self._settings.get("speech_chain")),
                                     lambda name: self._services.set_in_use("speech", name))
            self._apply_speech_options()
            self._post(self._paint_in_use)

    def _page_fallback(self) -> QWidget:
        """The fallback order of dictation and of the voice, which the owner can change."""
        page, column = self._page("What takes over when a model or voice cannot be used: no internet, Groq's limit used up, "
                                  "or not installed.", scroll=True)
        card, switch = self._cards(column)
        on = card("When one fails")
        fallback = switch(on, "groq_fallback", "Go on with the next in the list", "Off: only the chosen model and voice are tried", first=True)
        fallback.toggled.connect(lambda _on: self._apply_fallback())

        def save_models(chain: list[str]) -> None:
            self._settings.set("speech_chain", chain)
            self._apply_fallback()
            log.info("speech fallback order: %s", " > ".join(chain))

        speech = card("Speech to text")
        speech.body.addWidget(label("The model you chose comes first, then this list from the top.", "quiet", wrap=True))
        speech.body.addSpacing(8)
        speech_chain = list(self._settings.get("speech_chain")) or default_speech_chain()
        self._speech_chain_editor = ChainEditor(chain_speech_models(), speech_chain, save_models)
        speech.body.addWidget(self._speech_chain_editor)
        speech.body.addSpacing(6)

        def save_voices(chain: list[str]) -> None:
            self._settings.set("voice_chain", chain)
            self._apply_fallback()
            log.info("voice fallback order: %s", " > ".join(chain))

        voice = card("Voice")
        voice.body.addWidget(label("The voice a reply asks for comes first, then this list from the top. "
                                   "Keep them all male or all female, so a fallback sounds alike.", "quiet", wrap=True))
        voice.body.addSpacing(8)
        self._voice_chain_editor = ChainEditor(chain_voices(), list(self._settings.get("voice_chain")), save_voices)
        voice.body.addWidget(self._voice_chain_editor)
        voice.body.addSpacing(6)
        column.addStretch(1)
        return page

    def _page_words(self) -> QWidget:
        page, column = self._page("Names and terms the speech model should expect: companies, products, projects, people. "
                                  "The assistant adds to this list too.", scroll=True)
        card, switch = self._cards(column)
        listed = card("Words to expect")
        self._words_list = WordsList(lambda: self._store.words)
        self._words_list.added.connect(lambda word: self._store.change_word(word, "add_word"))
        self._words_list.removed.connect(lambda word: self._store.change_word(word, "remove_word"))
        listed.body.addWidget(self._words_list, 1)
        column.setStretchFactor(listed, 1)
        use = switch(listed, "assistant_words", "Use these words when I speak",
                     "They go to the speech model with each recording; a Groq model runs online. Words you typed in the settings "
                     "of a model come first")
        use.toggled.connect(lambda _on: self._apply_words())
        self._show_words_used()
        return page

    # ---- the assistant window ----

    def _connect_assistant(self) -> None:
        """What the assistant window does in the app, and its settings."""
        window = self._assistant
        window.on_send = lambda text: self._on_finished(text, False, from_chat=True)
        window.on_answer = lambda question, choice: self._tell_program("answer", question=question, choice=choice)
        window.on_open_task = lambda task: self._tell_program("open", task=task)
        window.talk_button = lambda: self._shortcut_name("request_button")
        window.on_voice = self._set_voice
        window.on_quiet = self._on_chat_quiet
        window.on_moved = self._on_view_dropped
        window.on_full_moved = lambda place: self._settings.set("assistant_full", place)
        window.on_showing = lambda on: setattr(self, "_reply_open", on)
        window.voice_busy = self._voice_coming
        self._read_reply_time()
        window.seconds = self._settings.get("caption_seconds")
        window.auto_close = bool(self._settings.get("caption_auto_close"))
        window.set_place(self._settings.get("caption_place"), (self._settings.get("caption_x"), self._settings.get("caption_y")))
        window.set_effects(bool(self._settings.get("assistant_effects")))
        window.full.put(self._settings.get("assistant_full"))
        self._load_character()

    def _voice_coming(self) -> bool:
        """A reply is heard, being made, or waits in the queue. Voice off and text only are no voice to wait for."""
        return self._speaker.busy and not self._speaker.muted and self._speaker.output != "show"

    def _read_reply_time(self) -> None:
        """"Until I close it" was a time of 0 seconds; now it is the switch "Close by itself", turned off."""
        if self._settings.get("caption_seconds") == 0:
            self._settings.set("caption_auto_close", False)
            self._settings.set("caption_seconds", -1)

    def _tell_program(self, action: str, **fields) -> bool:
        """A button in the assistant window. False when no program is listening."""
        if not self._hub.listeners:
            return False
        self._hub.publish("assistant.action", action=action, **fields)
        return True

    def _on_store(self, what: str) -> None:
        if what == "words":
            self._apply_words()
        else:
            self._assistant.changed(what)

    def _on_spoken(self, text: str, about: dict) -> None:
        """A program had a text spoken. Called from the server's thread; the store takes calls from any thread."""
        self._store.add_message("manager", text, task=about.get("task", ""), message_id=about.get("message_id", ""))

    def _on_view_dropped(self, x: int, y: int) -> None:
        self._settings.set("caption_x", x)
        self._settings.set("caption_y", y)
        self._settings.set("caption_place", VIEW_DROPPED)
        self._place_menu.setCurrentText(VIEW_DROPPED)

    def _load_character(self) -> None:
        """Reads the pictures in the background; a damaged character is no character."""
        name = characters.chosen(self._settings.get("assistant_character"))

        def read() -> None:
            made = characters.load(name) if name else None
            self._post(lambda: self._assistant.set_character(made))

        threading.Thread(target=read, name="character", daemon=True).start()

    def _list_characters(self) -> None:
        """The characters whose folders are there now, and no character."""
        menu = self._character_menu
        menu.blockSignals(True)
        menu.clear()
        menu.addItem(NO_CHARACTER, characters.NOBODY)
        for folder, shown in characters.names().items():
            menu.addItem(shown, folder)
        menu.setCurrentIndex(max(0, menu.findData(characters.chosen(self._settings.get("assistant_character")) or characters.NOBODY)))
        menu.blockSignals(False)

    def _on_character(self, folder: str) -> None:
        self._settings.set("assistant_character", folder)
        self._load_character()

    # ---- the words to expect ----

    def _expected_words(self) -> list[dict]:
        return self._store.words if self._settings.get("assistant_words") else []

    def _apply_words(self) -> None:
        self._apply_speech_options()
        self._show_words_used()

    def _show_words_used(self) -> None:
        """How many of the words the speech model in use takes."""
        if not hasattr(self, "_words_list"):
            return
        name = self._dictation.model if self._dictation is not None else self._settings.get("speech_model")
        about = SPEECH_MODELS.get(name)
        words = self._store.words
        if not words:
            note = "The list is empty."
        elif about is None or not any(option.key == "words" for option in about.options):
            note = f"{len(words)} words. {name.partition(' (')[0]}, the speech model you use now, cannot be given words."
        else:
            typed = str((self._settings.get("speech_options").get(about.key) or {}).get("words", ""))
            taken = {part.strip().casefold() for part in expected(typed, words, MOST_LETTERS, MOST_PIECES).split(",")}
            fit = sum(" ".join(entry["word"].replace(",", " ").split()).casefold() in taken for entry in words)
            note = (f"{len(words)} words." if fit == len(words) else
                    f"{len(words)} words. The speech model you use now takes only a short list: {fit} of them, from the top.")
        self._words_list.fill(note)

    def _page_sign(self) -> QWidget:
        page, column = self._page("The small sign on the screen that shows Voice Hub is recording or working.", scroll=True)
        card, switch = self._cards(column)

        show = card("What it shows")
        switch(show, "show_indicator", "Show the sign", "Red while recording, amber while processing", first=True)
        switch(show, "show_words", "Show the words it hears", "A line of text next to the sign, while you speak")

        where = card("Where it sits")
        place = ChoiceRow("Place", PLACES, self._settings.get("sign_place"),
                          "You can also drag the sign with the mouse. It stays where you drop it.")
        self._sign_place = place.menu
        place.picked.connect(self._on_sign_place)
        where.body.addWidget(place)
        switch(where, "sign_locked", "Lock the sign in place", "It cannot be dragged, and mouse clicks pass through it")

        column.addStretch(1)
        return page

    def _page_sound(self) -> QWidget:
        page, column = self._page("What happens to the other sound on your PC.", scroll=True)
        card, switch = self._cards(column)

        record = card("While I record")
        switch(record, "pause_media", "Pause music and videos", "They continue when you stop", first=True)
        switch(record, "mute_sound", "Mute all other sound", "Calls, games, and notifications")

        talk = card("While the voice talks")
        lower = switch(talk, "lower_others", "Turn other programs down", "Music, videos and calls get quieter, then come back", first=True)
        lower.toggled.connect(lambda on: None if on else self._duck.end())
        others = SliderRow("How loud they stay", "", 0, 20, round(self._settings.get("others_volume") / 5), lambda step: f"{step * 5}%")

        def on_others(step: int) -> None:
            self._settings.set("others_volume", step * 5)
            self._duck.adjust(step * 5)  # heard at once when the voice is talking

        others.moved.connect(on_others)
        others.setEnabled(bool(self._settings.get("lower_others")))
        lower.toggled.connect(others.setEnabled)
        talk.body.addWidget(others)

        column.addStretch(1)
        return page

    def _page_voice(self) -> QWidget:
        page, column = self._page("The voice that reads text out loud, for you and for other programs.", scroll=True)
        card, switch = self._cards(column)
        if not self._speaker.available:
            card("Voice").body.addWidget(label("No voice is installed.", "quiet"))
            column.addStretch(1)
            return page

        source, name = split_voice(self._speaker.voice)
        first = card("Voice")
        sources = ChoiceRow("Source", voice_sources(), source)
        self._source_menu = sources.menu
        sources.picked.connect(self._on_source)
        first.body.addWidget(sources)
        voices = ChoiceRow("Voice", voices_of(source), name)
        self._voice_menu = voices.menu
        voices.picked.connect(self._on_voice)
        first.body.addWidget(voices)
        first.body.addSpacing(4)
        line = QHBoxLayout()
        line.setSpacing(8)
        self._source_note = label(SOURCE_NOTES.get(source, ""), "quiet", wrap=True)
        line.addWidget(self._source_note, 1)
        line.addSpacing(8)
        test = button("Test", "primary", "play")
        test.clicked.connect(self._test_voice)
        stop = button("Stop", "secondary", "stop", "#E8ECF4")
        stop.clicked.connect(self._stop_voice)
        line.addWidget(test)
        line.addWidget(stop)
        first.body.addLayout(line)
        first.body.addSpacing(8)
        self._source_cost = Banner()
        first.body.addWidget(self._source_cost)
        first.body.addSpacing(4)
        self._show_source_cost(source)

        how = card("Speed and loudness")
        speed = SliderRow("Speed", "", 14, 30, round(self._settings.get("voice_speed") / 5), lambda step: f"{step * 5}%")
        speed.moved.connect(self._on_speed)
        how.body.addWidget(speed)
        how.body.addWidget(divider())
        loud = SliderRow("Loudness", "",
                         4, 40, round(self._settings.get("voice_loudness") / 25), lambda step: f"{step * 25}%")

        def on_loud(step: int) -> None:
            self._settings.set("voice_loudness", step * 25)
            self._speaker.loudness = step * 25 / 100  # heard at once, also in the middle of a sentence

        loud.moved.connect(on_loud)
        how.body.addWidget(loud)

        arabic = [voice for voice in chain_voices() if reads_arabic(voice)]
        if arabic:
            other = card("Arabic text")
            auto = SwitchRow("Read Arabic text with an Arabic voice",
                             "Your chosen voice still reads everything else. English voices cannot read Arabic",
                             bool(self._settings.get("arabic_auto")), below=True)
            other.body.addWidget(auto)
            wanted = self._settings.get("arabic_voice")
            which = ChoiceRow("Arabic voice", arabic, wanted if wanted in arabic else arabic[0])
            which.setEnabled(auto.switch.isChecked())
            other.body.addWidget(which)

            def on_arabic(on: bool) -> None:
                which.setEnabled(on)
                self._settings.set("arabic_auto", on)
                self._settings.set("arabic_voice", which.menu.currentText())
                self._apply_arabic()

            auto.toggled.connect(on_arabic)
            which.picked.connect(lambda _name: on_arabic(auto.switch.isChecked()))
        column.addStretch(1)
        return page

    def _page_replies(self) -> QWidget:
        page, column = self._page("How a reply reaches you: spoken, as text on the screen, or both.", scroll=True)
        card, switch = self._cards(column)
        output = card("Speak or show")
        replies = ChoiceRow("Replies", OUTPUTS, self._settings.get("voice_output"),
                            "In a meeting, show them as text without sound. Also in the tray menu: Silent.")
        self._output_menu = replies.menu
        replies.picked.connect(self._set_output)
        output.body.addWidget(replies)

        def on_place(place: str) -> None:
            self._settings.set("caption_place", place)
            self._assistant.set_place(place)

        seconds = self._settings.get("caption_seconds")
        shown_time = next((name for name, value in CAPTION_TIMES.items() if value == seconds), "Long enough to read it")

        def on_time(name: str) -> None:
            self._settings.set("caption_seconds", CAPTION_TIMES[name])
            self._assistant.seconds = CAPTION_TIMES[name]

        output.body.addWidget(divider())
        where = ChoiceRow("Where the text appears", VIEW_PLACES, self._settings.get("caption_place"))
        self._place_menu = where.menu
        where.picked.connect(on_place)
        output.body.addWidget(where)
        closes = switch(output, "caption_auto_close", "Close by itself",
                        "After the voice has finished. Off: a reply stays until you close it")
        stays = ChoiceRow("How long it stays", CAPTION_TIMES, shown_time)
        stays.picked.connect(on_time)
        stays.setEnabled(bool(self._settings.get("caption_auto_close")))
        closes.toggled.connect(stays.setEnabled)
        closes.toggled.connect(self._assistant.set_auto_close)
        output.body.addWidget(stays)

        look = card("Character")
        who = ChoiceRow("Character", [], "", "The picture in the assistant window. Its colour shows the mood. "
                        "Each folder in assets/characters is one.")
        self._character_menu = who.menu
        self._character_menu.opening.connect(self._list_characters)
        self._list_characters()
        who.picked.connect(lambda _name: self._on_character(self._character_menu.currentData()))
        look.body.addWidget(who)
        effects = switch(look, "assistant_effects", "Let it move", "Off: a still picture that only changes its mood. It also stays still "
                         "when Windows animations are off")
        effects.toggled.connect(self._assistant.set_effects)

        stopping = card("Stopping")
        switch(stopping, "escape_stops_voice", "Escape stops the voice", "Press Escape while it talks. Other apps do not see that Escape", first=True)
        column.addStretch(1)
        return page

    def _page_connections(self) -> QWidget:
        page, column = self._page("Other programs on this PC can listen for speech and send text to be spoken.", scroll=True)
        card, _switch = self._cards(column)
        if self._speak_error:
            problem = Banner()
            problem.set(f"The connection is not working: {self._speak_error}", "problem")
            column.addWidget(problem)

        first = card("Requests")
        first.body.addWidget(label("Send requests to", "strong"))
        first.body.addSpacing(2)
        first.body.addWidget(label("Leave empty if programs listen on their own.", "quiet"))
        first.body.addSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(8)
        send_to = QLineEdit(self._settings.get("send_to"))
        send_to.setPlaceholderText("http://127.0.0.1:3080/api/...")
        save = button("Save", "primary")
        save.setFixedWidth(76)
        line.addWidget(send_to, 1)
        line.addWidget(save)
        first.body.addLayout(line)
        saved = label(" ", "saved")
        first.body.addWidget(saved)

        def save_address() -> None:
            self._settings.set("send_to", send_to.text().strip())
            saved.setText("Saved.")
            QTimer.singleShot(2000, lambda: saved.setText(" "))

        save.clicked.connect(save_address)
        send_to.returnPressed.connect(save_address)
        send_to.editingFinished.connect(lambda: self._settings.set("send_to", send_to.text().strip()))

        second = card("Local address and key")
        row = QHBoxLayout()
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(label("Local address", "rowSub"))
        address = label(f"http://127.0.0.1:{self._settings.get('speak_port')}", "mono")
        address.setTextInteractionFlags(Qt.TextSelectableByMouse)
        texts.addWidget(address)
        row.addLayout(texts, 1)
        copy = button("Copy the key", "secondary", "copy", "#E8ECF4")

        def copy_key() -> None:
            copy_text(self._settings.get("speak_key"))
            copy.setText("Copied")
            copy.setIcon(glyph("check", "#4ADE80"))
            QTimer.singleShot(1500, lambda: (copy.setText("Copy the key"), copy.setIcon(glyph("copy", "#E8ECF4"))))

        copy.clicked.connect(copy_key)
        row.addWidget(copy, 0, Qt.AlignVCenter)
        second.body.addLayout(row)
        second.body.addSpacing(12)
        box = QFrame()
        box.setObjectName("inset")
        grid = QGridLayout(box)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setVerticalSpacing(6)
        grid.setColumnMinimumWidth(0, 126)
        for index, (path, what) in enumerate((("/events", "Hear what you say, live"), ("/speak", "Say text out loud"), ("/synthesize", "Get text as a sound file"))):
            grid.addWidget(label(path, "path"), index, 0)
            grid.addWidget(label(what, "intro"), index, 1)
        grid.setColumnStretch(1, 1)
        second.body.addWidget(box)
        second.body.addSpacing(10)
        second.body.addWidget(label("Every request needs the key in the X-Voice-Key header.", "quiet"))
        second.body.addSpacing(6)
        column.addStretch(1)
        return page

    def _page_microphone(self) -> QWidget:
        page, column = self._page("Which microphone Voice Hub listens to, and its volume in Windows.", scroll=True)
        card, switch = self._cards(column)

        choice = card("Microphone")
        use = ChoiceRow("Use", [], "")
        self._mic_menu = use.menu
        self._mic_menu.setToolTip("Pick one to keep it when a headset is plugged in. Follow Windows uses the Windows default microphone.")
        self._mic_menu.activated.connect(lambda index: self._choose_microphone(self._mic_menu.itemData(index) or ""))
        choice.body.addWidget(use)
        self._mic_in_use = label("", "quiet", wrap=True)
        choice.body.addWidget(self._mic_in_use)
        choice.body.addSpacing(6)
        self._show_microphone()

        first = card("Volume")
        row = QHBoxLayout()
        self._mic_label = QLabel()
        self._mic_label.setStyleSheet("color: #F3F5F8; font-size: 14px; font-weight: 600;")
        self._mic_now = Badge("Now: ...")
        row.addWidget(self._mic_label)
        row.addStretch(1)
        row.addWidget(self._mic_now)
        first.body.addLayout(row)
        first.body.addSpacing(10)
        self._mic_slider = QSlider(Qt.Horizontal)
        self._mic_slider.setRange(0, 100)
        self._mic_slider.setValue(self._settings.get("mic_level"))
        self._mic_slider.valueChanged.connect(self._on_mic_slider)
        first.body.addWidget(self._mic_slider)
        ticks = QHBoxLayout()
        ticks.addWidget(label("0%", "tick"))
        ticks.addStretch(1)
        ticks.addWidget(label("100%", "tick"))
        first.body.addLayout(ticks)
        first.body.addSpacing(6)
        switch(first, "keep_mic_level", "Keep this volume", "Put it back when another program changes it")
        switch(first, "raise_mic_while_dictating", "Raise it to 100% while I record",
               "So faint speech is heard clearly, then back to this volume")

        second = card("Recent volume changes")
        self._mic_log = QTextEdit()
        self._mic_log.setReadOnly(True)
        self._mic_log.setPlaceholderText("No other app has changed the microphone volume since Voice Hub started.")
        self._mic_log.setMinimumHeight(96)
        self._mic_log.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)  # as high as the window leaves room for
        second.body.addWidget(self._mic_log, 1)
        second.body.addSpacing(6)
        column.setStretchFactor(second, 1)
        self._show_mic(self._settings.get("mic_level"))
        return page

    # ---- the home page ----

    def _paint_home(self, state: str, hint: str = "") -> None:
        """Dress the big status card for one state: loading, ready, recording, processing, problem."""
        _top, _bottom, _border, dot, title_color, hint_color = HERO[state]
        escape = bool(self._settings.get("escape_cancels"))
        titles = {"loading": "Loading model...", "ready": "Ready", "recording": "Recording...", "processing": "Processing...", "problem": "Problem"}
        hints = {
            "loading": "Please wait a moment.",
            "ready": f"Press {self._shortcut_name('dictate_button')} to start. Text is typed where your cursor is.",
            "recording": f"Press {self._shortcut_name('dictate_button')} again to stop." + (" Press Escape to cancel." if escape else ""),
            "processing": "Turning your speech into text.",
            "problem": "",
        }
        self._hero.set_state(state)
        self._dot.set(dot, pulsing=state == "recording")
        self._status.setText(titles[state])
        self._status.setStyleSheet(f"color: {title_color}; font-size: 23px; font-weight: 700;")
        self._hint.setText(hint or hints[state])
        self._hint.setStyleSheet(f"color: {hint_color}; font-size: 13px;")
        self._wave.setVisible(state == "recording")
        self._sweep.setVisible(state == "processing")
        self._wave_gap.setVisible(state in ("recording", "processing"))
        if state == "recording" and escape:
            self._status_badge.setText("Esc to cancel")
            self._status_badge.set_tone(("#33191F", "#6B272E", "", "#FCA5A5"))
            self._status_badge.show()
        elif state == "ready":
            self._status_badge.setText(self._shortcut_name("dictate_button"))
            self._status_badge.set_tone(None)
            self._status_badge.show()
        else:
            self._status_badge.hide()
        recording = state == "recording"
        self._button.setText("Stop dictation" if recording else "Start dictation")
        self._button.setIcon(glyph("stop" if recording else "mic", "#FFFFFF"))
        self._button.setObjectName("danger" if recording else "primary")
        self._button.style().unpolish(self._button)
        self._button.style().polish(self._button)
        self._button.setEnabled(self._dictation is not None)
        if self._no_microphone and not recording:
            # Nothing to record from: the button leads to where a microphone is turned on.
            self._button.setText("Open Windows sound settings")
            self._button.setIcon(glyph("sliders", "#FFFFFF"))
            self._button.setEnabled(True)

    @staticmethod
    def _open_sound_settings() -> None:
        os.startfile("ms-settings:sound")

    def _refresh(self) -> None:
        """Show the right state everywhere: the home page, the sign on screen and the tray."""
        recording = self._recording()
        if recording:
            self._problem = ""
        if self._dictation is None:
            self._paint_home("problem" if self._problem else "loading", self._problem)
        elif recording:
            self._paint_home("recording")
        elif self._processing:
            self._paint_home("processing")
        elif self._problem:
            self._paint_home("problem", self._problem)
        else:
            self._paint_home("ready")
        sign = bool(self._settings.get("show_indicator"))
        self._overlay.movable = not self._settings.get("sign_locked")
        if recording and sign:
            self._overlay.show_sign()
        elif self._processing and sign:
            self._overlay.show_sign(processing=True)
        else:
            self._overlay.hide_sign()
        self._tray.setIcon(self._tray_icon(recording))
        self._tray.setToolTip(f"{APP_NAME}: recording" if recording else APP_NAME)
        self._tray_toggle.setText("Stop dictation" if recording else "Start dictation")

    @staticmethod
    def _tray_icon(recording: bool) -> QIcon:
        image = draw_icon(recording, size=64).convert("RGBA")
        data = image.tobytes("raw", "RGBA")
        return QIcon(QPixmap.fromImage(QImage(data, image.width, image.height, QImage.Format_RGBA8888).copy()))

    def _set_state(self, recording: bool) -> None:
        if recording:
            self._overlay.set_words("")
        self._refresh()

    def _set_processing(self, busy: bool) -> None:
        """Recording stopped and the last words are being worked out (busy), or that is done."""
        self._processing = busy
        self._refresh()

    def _show_words(self, text: str) -> None:
        if self._settings.get("show_indicator") and self._settings.get("show_words") and (self._recording() or self._processing):
            self._overlay.set_words(text)

    def _add_sentence(self, sentence: str) -> None:
        self._history.append(
            f'<span style="color:#6F7B91; font-family:Cascadia Mono, Consolas; font-size:12.5px;">{datetime.now():%H:%M}</span>'
            f'&nbsp;&nbsp;<span style="color:#E8ECF4;">{html.escape(sentence)}</span>'
        )
        bar = self._history.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _show_error(self, message: str) -> None:
        self._problem = message
        self._refresh()

    def _show(self) -> None:
        self._window.show()
        self._window.setWindowState(self._window.windowState() & ~Qt.WindowMinimized)
        self._window.raise_()
        self._window.activateWindow()

    # ---- speaking ----

    def _on_source(self, source: str) -> None:
        """Another voice source was picked: show its voices and go back to the one last used there."""
        names = voices_of(source)
        remembered = self._settings.get("voice_by_source").get(source)
        name = remembered if remembered in names else names[0]
        self._voice_menu.clear()
        self._voice_menu.addItems(names)
        self._voice_menu.setCurrentText(name)
        self._source_note.setText(SOURCE_NOTES.get(source, ""))
        self._show_source_cost(source)
        self._use_voice(source, name)

    def _show_source_cost(self, source: str) -> None:
        """Says what this source costs on this PC, measured now, so the user can decide."""
        self._source_cost.set("Checking what this costs on your PC...", "checking")

        def measure() -> None:
            # Asking the graphics card can take a moment, so it never runs on the window's thread.
            message, level = source_cost(source)

            def show() -> None:
                if self._source_menu.currentText() == source:
                    self._source_cost.set(message, level)

            self._post(show)

        threading.Thread(target=measure, daemon=True).start()

    def _on_voice(self, name: str) -> None:
        self._use_voice(self._source_menu.currentText(), name)

    def _use_voice(self, source: str, name: str) -> None:
        full = join_voice(source, name)
        self._settings.set("voice", full)
        self._settings.set("voice_by_source", {**self._settings.get("voice_by_source"), source: name})
        self._speaker.voice = full
        self._speaker.warm_up()  # load that source now, not at the first reply

    def _apply_arabic(self) -> None:
        self._speaker.arabic_voice = self._settings.get("arabic_voice") if self._settings.get("arabic_auto") else ""

    def _on_speed(self, step: int) -> None:
        percent = step * 5
        self._settings.set("voice_speed", percent)
        self._speaker.speed = percent / 100

    def _on_sign_dropped(self, x: int, y: int) -> None:
        """The user dragged the sign somewhere."""
        self._settings.set("sign_x", x)
        self._settings.set("sign_y", y)
        self._settings.set("sign_place", DROPPED)
        self._sign_place.setCurrentText(DROPPED)

    def _on_sign_place(self, place: str) -> None:
        if place == DROPPED and self._overlay.place is None:
            place = PLACES[0]  # it was never dropped anywhere
            self._sign_place.setCurrentText(place)
        self._settings.set("sign_place", place)
        self._overlay.put(place)

    def _on_talking(self, talking: bool, about: dict | None = None) -> None:
        """The voice started or ended: turn the other programs down, or back up."""
        self._assistant.set_talking(talking, about)
        if talking:
            self._duck_timer.stop()
            if self._settings.get("lower_others") and not self._speaker.muted:  # a muted voice needs no room
                self._duck.begin(self._settings.get("others_volume"))
        else:
            # The next reply may follow soon: the others stay down as long as the speaker waits for it.
            self._duck_timer.start(int(LINGER_SECONDS * 1000) + 100)

    def _raise_others(self) -> None:
        if self._speaker.busy:
            self._duck_timer.start(400)
        else:
            self._duck.end()

    def _stop_voice(self) -> None:
        if self._speaker.busy:
            log.info("the voice was stopped by the owner")
        self._speaker.stop()
        self._assistant.end_replies()  # an open question stays

    def _set_output(self, name: str) -> None:
        """Speak, show the text with no sound, or both. Used by the Voice page and the tray."""
        if name not in OUTPUTS or name == self._settings.get("voice_output"):
            return
        self._settings.set("voice_output", name)
        self._speaker.output = OUTPUTS[name]
        if OUTPUTS[name] == "show":
            self._speaker.stop()  # going silent also silences what is playing now
        log.info("voice output: %s", name)
        if hasattr(self, "_assistant"):
            self._sync_voice()
        if hasattr(self, "_tray_silent"):
            self._tray_silent.blockSignals(True)
            self._tray_silent.setChecked(name == SILENT)
            self._tray_silent.blockSignals(False)
        menu = getattr(self, "_output_menu", None)
        if menu is not None and menu.currentText() != name:
            menu.setCurrentText(name)

    # ---- voice on and off ----
    # The assistant window's Voice button and its Text only switch show the same thing: whether a
    # reply is heard. Voice off keeps playing at volume 0, so on again is heard at once; Text only
    # makes no sound at all, so it saves work but a reply in progress cannot come back.

    def _voice_on(self) -> bool:
        return self._speaker.output != "show" and not self._speaker.muted

    def _sync_voice(self) -> None:
        self._assistant.set_voice(self._voice_on())

    def _set_voice(self, on: bool) -> None:
        """The Voice button: off plays speech at volume 0, on at the chosen loudness."""
        self._settings.set("voice_muted", not on)
        self._speaker.muted = not on
        if on and self._speaker.output == "show":
            self._set_output("Speak and show")  # out of Text only; the box keeps showing the replies
        if self._speaker.busy:  # the other programs follow the voice at once
            self._duck_timer.stop()
            if on and self._settings.get("lower_others"):
                self._duck.begin(self._settings.get("others_volume"))
            elif not on:
                self._duck.end()
        self._sync_voice()

    def _on_chat_quiet(self, quiet: bool) -> None:
        """The full view's Text only switch."""
        if quiet:
            self._set_output(SILENT)
            return
        if self._settings.get("voice_output") == SILENT:
            self._set_output("Speak out loud")
        self._set_voice(True)

    def _test_voice(self) -> None:
        self._speaker.say("أهلا. ده صوتي لما أرد عليك. الـ timer شغال دلوقتي." if reads_arabic(self._speaker.voice)
                          else "Hello. This is how I sound when I answer you. The timer is running.", interrupt=True)

    # ---- microphone volume ----

    def _on_mic_slider(self, level: int) -> None:
        self._settings.set("mic_level", level)
        if not self._recording():
            self._set_mic(level)
        self._show_mic(self._mic_seen if self._mic_seen is not None else level)

    def _set_mic(self, level: int) -> None:
        try:
            audio_thread.call(lambda: mic_volume.set_level(level))
            self._mic_seen = level  # our own change, not something to report
        except Exception:
            log.exception("could not set the microphone volume")

    def _show_mic(self, now: int) -> None:
        wanted = self._settings.get("mic_level")
        self._mic_label.setText(f"Microphone volume: {wanted}%")
        self._mic_now.setText(f"Now: {now}%")
        self._mic_now.set_tone("ok" if now == wanted or self._recording() else "warning")

    def _wanted_mic(self) -> tuple[int, bool]:
        """The level the microphone should have right now, and whether to enforce it."""
        if self._recording() and self._settings.get("raise_mic_while_dictating"):
            return 100, True
        return self._settings.get("mic_level"), self._settings.get("keep_mic_level")

    def _start_mic_watch(self) -> None:
        """Reads the volume once, then lets Windows tell us about every later change."""
        try:
            audio_thread.call(
                lambda: mic_volume.listen(lambda level, mark: self._post(lambda: self._on_mic_changed(level, mark)))
            )
            self._on_mic_changed(audio_thread.call(mic_volume.get_level))
        except Exception:
            log.exception("could not watch the microphone volume")

    def _restart_mic_watch(self) -> None:
        """Watch the volume of the microphone in use now, after it changed."""
        try:
            audio_thread.call(mic_volume.stop_listening)
        except Exception:
            log.exception("could not stop watching the old microphone")
        self._mic_seen = None  # another microphone: its volume is not a change to report
        self._start_mic_watch()

    # ---- which microphone ----

    def _choose_microphone(self, name: str) -> None:
        """The Microphone menu: use this microphone by name, or the Windows default one ("")."""
        self._settings.set("microphone", name)
        mic_bridge.preferred = name
        log.info("microphone: %s", name or "the Windows default")
        self._apply_microphone()

    def _apply_microphone(self) -> None:
        if self._recording():
            self._mic_retry.start(1000)  # the recording keeps its microphone; switch when it is over
            return
        self._bridge.stop()
        self._bridge.start()
        self._restart_mic_watch()
        self._show_microphone()

    def _show_microphone(self) -> None:
        """Fill the Microphone menu with what is connected now, and say which one is in use."""
        menu = getattr(self, "_mic_menu", None)
        if menu is None:
            return
        try:
            names = audio_thread.call(mic_volume.microphone_names)
        except Exception:
            log.exception("could not list the microphones")
            names = []
        chosen = self._settings.get("microphone") or ""
        menu.blockSignals(True)
        menu.clear()
        menu.addItem(FOLLOW_WINDOWS, "")
        for name in names:
            menu.addItem(name, name)
        if chosen and not any(mic_bridge.same_device(name, chosen) for name in names):
            menu.addItem(f"{chosen} (not connected)", chosen)
        menu.setCurrentIndex(max(0, menu.findData(chosen)) if chosen else 0)
        menu.blockSignals(False)
        try:
            index = mic_bridge.real_microphone()
            in_use = sd.query_devices(index)["name"] if index is not None else "none"
        except Exception:
            in_use = "unknown"
        note = "" if not chosen or mic_bridge.same_device(in_use, chosen) else "  ·  the chosen one is not connected, so Windows' default is used"
        self._mic_in_use.setText(f"In use now: {in_use}{note}")

    def _on_devices_settled(self) -> None:
        if not self._follow_devices():
            self._devices_timer.start(1000)  # recording now: try again when that is over

    def _follow_devices(self) -> bool:
        """Notices a microphone or speaker that was plugged in or pulled out, and moves to what works now.

        Returns False when a change is waiting because a recording is running.
        """
        try:
            mark = audio_thread.call(mic_volume.devices_mark)
        except Exception:
            log.exception("could not read the list of sound devices")
            return True
        if mark == self._devices_mark:
            return True
        first = not self._devices_mark
        if not first:
            if self._recording():
                return False  # the next check does it
            log.info("the sound devices changed: moving to the ones that work now")
            self._bridge.stop()
            try:
                audio_thread.call(mic_volume.stop_listening)
            except Exception:
                log.exception("could not stop watching the old microphone")
            try:
                # Speech that is playing goes on from the new default speaker.
                self._speaker.swap_output(reload_devices)
            except Exception:
                log.exception("could not reload the sound devices")
            self._bridge.start()
            self._restart_mic_watch()
        self._devices_mark = mark
        self._show_microphone()
        was_missing = self._no_microphone
        self._no_microphone = not audio_thread.call(mic_volume.has_microphone)
        if self._no_microphone:
            off = audio_thread.call(mic_volume.switched_off_microphones)
            log.warning("no microphone is connected; turned off in Windows: %s", ", ".join(off) or "none")
            if off:
                names = " and ".join(f'"{name}"' for name in off)
                self._show_error(f"{NO_MICROPHONE} {names} {'is' if len(off) == 1 else 'are'} turned off in Windows. Turn one on, or plug a microphone in.")
            else:
                self._show_error(f"{NO_MICROPHONE} Plug one in.")
        elif was_missing:
            self._show_error("")
        return True

    def _on_mic_changed(self, level: int, mark: str = "") -> None:
        """The microphone volume is now `level`. Report it if another app did it, and put it back."""
        try:
            changed_by_other = self._mic_seen is not None and level != self._mic_seen
            before = self._mic_seen
            self._mic_seen = level
            wanted, enforce = self._wanted_mic()
            restored = enforce and level != wanted
            if changed_by_other:
                ours = ("pythonw.exe", "python.exe")
                active, idle = audio_thread.call(mic_volume.apps_using_microphone)
                active = [name for name in active if name not in ours]
                idle = [name for name in idle if name not in ours]
                front = _front_window()
                note = (
                    f"{datetime.now():%d %b %H:%M:%S}: something changed the microphone from "
                    f"{before}% to {level}%. Recording then: {', '.join(active) or 'none'}. "
                    f"Had the microphone open: {', '.join(idle) or 'none'}."
                )
                log.warning("%s Mark of the changer: %s. Window in front: %s.", note, mark, front)
                suspects = ", ".join(active) or front
                self._mic_log.append(
                    f'<span style="color:#6F7B91; font-family:Cascadia Mono, Consolas; font-size:12.5px;">{datetime.now():%H:%M}</span>'
                    f'&nbsp;&nbsp;<span style="color:#E8ECF4;">Changed from {before}% to {level}%'
                    f'{" and put back to " + str(wanted) + "%" if restored else ""}. '
                    f"Using the microphone then: {html.escape(suspects)}.</span>"
                )
            if restored:
                self._set_mic(wanted)
            self._show_mic(self._mic_seen)
        except Exception:
            log.exception("could not handle the microphone volume change")

    # ---- actions ----

    def _recording(self) -> bool:
        return self._dictation is not None and self._dictation.recording

    def _toggle(self, typing: bool = True) -> None:
        if self._dictation is None:
            return
        if self._dictation.recording:
            self._dictation.toggle(typing)  # keep silence through the stop delay
            return

        self._follow_devices()  # a headset plugged in a second ago must already work
        if self._no_microphone:
            winsound.Beep(300, 400)  # the same low tone as any failed start
            return
        self._dictation.live = self._settings.get("type_live")  # fixed for the whole recording
        self._dictation.show_words = self._settings.get("show_indicator") and self._settings.get("show_words")
        self._dictation.stop_delay_ms = self._settings.get("stop_delay_ms")
        self._dictation.start_sound = bool(self._settings.get("start_sound"))
        before = self._settings.get("catch_before_ms") / 1000
        self._dictation.earlier_sound = lambda: self._bridge.recent(before, SAMPLE_RATE)
        self._dictation.too_short_seconds = self._settings.get("short_seconds") if self._settings.get("ignore_short") else 0
        self._dictation.keep_sound_at = LOG_DIR / "last-recording.wav" if self._settings.get("keep_last_sound") else None
        self._dictation.toggle(typing)

    def _on_speech_model(self, name: str) -> None:
        """The user picked another speech model: load it in the background, then switch."""
        if self._dictation is None or self._recording():
            self._say_model("Stop dictating first, then change the speech model." if self._dictation is not None
                            else "The speech model is still loading. Choose again in a moment.")
            return
        if name == self._dictation.model:
            return
        self._say_model(f"Loading {name}...")
        self._button.setEnabled(False)
        self._load_speech_model(name)

    def _load_speech_model(self, name: str) -> None:
        """Loads a speech model with its settings in the background, then dictation moves to it."""
        self._loading_model = name
        self._model_list.set_choosing(False)
        self._paint_models()
        options, words = self._settings.get("speech_options"), self._expected_words()

        def load() -> None:
            try:
                transcriber = Transcriber(name, options, words)
            except Exception as error:
                log.exception("could not load the speech model %s", name)
                message = str(error)

                def failed() -> None:
                    self._loading_model = ""
                    self._model_list.set_choosing(True)
                    self._model_list.set_current(self._dictation.model)
                    self._show_error(message)
                    self._say_model(f"{name} could not be loaded: {message}")
                    self._paint_models()

                self._post(failed)
                return

            def switch() -> None:
                again = name == self._dictation.model  # the same model, with changed settings
                self._loading_model = ""
                if not (again and self._processing) and self._dictation.use(transcriber):
                    if not again:
                        self._settings.set("speech_model", name)
                    log.info("speech model %s: %s", "loaded again" if again else "changed to", name)
                else:
                    transcriber.close()  # a recording started meanwhile; keep the old model
                self._apply_fallback()  # also hands over the settings, and tries again when they still need loading
                self._model_list.set_choosing(True)
                self._model_list.set_current(self._dictation.model)
                self._show_words_used()
                self._say_model("")
                self._paint_models()
                self._refresh()

            self._post(switch)

        threading.Thread(target=load, daemon=True).start()

    def _cancel(self) -> None:
        if self._dictation is not None:
            self._dictation.cancel()

    def _shortcut(self) -> str:
        return "dictate" if self._dictation is None or self._dictation.typing else "assistant"

    def _on_finished(self, text: str, typed: bool, from_chat: bool = False) -> None:
        """A recording ended: tell the listeners, and deliver a Mouse 4 request to its address.

        A message typed in the assistant window comes here too (`from_chat`), and goes out the same way,
        marked as typed: its spelling can be trusted.
        """
        shortcut = "dictate" if typed else "assistant"
        how = "typed" if from_chat else "spoken"
        url = self._settings.get("send_to").strip()
        if not typed and text:  # kept first: the program's board may come back with it at once
            self._store.add_message("you", text, how, unheard=not (self._hub.listeners or url))
        body = self._hub.publish("speech.finished", shortcut=shortcut, text=text, input=how)
        if typed or not text:
            return
        if not url:
            if not self._hub.listeners:
                self._post(lambda: self._show_error("Nothing received your request: no program is listening and no address is set."))
            return
        post(url, body, self._settings.get("speak_key"),
             lambda ok, detail: None if ok else self._post(lambda: self._show_error(f"Your request was not delivered: {detail}")))

    def _listen_start(self) -> None:
        self._speaker.stop()  # never record the app's own voice
        self._hub.publish("listening.started", shortcut=self._shortcut())
        request = self._shortcut() == "assistant"
        self._post(lambda: self._assistant.set_listening(request))
        if self._settings.get("raise_mic_while_dictating"):
            self._mic_before = self._mic_seen
            self._set_mic(100)
        self._quiet.begin(self._settings.get("pause_media"), self._settings.get("mute_sound"))

    def _listen_stop(self) -> None:
        self._post(lambda: self._assistant.set_listening(False))
        self._quiet.end()
        if self._settings.get("raise_mic_while_dictating"):
            before = self._settings.get("mic_level") if self._settings.get("keep_mic_level") else self._mic_before
            if before is not None:
                self._set_mic(before)

    def _quit(self) -> None:
        if self._dictation is not None:
            self._dictation.cancel()
            self._dictation.close()
        self._model_settings.flush()
        self._assistant.close()
        self._reload_timer.stop()
        self._devices_timer.stop()
        self._bridge.stop()
        self._speaker.close()
        self._duck.end()
        try:
            audio_thread.call(mic_volume.stop_listening_devices)
            audio_thread.call(mic_volume.stop_listening)
        except Exception:
            log.exception("could not stop watching the microphone")
        self._mouse.stop()
        self._keys.stop()
        self._tray.hide()
        self._qt.quit()

    # ---- background threads; they only hand work to the window's thread ----

    def _load_model(self) -> None:
        try:
            models = speech_models()
            wanted = self._settings.get("speech_model")
            transcriber = Transcriber(wanted if wanted in models else (models[0] if models else wanted),
                                      self._settings.get("speech_options"), self._expected_words())
        except Exception as error:
            log.exception("could not load the speech model")
            message = str(error)
            self._post(lambda: self._show_error(message))
            return
        dictation = Dictation(
            transcriber,
            on_state=lambda recording: self._post(lambda: self._set_state(recording)),
            on_sentence=lambda sentence: (
                self._hub.publish("speech.sentence", shortcut=self._shortcut(), text=sentence),
                self._post(lambda: self._add_sentence(sentence)),
            ),
            on_finished=self._on_finished,
            on_processing=lambda busy: self._post(lambda: self._set_processing(busy)),
            on_words=lambda text: self._post(lambda: self._show_words(text)),
            on_cancelled=lambda typed: self._hub.publish("speech.cancelled", shortcut="dictate" if typed else "assistant"),
            on_error=lambda message: self._post(lambda: self._show_error(message)),
            on_listen_start=self._listen_start,
            on_listen_stop=self._listen_stop,
            schedule_stop=lambda delay_ms, finish: QTimer.singleShot(delay_ms, self._courier, finish),
        )

        def ready() -> None:
            self._dictation = dictation
            self._apply_fallback()
            self._model_list.set_current(dictation.model)
            self._show_words_used()
            self._paint_models()
            self._refresh()

        self._post(ready)

    def _on_key_message(self, message, data) -> bool:
        # Runs inside the Windows keyboard hook, so it must return quickly.
        # Note: suppress_event() raises, so nothing after it runs.
        vk = data.vkCode
        down = message in (WM_KEYDOWN, WM_SYSKEYDOWN)
        if not data.flags & LLKHF_INJECTED and vk != shortcuts.MASK_KEY:
            if vk in self._swallow_keys:  # a shortcut key still held: hide its repeats and its key-up
                if not down:
                    self._swallow_keys.discard(vk)
                self._keys.suppress_event()
            if self._capture is not None and down and vk not in shortcuts.MODIFIER_KEYS:
                target, self._capture = self._capture, None
                picked = None if vk == VK_ESCAPE else {"key": vk, "mods": shortcuts.held_modifiers()}
                self._swallow_keys.add(vk)
                self._post(lambda: self._captured(target, picked))
                self._keys.suppress_event()
            if down and vk != VK_ESCAPE and vk not in shortcuts.MODIFIER_KEYS:
                mods = shortcuts.held_modifiers()
                for key, typing in (("dictate_button", True), ("request_button", False)):
                    if not typing and not self._settings.get("assistant_shortcut"):
                        continue
                    if shortcuts.matches_key(self._settings.get(key), vk, mods):
                        self._swallow_keys.add(vk)
                        if "Alt" in mods or "Win" in mods:
                            self._post(shortcuts.tap_mask_key)  # no Start menu or menu bar on release
                        self._post(lambda typing=typing: self._toggle(typing))
                        self._keys.suppress_event()
        # Escape while recording cancels the recording, and while the voice talks it stops the voice.
        # At any other time Escape is left alone.
        if data.vkCode == VK_ESCAPE and self._recording() and self._settings.get("escape_cancels"):
            if message in (WM_KEYDOWN, WM_SYSKEYDOWN):
                self._post(self._cancel)
            self._keys.suppress_event()  # the app in front does not see this Escape
        elif data.vkCode == VK_ESCAPE and (self._speaker.busy or self._escape_held or self._reply_open) and self._settings.get("escape_stops_voice"):
            # Escape while the voice is talking stops it. The key going up again is hidden too,
            # so the app in front never sees half an Escape.
            if message in (WM_KEYDOWN, WM_SYSKEYDOWN):
                self._escape_held = True
                self._post(self._stop_voice)
            else:
                self._escape_held = False
            self._keys.suppress_event()
        return True

    def _on_mouse_message(self, message, data) -> bool:
        # Runs inside the Windows mouse hook, so it must return quickly.
        # Only the middle and side buttons can be shortcuts; left, right and the wheel pass untouched.
        if message in (WM_XBUTTONDOWN, WM_XBUTTONUP, WM_MBUTTONDOWN, WM_MBUTTONUP):
            if message in (WM_MBUTTONDOWN, WM_MBUTTONUP):
                number = 3
            else:
                number = 4 if data.mouseData >> 16 == MOUSE_4 else 5
            if message in (WM_XBUTTONUP, WM_MBUTTONUP):
                if number in self._swallow_mouse:
                    self._swallow_mouse.discard(number)
                    self._mouse.suppress_event()  # other apps do not see this button
                return True
            if self._capture is not None:
                target, self._capture = self._capture, None
                self._swallow_mouse.add(number)
                self._post(lambda: self._captured(target, {"mouse": number}))
                self._mouse.suppress_event()
            for key, typing in (("dictate_button", True), ("request_button", False)):
                if not typing and not self._settings.get("assistant_shortcut"):
                    continue
                if shortcuts.matches_mouse(self._settings.get(key), number):
                    self._swallow_mouse.add(number)
                    self._post(lambda typing=typing: self._toggle(typing))  # dictation types; a request is only sent out
                    self._mouse.suppress_event()
        return True


def _front_window() -> str:
    """Title and program of the window the user is working in, for the microphone log."""
    try:
        import psutil

        window = ctypes.windll.user32.GetForegroundWindow()
        title = ctypes.create_unicode_buffer(120)
        ctypes.windll.user32.GetWindowTextW(window, title, 120)
        process_id = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(window, ctypes.byref(process_id))
        return f"{psutil.Process(process_id.value).name()} ({title.value})"
    except Exception:
        return "unknown"


def already_running() -> bool:
    """True when another copy of the app holds the lock. Two copies would fight over Mouse 5."""
    # A test copy with its own settings folder and port names itself, see AGENTS.md.
    name = "voice-hub-single-instance" + os.environ.get("VOICE_HUB_INSTANCE", "")
    ctypes.windll.kernel32.CreateMutexW(None, False, name)
    return ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS


def main() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG_DIR / "app.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # If Windows ever kills the app, this file says which line of the app was running.
    global _crash_file
    crash_log = LOG_DIR / "crash.log"
    if crash_log.exists() and crash_log.stat().st_size > 2_000_000:
        crash_log.replace(LOG_DIR / "crash-old.log")  # Windows writes harmless notes here too; keep it small
    _crash_file = open(crash_log, "a", encoding="utf-8")
    _crash_file.write(f"\n--- started {datetime.now():%Y-%m-%d %H:%M:%S} ---\n")
    _crash_file.flush()
    faulthandler.enable(_crash_file)
    if already_running():
        ctypes.windll.user32.MessageBoxW(None, "Voice Hub is already running. Look for its icon in the tray.", APP_NAME, 0x40)
        sys.exit(0)
    try:
        # So Windows shows this app's own icon in the taskbar, not Python's.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("voice-hub.app")
        qt = QApplication(sys.argv[:1])
        qt.setApplicationName(APP_NAME)
        qt.setQuitOnLastWindowClosed(False)
        # `--tab=Speaking` opens the window on that tab.
        tab = next((arg.split("=", 1)[1] for arg in sys.argv[1:] if arg.startswith("--tab=")), "")
        app = App(qt, start_hidden="--tray" in sys.argv[1:], open_tab=tab)  # noqa: F841 (must stay alive)
        code = qt.exec()
        logging.shutdown()
        # Leave at once: a helper thread that is slow to end must never keep a hidden copy
        # of the app alive, because that copy would block the next start.
        os._exit(code)
    except Exception:
        log.exception("the app stopped with an error")
        raise


if __name__ == "__main__":
    main()
