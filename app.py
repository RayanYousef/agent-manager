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
import traceback
import winsound
from datetime import datetime
from pathlib import Path

from pynput import keyboard, mouse
from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QImage, QLinearGradient, QPainter, QPen, QPixmap, QTextCursor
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

import always_listening
import name_sound
import own_voice
import voice_print
import wake_log
import wake_page
import audio_thread
import calling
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
from directions import layout_direction
from assistant_board import AssistantStore, expected
from assistant_window import DROPPED as VIEW_DROPPED, PLACES as VIEW_PLACES, Assistant
from overlay import DROPPED, PLACES, Overlay
from quiet import Quiet
from settings import Settings
from speaker import DEFAULT_VOICE, LINGER_SECONDS, SOURCE_KEYS, SOURCE_NOTES, Speaker, is_groq_voice, join_voice, source_cost, split_voice, voice_names, voice_sources, voices_of
import groq
import service_status
import shortcuts
from transcriber import OLD_NAMES as OLD_SPEECH_NAMES, SAMPLE_RATE, Transcriber, speech_models
from chain_editor import ChainEditor
from words_page import WordsList
from listening_page import ListeningCard, try_word, verdict
from names import APP_NAME
from review_page import MOST_MINUTES, look_picker as review_look_picker, minutes_in_words
from listening_sign import AMBER, LISTEN, TALK, VIOLET, ListeningSign, Part, in_short, listening_part, not_sent_part, problem_part, talk_part
import talk_asking
import talk_memory
from pc_sound import PcSound
from session_watch import SessionWatch
from waiting import Waiting
from talk_page import TalkCard
from teaching import Teaching
import last_run
import listening_cue
import model_memory
import speech_library
import strictness
import watcher
from home_page import OUTPUT_NAMES, OutputChoice, QuickSettings, Warnings
from look_page import LookPicker
from memory_page import OnThisPc, state_line
from model_memory import CARD, ModelMemory
from model_settings import ModelList, ModelSettings, shown_name
from remote_control import SPEEDS, Control, Refused
from voice_page import VoiceModelSettings
from service_status import IN_USE, NAMES as SERVICE_NAMES, SPEECH as GROQ_SPEECH, VOICE as GROQ_VOICE, ServiceStatus
from speaker import GROQ_LIMIT_HOLD_SECONDS, chain_voices, is_arabic, reads_arabic
from speech_options import MOST_LETTERS, MOST_PIECES
from transcriber import COHERE_LARGE, COHERE_NANO, SPEECH_MODELS, chain_speech_models, default_speech_chain, model_root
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
    KeyboardFocus,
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

WAKES = "What started a request"  # the closed group with the owner's list, see wake_page.py
NOT_SENT = "I didn't send that. Say, send it, or click the sign."  # said at once when a request was held back
ANSWER_SECONDS = 25  # so long the sign stays, and "send it" counts without the word: 4 s of them are the sentence itself
ANSWER_BY_WORD_SECONDS = 120  # and so long "Phantom, send it" means that request

LOG_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "voice-hub"

WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
VK_ESCAPE = 0x1B
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
LLMHF_INJECTED = 0x01  # the same for the mouse
LLKHF_INJECTED = 0x10  # a key sent by a program (such as our own Ctrl+V), not pressed by a person
SHORTCUT_ROWS = (("dictate_button", "Dictation", "What you say is typed at the cursor"),
                 ("request_button", "Talk to the assistant", "What you say is sent to it, not typed"),
                 ("talk_button", "Send the last moments of talk", "The assistant answers on the screen, without a sound"))
SHORTCUT_HELP = "A talk button can be any mouse button but left and right, any key, or a key with Ctrl, Alt, Shift or Win."
MOUSE_5 = 2  # XBUTTON2, the "Forward" side button
MOUSE_4 = 1  # XBUTTON1, the "Back" side button
ERROR_ALREADY_EXISTS = 183

PROBLEM_LASTS_MS, PROBLEM_SHOWN_MS = 3000, 6000  # a problem that lasts so long is said on the small sign for so long
SIGN_NOT_MOVED = -100000  # the saved place of the sign when it was never dragged
NO_MICROPHONE = "No microphone is connected."
OUTPUTS = {"Speak out loud": "speak", "Show on screen, no sound": "show", "Speak and show": "both"}
SILENT = "Show on screen, no sound"
SPEAK_AND_SHOW = "Speak and show"
FOLLOW_WINDOWS = "Follow Windows (the default microphone)"
CAPTION_TIMES = {"Long enough to read it": -1, "10 seconds": 10, "30 seconds": 30}
SPEECH_BACKUPS, VOICE_BACKUPS = "speech backups", "voice backups"  # names of two groups, see `_group`
# The menu on the left, in the order of a conversation: I talk, it replies. Setup is set apart at the bottom.
TABS = ("Home", "Talking", "Replies", "Models", "Setup")
TAB_ICONS = ("home", "mic", "voice", "sliders", "plug")
VIEWS = {"Models": ("Speech to text", "Text to speech")}
# Names `--tab=` also takes: (page, tab, the group to open there). The tabs, the closed groups, and every page and
# tab from before the window was reorganised on 25 December 2026.
PLACES_IN_WINDOW = {
    **{view: (page, index) for page, views in VIEWS.items() for index, view in enumerate(views)},
    **{page: (page, 0) for page in TABS},
    "Microphone": ("Talking", 0, "Microphone"), "Words": ("Talking", 0, "Words to expect"),
    "Words to expect": ("Talking", 0, "Words to expect"), "Sign on screen": ("Talking", 0, "Sign on screen"),
    WAKES: ("Talking", 0, WAKES), "Talk memory": ("Talking", 0), "Starting and stopping": ("Talking", 0, "Starting and stopping"), "Reply window": ("Replies", 0, "Reply window"),
    "Arabic text": ("Models", 1, "Arabic text"), "If it fails": ("Models", 0, SPEECH_BACKUPS),
    "Groq": ("Setup", 0), "Other programs": ("Setup", 0, "Other programs"), "Finding problems": ("Setup", 0, "Finding problems"),
    # the older names
    "Dictation": ("Talking", 0), "Voice": ("Models", 1), "Keep loaded": ("Models", 1), "Fallback order": ("Models", 0, SPEECH_BACKUPS),
    "Sound and mic": ("Talking", 0), "Other sound": ("Talking", 0), "Connections": ("Setup", 0, "Other programs"),
    "Shortcuts": ("Talking", 0), "While dictating": ("Talking", 0), "Sign": ("Talking", 0, "Sign on screen"),
    "Speaking": ("Models", 1), "Model settings": ("Models", 0), "Sound": ("Talking", 0),
}

log = logging.getLogger("app")


def loudness_in_words(step: int) -> str:
    """Above 300% `speaker.louder` holds back more and more of the strong parts: measured on 25 December 2026, the gain
    swings by 4 dB within a sentence at 300% and by 15 dB at 1000%."""
    return f"{step * 25}%" + ("  ·  louder, but less natural" if step * 25 > 300 else "")


def others_in_words(step: int) -> str:
    return f"{step * 5}%" + ("  ·  they are not turned down" if step * 5 >= 100 else "")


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
        self._problems_told: dict[str, str] = {}  # of Always listening and Talk memory, by the part of the small sign
        self._problems_shown: dict[str, str] = {}  # those that are on the small sign now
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
        self._wakes = wake_log.WakeLog(LOG_DIR / "wakes", on_change=lambda: self._post(self._wakes_changed), about_now=self._about_now)
        self._wakes.keep_clips = bool(self._settings.get("listen_clips"))
        self._speaker = Speaker(self._hub)
        # Which local models stay loaded, how long, and where they run.
        self._memory = ModelMemory(self._settings.get("keep_loaded"), places=self._settings.get("runs_on"))
        # Those that are on the card by default bring their own program; the others need the library for it.
        self._memory.can_use_card = lambda key: (speech_library.on_graphics_card or model_memory.MODELS[key].place == CARD
                                                 or model_memory.MODELS[key].other == model_memory.BUILT_IN)
        self._memory.chosen = self._chosen_models
        self._speaker.keep_in(self._memory)
        self._register_speech_models()
        self._duck = Duck(LOG_DIR / "volume-state.json")
        self._duck.recover()  # puts volumes back if an earlier run was killed while they were down
        self._duck_timer = QTimer()
        self._duck_timer.setSingleShot(True)
        self._duck_timer.timeout.connect(self._raise_others)
        self._speaker.on_talking = lambda talking: self._post(
            lambda about=dict(self._speaker.about), heard=self._speaker.heard: self._on_talking(talking, about, heard))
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
        for key, default in (("dictate_button", shortcuts.DEFAULT_DICTATE), ("request_button", shortcuts.DEFAULT_REQUEST),
                             ("talk_button", shortcuts.DEFAULT_TALK)):
            if not shortcuts.valid(self._settings.get(key)):
                self._settings.set(key, default)
        self._speaker.output = OUTPUTS.get(self._settings.get("voice_output"), "speak")
        self._speaker.muted = bool(self._settings.get("voice_muted"))
        # The assistant window: what the voice manager says and asks, its tasks, and all messages.
        self._was_heard = True  # the reply that is spoken now had a sound
        self._reply_open = False  # read by the keyboard hook, so Escape can close a reply on screen
        self._store = AssistantStore(LOG_DIR / "assistant.json", self._hub.publish)
        self._assistant = Assistant(self._store, lambda: self._speaker.level, self._level)
        # What waits for the owner: the round sign, "While you were away" and the review window.
        self._waiting = Waiting(LOG_DIR, self._assistant, self._hub.publish, self._settings.get, self._settings.set, self._post)
        self._waiting.in_call = lambda: bool(self._others_on_microphone())
        self._waiting.say = lambda words: self._speaker.say(words, about={"task": APP_NAME, "voice_only": True})
        self._waiting.can_say = lambda: self._voice_on() and not self._speaker.busy and not self._recording() and not self._processing
        self._waiting.speaking = lambda: self._speaker.replying
        reader = self._waiting.reader  # reads a plan or a report aloud, a few sentences ahead (read_aloud.py)
        reader.say = lambda words, about: self._speaker.say(words, about=about, aloud=True)
        reader.hush = lambda: self._speaker.stop(tell=False)
        reader.others = lambda: self._speaker.replying
        self._speaker.on_done = lambda about, status: self._post(lambda: reader.done(about, status))
        self._speaker.on_stopped = lambda: self._post(reader.stopped)
        self._store.on_change = lambda what: self._post(lambda: self._on_store(what))
        self._hub.on_listeners = lambda count: self._post(lambda: (self._waiting.reviews.program_came(), self._assistant.set_program(count > 0)))
        self._speaker.on_text = lambda text, about, silent: None if about.get("voice_only") else self._post(
            lambda: self._assistant.show_reply(text, about, silent))
        self._speaker.on_place = lambda about, *place: self._post(
            lambda: reader.placed(about) if about.get("reading") else self._assistant.follow_voice(about, *place))
        self._speaker.ready.recording = lambda: self._recording() or self._processing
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
                                   on_spoken=self._on_spoken, assistant=self._store, control=Control(
                                       self._memory, self._settings.get, self._apply_remote, self._post, lambda: self._loading_model),
                                   review_store=self._waiting.reviews)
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
        self._voice_asked = ""  # the voice the last reply was meant for, also when a backup spoke it
        self._speaker.on_voice = self._on_voice_used

        self._window = Window()
        self._wheel_guard = WheelGuard(self._window)
        self._loading_model = ""  # the speech model being loaded now
        # A setting that needs the model loaded again waits a moment for the next change, and for a recording to end.
        self._reload_timer = QTimer()
        self._reload_timer.setSingleShot(True)
        self._reload_timer.timeout.connect(self._reload_speech_model)
        self._build_window()
        self._memory.on_change = lambda: self._post(self._paint_memory)
        self._memory.start()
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
        self._add_tray_listening(menu)
        self._add_tray_talk(menu)
        menu.addAction("Stop the voice", self._stop_voice)
        menu.addAction("Open the assistant", self._assistant.open_full)
        menu.addAction("What waits for me", self._waiting.open_waiting)
        self._add_tray_sign(menu)
        self._add_tray_silent(menu)
        self._add_tray_avatar(menu)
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
        self._begin_listening()
        self._begin_talk_memory()
        self._waiting.start()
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

    def _on_voice_used(self, voice: str) -> None:
        """Another voice speaks now. Called from the speaker's thread."""
        self._voice_asked = self._speaker._asked
        self._services.set_in_use("voice", voice)

    def _paint_in_use(self) -> None:
        """A quiet line, only while a backup did the last piece of work instead of what the owner chose."""
        voice, chosen = self._services.in_use("voice"), self._settings.get("voice")
        speech = self._services.in_use("speech")
        parts = []
        if voice and voice != chosen and getattr(self, "_voice_asked", "") == chosen and voice in self._settings.get("voice_chain"):
            parts.append(f"the voice {voice}")
        if speech and self._dictation is not None and speech != self._dictation.model:
            parts.append(f"the speech model {speech}")
        self._in_use.setText(f"A backup is in use now: {' and '.join(parts)}" if parts else "")
        self._in_use.setVisible(bool(parts))

    def _on_service(self, key: str) -> None:
        """A service's status changed. The voice and dictation follow it: Groq on hold while its limit is used up."""
        if key == IN_USE:
            self._paint_in_use()
            return
        self._paint_service(key)
        self._paint_warnings()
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
            if name_ == "Home":  # the daily page
                column.addSpacing(6)
                column.addWidget(divider())
                column.addSpacing(6)
            elif name_ == "Models":  # Setup is needed once, so it is set apart at the bottom
                column.addStretch(1)
                column.addWidget(divider())
                column.addSpacing(6)
        self._nav.idClicked.connect(self._on_nav)

        self._views: dict[str, tuple[Segments, QStackedWidget]] = {}
        self._groups: dict[str, tuple[Folded, QScrollArea]] = {}  # the closed groups, by the name `_open_place` takes
        self._fallback_switches: list[SwitchRow] = []
        self._output_choices: list[OutputChoice] = []
        for page, builds in zip(TABS, ((self._page_home,), (self._page_talking,), (self._page_replies,),
                                       (self._page_models, self._page_voices), (self._page_setup,))):
            built = [build() for build in builds]
            self._pages.addWidget(self._with_tabs(page, built, self._card_line_row()) if len(built) > 1 else built[0])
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

        self._keyboard_focus = KeyboardFocus(self._qt, self._window)
        self._settings.on_change = self._setting_changed
        for work in dict.fromkeys(work for works in self._followers().values() for work in works):
            work()
        self._paint_memory()

        footer = label("Closing this window keeps the app running in the tray.", "footer")
        footer.setAlignment(Qt.AlignCenter)
        footer.setContentsMargins(16, 8, 16, 10)
        root.addWidget(footer)

    def _guard_wheel(self, control: QWidget) -> None:
        """The wheel changes a slider or a list only after a click on it (see WheelGuard)."""
        control.setFocusPolicy(Qt.StrongFocus)
        control.installEventFilter(self._wheel_guard)

    # ---- every place that shows a setting follows it ----

    def _followers(self) -> dict[str, tuple]:
        """What is drawn again when a setting changes, whoever changed it: this window, the tray, the assistant or a program."""
        microphone, sign, timing, window = self._value_microphone, self._value_sign, self._value_timing, self._value_reply_window
        backups, warnings = self._value_backups, self._paint_warnings
        return {
            **dict.fromkeys(("microphone", "mic_level", "keep_mic_level", "raise_mic_while_dictating"), (microphone,)),
            **dict.fromkeys(("show_indicator", "show_words", "sign_place", "sign_locked"), (sign,)),
            **dict.fromkeys(("start_sound", "catch_before_ms", "stop_delay_ms", "ignore_short", "short_seconds"), (timing,)),
            **dict.fromkeys(("caption_place", "caption_auto_close", "caption_seconds", "assistant_effects"), (window,)),
            "window_look": (self._sync_look,),
            **dict.fromkeys(("arabic_auto", "arabic_voice"), (self._value_arabic,)),
            **dict.fromkeys(("groq_fallback", "speech_chain", "voice_chain"), (self._paint_models, self._paint_voice_models)),
            **dict.fromkeys(("dictate_button", "request_button", "assistant_shortcut"), (self._sync_talk_buttons,)),
            **dict.fromkeys(("voice_output", "voice_muted"), (self._sync_output, warnings)),
            "voice": (self._sync_voice_choice, backups, warnings, self._paint_in_use),
            "speech_model": (self._sync_speech_choice, backups, warnings),
            "send_to": (self._value_programs,),
            "keep_last_sound": (self._value_problems,),
            **dict.fromkeys(("always_listening", "listen_word", "listen_in_calls", "listen_pause", "listen_level", "listen_only_me"), (self._apply_listening,)),
            **dict.fromkeys(("talk_memory", "talk_paused", "talk_seconds"), (self._apply_talk,)),
            "steady_signs": (self._paint_small_sign,),
            **dict.fromkeys(("review_look", "review_urgent", "away_sign", "away_say", "away_minutes"), (self._waiting.apply, self._value_away)),
        }

    def _setting_changed(self, key: str) -> None:
        for work in self._followers().get(key, ()):
            work()

    def _group(self, title: str, page: QScrollArea, column: QVBoxLayout, name: str = "") -> Folded:
        """A closed group on a page. `name` is what `_open_place` calls it, when two pages have one with the same title."""
        made = Folded("", title=title)
        column.addWidget(made)
        self._groups[name or title] = (made, page)
        return made

    def _value_away(self) -> None:
        get = self._settings.get
        if hasattr(self, "_tray_sign"):
            self._tray_sign.setChecked(bool(get("away_sign")))
        self._sign_row.switch.setChecked(bool(get("away_sign")))  # the owner can hide it on the sign itself too
        self._review_picker.show_look(get("review_look"))
        self._groups["While you were away"][0].set_value("  ·  ".join((
            "The round sign" if get("away_sign") else "No sign", "Says when a decision waits" if get("away_say") else "Silent",
            f"Away after {minutes_in_words(get('away_minutes'))}")))

    def _value_microphone(self) -> None:
        get = self._settings.get
        self._groups["Microphone"][0].set_value("  ·  ".join((
            get("microphone") or "Follows Windows", f"{get('mic_level')}%" + (", kept" if get("keep_mic_level") else ""),
            *(("100% while I record",) if get("raise_mic_while_dictating") else ()))))

    def _value_sign(self) -> None:
        get = self._settings.get
        self._groups["Sign on screen"][0].set_value("  ·  ".join((
            "On, with words" if get("show_words") else "On, without words", get("sign_place"),
            "Locked" if get("sign_locked") else "Can be dragged")) if get("show_indicator") else "Off")

    def _value_timing(self) -> None:
        get = self._settings.get
        before, after = (f"{get(key) / 1000:g} s" if get(key) else "nothing" for key in ("catch_before_ms", "stop_delay_ms"))
        self._groups["Starting and stopping"][0].set_value("  ·  ".join((
            "Beep" if get("start_sound") else "No beep", f"Keeps {before} before and {after} after",
            f"Ignores under {get('short_seconds'):g} s" if get("ignore_short") else "Ignores nothing")))

    def _value_reply_window(self) -> None:
        get = self._settings.get
        time_ = next((name for name, value in CAPTION_TIMES.items() if value == get("caption_seconds")), "Long enough to read it")
        self._groups["Reply window"][0].set_value("  ·  ".join((
            get("caption_place"), f"Closes by itself: {time_[:1].lower() + time_[1:]}" if get("caption_auto_close") else "Stays until I close it",
            "Moves" if get("assistant_effects") else "Stands still")))

    def _value_arabic(self) -> None:
        if "Arabic text" in self._groups:
            get = self._settings.get
            self._groups["Arabic text"][0].set_value(f"Read by {get('arabic_voice')}" if get("arabic_auto") else "Off: read by your voice")

    def _speech_backups(self) -> list[str]:
        """What really takes over when the chosen speech model fails."""
        chosen = self._dictation.model if self._dictation is not None else self._settings.get("speech_model")
        chain, there = list(self._settings.get("speech_chain")) or default_speech_chain(), chain_speech_models()
        return [name for name in chain if name != chosen and name in there]

    def _voice_backups(self) -> list[str]:
        there = chain_voices()
        return [voice for voice in self._settings.get("voice_chain") if voice != self._settings.get("voice") and voice in there]

    def _value_backups(self) -> None:
        on = bool(self._settings.get("groq_fallback"))
        for row in self._fallback_switches:
            row.switch.setChecked(on)  # comes back to the setting, which then has nothing to change
        speech, voices = [name.partition(" (")[0] for name in self._speech_backups()], [short_voice(name) for name in self._voice_backups()]
        for name, there, what in ((SPEECH_BACKUPS, speech, "a model"), (VOICE_BACKUPS, voices, "a voice")):
            if name in self._groups:
                self._groups[name][0].set_value("Off: only your choice is tried" if not on else ", then ".join(there) if there
                                                else f"Nothing takes over. Add {what}.", warning=on and not there)

    def _value_programs(self) -> None:
        to = self._settings.get("send_to").strip()
        self._groups["Other programs"][0].set_value(
            "Not working: see inside" if self._speak_error else
            f"Listening on this PC only, port {self._settings.get('speak_port')}" + ("  ·  Requests are also sent on" if to else ""),
            warning=bool(self._speak_error))

    def _value_problems(self) -> None:
        count = len(self._mic_changes)
        self._groups["Finding problems"][0].set_value("  ·  ".join((
            "Keeps the last recording" if self._settings.get("keep_last_sound") else "Keeps no recording",
            f"{count or 'No'} volume change{'' if count == 1 else 's'} by other programs")))

    def _sync_talk_buttons(self) -> None:
        dictate, ask = self._shortcut_name("dictate_button"), self._shortcut_name("request_button")
        self._quick.buttons.setText(f"Dictation: {dictate}   Assistant: {ask if self._settings.get('assistant_shortcut') else 'off'}")

    def _sync_output(self) -> None:
        output = self._settings.get("voice_output")
        for choice in self._output_choices:
            choice.show_output(output)
        self._muted_note.setVisible(bool(self._settings.get("voice_muted")) and output != SILENT)

    def _paint_warnings(self) -> None:
        """What stands in the way now, on the Home page. Each with a button that fixes it."""
        get, found = self._settings.get, []
        if get("voice_muted") and get("voice_output") != SILENT:
            found.append(("The voice is muted: replies are played without sound.", "Unmute", lambda: self._set_voice(True)))
        if self._speak_error:
            found.append((f"Other programs cannot connect to {APP_NAME}.", "Show", lambda: self._open_place("Setup", 0, "Other programs")))
        chosen = self._dictation.model if self._dictation is not None else get("speech_model")
        uses_groq = [key for key, used in ((GROQ_VOICE, is_groq_voice(get("voice")) and get("voice_output") != SILENT),
                                           (GROQ_SPEECH, chosen in groq.SPEECH_TO_TEXT_MODELS)) if used]
        if uses_groq and not groq.has_key():
            found.append(("Groq needs a key before it can work.", "Add the key", lambda: self._open_place("Setup")))
        for key in uses_groq:
            state = self._services.get(key)
            if state.state == "limited":
                until = f" until {time.strftime('%H:%M', time.localtime(state.until))}" if state.until else ""
                found.append((f"{SERVICE_NAMES[key]} is on hold{until}: its limit is used up.", "Check again", lambda key=key: self._check_services([key])))
        if self._dictation is not None and self._dictation.resting:
            backups = self._speech_backups() if get("groq_fallback") else []
            works = f"{backups[0].partition(' (')[0]} hears you for now." if backups else "Nothing hears you now."
            found.append((f"{chosen.partition(' (')[0]} could not be loaded: {self._dictation.resting.rstrip('.')}. {works}",
                          "Try again", self._dictation.load_again))
        if get("groq_fallback") and chosen in SPEECH_MODELS and not self._speech_backups():
            spare = [name for name in chain_speech_models() if name != chosen]
            if spare:
                # A local one that is light goes first: it works without internet and leaves the graphics card alone.
                spare.sort(key=lambda name: (name in groq.SPEECH_TO_TEXT_MODELS, SPEECH_MODELS[name].engine in ("whisper", "cohere")))
                found.append((f"If {chosen.partition(' (')[0]} fails, nothing takes over and your words are lost.",
                              f"Use {spare[0].partition(' (')[0]} then", lambda name=spare[0]: self._add_speech_backup(name)))
        if self._restarted:
            found.append((self._restarted, "OK", self._forget_restarted))
        self._warnings.show_all(found)

    # ---- after an end that was not Quit, see watcher.py ----

    _restarted = ""  # what the Home page says about it, until the owner has seen it

    def watch(self) -> None:
        """A small program waits for the end of this one and starts it again, unless the owner chose Quit."""
        def look() -> None:
            if problem := watcher.ensure(LOG_DIR):
                log.warning("the watcher could not be started, so Voice Hub will not start again by itself: %s", problem)
        threading.Thread(target=look, daemon=True).start()

    def say_restarted(self, how: str) -> None:
        self._restarted = f"{APP_NAME} {how} and started again by itself at {datetime.now():%H:%M}."
        self._assistant.show_reply(f"{self._restarted} If you were waiting for an answer, look under Messages.", {"task": APP_NAME}, True)
        self._paint_warnings()

    def _forget_restarted(self) -> None:
        self._restarted = ""
        self._paint_warnings()

    def _add_speech_backup(self, name: str) -> None:
        self._save_speech_chain([*(entry for entry in self._settings.get("speech_chain") if entry != name), name])

    def _save_speech_chain(self, chain: list[str]) -> None:
        self._settings.set("speech_chain", chain)
        self._speech_chain_editor.show_chain(chain)
        self._apply_fallback()
        log.info("speech backups: %s", " > ".join(chain))

    # ---- moving around ----

    def _open_tab(self, index: int) -> None:
        self._nav.button(index).setChecked(True)
        self._pages.setCurrentIndex(index)
        if TABS[index] == "Models":
            self._measure_card()

    def _on_nav(self, index: int) -> None:
        self._open_tab(index)
        if TABS[index] == "Models":
            self._show_model_list()  # the page starts at the list, not at the model opened last

    def _open_place(self, page: str, view: int = 0, group: str = "") -> None:
        """Opens a page of the window, one of the tabs on top of it, and one of the closed groups on it."""
        self._open_tab(TABS.index(page))
        if page in self._views:
            segments, stack = self._views[page]
            segments.choose(view)
            stack.setCurrentIndex(view)
            self._show_model_list()
        if group in self._groups:
            made, area = self._groups[group]
            made.set_open(True)
            keyboard = QApplication.focusWidget()
            if keyboard is not None and keyboard.property("keys"):  # who comes with the keyboard goes on there
                made.toggle.setFocus()

            def look() -> None:  # when the page knows how high it is now
                area.verticalScrollBar().setValue(max(0, made.mapTo(area.widget(), QPoint(0, 0)).y() - 8))

            QTimer.singleShot(0, area, look)

    def _with_tabs(self, page: str, built: list[QWidget], above: QWidget) -> QWidget:
        """One page with several topics: a line that counts for all, a row of tabs, one topic below it at a time."""
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(above)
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
        page, column = self._page(scroll=True)
        column.setSpacing(8)

        self._hero = HeroCard()
        hero = QVBoxLayout(self._hero)
        hero.setContentsMargins(16, 14, 16, 14)
        hero.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(8)
        self._dot = StatusDot()
        self._status = QLabel("Loading model...")
        self._status_badge = Badge("Mouse 5")
        top.addWidget(self._dot)
        top.addWidget(self._status)
        top.addWidget(self._status_badge)
        top.addStretch(1)
        self._button = button("Start dictation", "primary", "mic")
        self._button.setEnabled(False)
        self._button.clicked.connect(lambda: self._open_sound_settings() if self._no_microphone else self._toggle())
        top.addWidget(self._button)
        hero.addLayout(top)
        hero.addSpacing(6)
        self._hint = QLabel("Please wait a moment.")
        self._hint.setWordWrap(True)
        hero.addWidget(self._hint)
        self._in_use = label("", "quiet", wrap=True)
        self._in_use.setToolTip("Your choice could not be used, so the next one took over. See If it fails on the Models page.")
        hero.addWidget(self._in_use)
        self._wave = Waveform(self._level)
        self._wave_gap = QWidget()
        self._wave_gap.setFixedHeight(12)
        self._sweep = Sweep()
        hero.addWidget(self._wave_gap)
        hero.addWidget(self._wave)
        hero.addWidget(self._sweep)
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
            self._paint_service(key)
        services.addStretch(1)
        again = QPushButton("Check now")
        again.setObjectName("servicePill")
        again.setCursor(Qt.PointingHandCursor)
        again.setToolTip("Ask each online service once more whether it works.")
        again.clicked.connect(lambda: self._check_services(list(SERVICE_NAMES)))
        services.addWidget(again)
        self._paint_pill(again, None)
        hero.addLayout(services)
        column.addWidget(self._hero)

        self._warnings = Warnings()
        column.addWidget(self._warnings)

        quick = self._quick = QuickSettings(self._settings.get("voice_output"), self._avatar_on(), self._settings.get("window_look"))
        quick.look_picked.connect(self._set_look)
        self._output_choices.append(quick.output)
        quick.output.picked.connect(self._set_output)
        quick.avatar.toggled.connect(self._set_avatar)
        quick.voice.setEnabled(bool(self._speaker.available))
        quick.test.setEnabled(bool(self._speaker.available))
        quick.voice_picked.connect(self._choose_voice)
        quick.all_voices.connect(lambda: self._open_place("Models", 1))
        quick.test_wanted.connect(self._test_voice)
        quick.speech_picked.connect(self._on_speech_model)
        quick.buttons_wanted.connect(lambda: self._open_place("Talking"))
        quick.listening.toggled.connect(lambda on: self._settings.set("always_listening", on))
        quick.talk.toggled.connect(self._switch_talk)
        column.addWidget(quick)

        history = Card(radius=12, margins=(16, 12, 16, 12))
        history.body.addWidget(label("What you said", "strong"))
        history.body.addSpacing(8)
        self._history = QTextEdit()
        self._history.setReadOnly(True)
        self._history.setMinimumHeight(90)
        self._history.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Ignored)  # as high as the window leaves room for
        self._history.setAccessibleName("What you said")
        self._history.setPlaceholderText("Your dictated sentences will appear here.")
        history.body.addWidget(self._history, 1)
        column.addWidget(history, 1)

        self._paint_home("loading")
        return page

    def _voices_used(self) -> list[tuple[str, str]]:
        """For the Home page: the voice last used in each voice model, and the one in use."""
        last = self._settings.get("voice_by_source")
        voices = [join_voice(source, last[source]) for source in voice_sources() if last.get(source) in voices_of(source)]
        if self._speaker.voice not in voices:
            voices.insert(0, self._speaker.voice)
        return [(voice, voice + ("  (online)" if is_groq_voice(voice) else "")) for voice in voices]

    def _sync_voice_choice(self) -> None:
        """Shows the voice in use on the Home page and the Models page, whoever chose it."""
        self._quick.show_voices(self._voices_used(), self._speaker.voice)
        if not self._speaker.available:
            return
        source, name = split_voice(self._speaker.voice)
        if source != self._source_list.current() or not self._voice_menu.count():
            self._source_list.set_current(source)
            self._voice_menu.clear()
            self._voice_menu.addItems(voices_of(source))
            self._your_voice.set_title(f"Your voice  ·  {source}")
            self._source_note.setText(SOURCE_NOTES.get(source, ""))
            self._show_source_cost(source)
        self._voice_menu.setCurrentText(name)
        self._paint_voice_models()

    def _sync_speech_choice(self) -> None:
        now = self._dictation.model if self._dictation is not None else self._settings.get("speech_model")
        self._quick.show_speech([(name, shown_name(name)) for name in speech_models()], now, self._loading_model)

    def _cards(self, column: QVBoxLayout):
        """Two helpers for a settings page: `card(title)` adds a card, `switch(...)` adds an on/off row to it.

        `into` is a card, or a `Folded` group.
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
        page, column = self._page("What happens when you speak. Press a talk button, speak, and press it again.", scroll=True)
        card, switch = self._cards(column)
        talk = card("Talk buttons and Escape")
        self._shortcut_values: dict[str, QLabel] = {}
        self._shortcut_buttons: dict[str, QPushButton] = {}
        self._shortcut_notes: dict[str, QLabel] = {}  # says what to press, and what came of it
        talk_row = self._shortcut_row(*SHORTCUT_ROWS[2])  # it has its place in the card "Talk memory"
        for key, title, note in SHORTCUT_ROWS[:2]:
            talk.body.addWidget(self._shortcut_row(key, title, note))
            talk.body.addWidget(divider())
        switch(talk, "assistant_shortcut", "Use the assistant button",
               "Off: that button or key works as usual in other programs", first=True)
        switch(talk, "escape_cancels", "Escape cancels my recording", "Nothing is typed, copied or sent")
        switch(talk, "escape_stops_voice", "Escape stops the voice", "And closes the reply. Other programs do not see that Escape")

        listen = self._listening_card = ListeningCard(*(self._settings.get(key) for key in (
            "always_listening", "listen_word", "listen_in_calls", "listen_pause", "listen_level", "listen_only_me", "listen_cue")))
        listen.coach.teach_wanted.connect(self._teach_word)
        listen.coach.test_wanted.connect(self._test_word)
        listen.coach.forget_wanted.connect(self._forget_voice)
        listen.coach.stop_wanted.connect(lambda: self._teaching.stop())
        listen.coach.again_wanted.connect(lambda: self._teaching.again())
        listen.coach.level_picked.connect(lambda level: self._settings.set("listen_level", level))
        listen.coach.strictness.cases = lambda: self._wakes.cases(strictness.meant)
        listen.switched.connect(lambda on: self._settings.set("always_listening", on))
        listen.calls_switched.connect(lambda on: self._settings.set("listen_in_calls", on))
        listen.only_me_switched.connect(lambda on: self._settings.set("listen_only_me", on))
        listen.pause_moved.connect(lambda seconds: self._settings.set("listen_pause", seconds))
        listen.cue_picked.connect(self._pick_cue)
        listen.word_wanted.connect(self._save_word)
        column.addWidget(listen)
        self._fill_wakes(self._group(WAKES, page, column))
        kept = self._talk_card = TalkCard(bool(self._settings.get("talk_memory")), self._settings.get("talk_seconds"), talk_row)
        kept.switched.connect(self._switch_talk)
        kept.pause_switched.connect(lambda paused: self._settings.set("talk_paused", paused))
        kept.length_picked.connect(lambda seconds: self._settings.set("talk_seconds", seconds))
        column.addWidget(kept)

        daily = card("While I talk")
        switch(daily, "type_live", "Type while I speak", "Off: everything is typed once, when you stop", first=True)
        switch(daily, "pause_media", "Pause music and videos", "They continue when you stop")
        switch(daily, "mute_sound", "Mute all other sound", "Calls, games, and notifications")

        self._fill_microphone(self._group("Microphone", page, column), switch)
        self._fill_words(self._group("Words to expect", page, column), switch)
        self._fill_sign(self._group("Sign on screen", page, column), switch)

        rare = self._group("Starting and stopping", page, column)
        switch(rare, "start_sound", "Beep when recording starts", "A short high tone once the microphone is open", first=True)
        rare.inside.addWidget(divider())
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
        column.addStretch(1)
        return page

    def _fill_wakes(self, into: Folded) -> None:
        panel = self._wake_panel = wake_page.WakePanel(
            self._wakes, lambda: self._settings.get("listen_word"), lambda record: bool(self._wakes.held(record)),
            bool(self._settings.get("listen_clips")))
        panel.marked.connect(self._mark_wake)
        panel.send_wanted.connect(self._send_kept_back)
        panel.hear_wanted.connect(self._hear_clip)
        panel.clips_switched.connect(self._switch_clips)
        panel.forget_wanted.connect(self._forget_wakes)
        into.inside.addWidget(panel)
        into.set_value(wake_page.in_short(self._wakes.day()))

    def _switch_clips(self, on: bool) -> None:
        self._settings.set("listen_clips", on)
        self._wakes.keep_clips = on
        if not on:
            self._wakes.forget_clips()

    def _shortcut_row(self, key: str, title: str, note: str) -> QWidget:
        """What a button or key does, which one it is, and the button that changes it."""
        whole = QWidget()
        column = QVBoxLayout(whole)
        column.setContentsMargins(0, 5, 0, 5)
        row = QHBoxLayout()
        row.setSpacing(12)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(label(title, "strong"))
        texts.addWidget(label(note, "quiet", wrap=True))
        row.addLayout(texts, 1)
        value = label(self._shortcut_name(key), "value")
        row.addWidget(value)
        record = button("Change", "secondary")
        record.setMinimumWidth(130)
        record.setAccessibleName(f"Change the button for: {title}")
        record.setToolTip(SHORTCUT_HELP)
        record.clicked.connect(lambda _=False: self._record_shortcut(key))
        row.addWidget(record)
        column.addLayout(row)
        came = label("", "quiet", wrap=True)
        came.hide()
        column.addWidget(came)
        self._shortcut_values[key], self._shortcut_buttons[key], self._shortcut_notes[key] = value, record, came
        return whole

    def _shortcut_name(self, key: str) -> str:
        return shortcuts.describe(self._settings.get(key))

    def _shortcuts_in_words(self) -> dict:
        """For GET /settings/shortcuts. Called from the speak server's thread; only reads settings."""
        return {"dictate": self._shortcut_name("dictate_button"), "assistant": self._shortcut_name("request_button"),
                "assistant_enabled": bool(self._settings.get("assistant_shortcut")),
                "talk": self._shortcut_name("talk_button"), "talk_enabled": bool(self._settings.get("talk_memory"))}

    def _record_shortcut(self, key: str) -> None:
        """Record button: the next mouse button or key becomes this shortcut. Pressing it again cancels."""
        if self._capture == key:
            self._captured(key, None)
            return
        self._capture = key
        for other, record in self._shortcut_buttons.items():
            record.setText("Press it now..." if other == key else "Change")
            record.clearFocus()  # Space or Enter must reach the recording, not press the button again
        for other, came in self._shortcut_notes.items():
            came.setVisible(other == key)
        self._shortcut_notes[key].setText(f"Press the button or key now. Escape cancels. {SHORTCUT_HELP}")

        def give_up() -> None:
            if self._capture == key:
                self._captured(key, None)

        QTimer.singleShot(15000, self._courier, give_up)

    def _captured(self, key: str, picked: dict | None) -> None:
        """A shortcut was recorded (or not: None). Saves it unless another shortcut has it already."""
        self._capture = None
        for record in self._shortcut_buttons.values():
            record.setText("Change")
        taken = next((title for name, title, _ in SHORTCUT_ROWS if name != key and shortcuts.same(picked, self._settings.get(name))), "") if picked else ""
        if picked is None:
            message = "Nothing changed."
        elif not shortcuts.valid(picked):
            message = "That cannot be a shortcut. Choose another key or button."
        elif taken:
            message = f"{shortcuts.describe(picked)} is already the button for \"{taken}\". Nothing changed."
        else:
            self._settings.set(key, picked)
            log.info("shortcut %s is now %s", key, shortcuts.describe(picked))
            message = f"Saved: {shortcuts.describe(picked)}."
            if "key" in picked and not picked.get("mods") and (0x30 <= picked["key"] <= 0x5A or picked["key"] == 0x20):
                message += f" Note: that key no longer types anywhere while {APP_NAME} runs."
        self._shortcut_values[key].setText(self._shortcut_name(key))
        self._shortcut_notes[key].setText(message)
        self._shortcut_notes[key].show()
        self._refresh()

    def _page_models(self) -> QWidget:
        """Speech to text: the list of models, or the settings of one of them in its place."""
        page, column = self._page("The model that turns your speech into text. Groq models work online, the others on this PC.", scroll=True)
        card, switch = self._cards(column)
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
        fails = self._group("If it fails", page, column, SPEECH_BACKUPS)
        self._fill_backups(fails, switch, "The model you chose comes first, then this list from the top.")
        self._speech_chain_editor = ChainEditor(chain_speech_models(), list(self._settings.get("speech_chain")) or default_speech_chain(),
                                                self._save_speech_chain)
        fails.inside.addWidget(self._speech_chain_editor)
        fails.inside.addSpacing(6)
        column.addStretch(1)

        detail, inner = self._page(scroll=True)
        self._model_settings = ModelSettings(
            self._model_list.current(), lambda: self._settings.get("speech_options"),
            self._on_speech_options, self._speech_model_state, self._guard_wheel, self._speech_model_card)
        self._model_settings.back.connect(self._back_to_list)
        inner.addWidget(self._model_settings)
        inner.addStretch(1)

        self._models_stack = QStackedWidget()
        self._models_stack.addWidget(page)
        self._models_stack.addWidget(detail)
        return self._models_stack

    def _fill_backups(self, into: Folded, switch, order: str) -> None:
        """The top of both groups "If it fails": the one switch for speech and voice, and what the list means."""
        row = switch(into, "groq_fallback", "Go on with the next in the list",
                     "Off: only your choice is tried. One switch for speech to text and for the voice", first=True)
        row.toggled.connect(lambda _on: self._apply_fallback())
        self._fallback_switches.append(row)
        into.inside.addWidget(divider())
        into.inside.addSpacing(6)
        into.inside.addWidget(label(order, "quiet", wrap=True))
        into.inside.addSpacing(8)

    # ---- where a model runs, and how long it stays ready ----

    def _on_this_pc(self, key: str) -> OnThisPc | None:
        """The card for one local model, the same for one that listens and one that speaks."""
        if key not in self._memory.keys:
            return None
        made = OnThisPc(self._memory.describe(key))
        made.place_picked.connect(lambda place: self._set_runs_on({key: place}))
        made.time_picked.connect(lambda time_: self._set_keep_loaded({key: time_}))
        made.load_wanted.connect(lambda: self._load_now(key))
        made.unload_wanted.connect(lambda: self._unload_now(key))
        return made

    def _speech_model_card(self, key: str) -> QWidget | None:
        """The first card in the settings of a speech model."""
        if not key.startswith("groq-"):
            return self._on_this_pc(key)
        made = Card("On Groq's servers", radius=12, margins=(16, 12, 16, 8))
        row = SwitchRow("Send the whole recording at the end", "One request per recording uses less of your Groq allowance. Off: each sentence "
                        "is sent when you pause. Counts for both Groq models", bool(self._settings.get("groq_at_end")), below=True)

        def on_end(on: bool) -> None:
            self._settings.set("groq_at_end", on)
            self._apply_fallback()

        row.toggled.connect(on_end)
        made.body.addWidget(row)
        made.body.addWidget(divider())
        made.body.addWidget(self._link("Your Groq key is under Setup", "Setup"))
        return made

    def _link(self, text: str, page: str, view: int = 0, group: str = "") -> QPushButton:
        """A quiet way to a setting that lives on another page."""
        made = button(text + "  ›", "link")
        made.setAccessibleName(text)
        made.clicked.connect(lambda: self._open_place(page, view, group))
        made.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        return made

    def _card_line_row(self) -> QWidget:
        """Above both tabs of the Models page: the memory of the graphics card, which all models share."""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(15, 0, 15, 0)
        self._card_line = label("Graphics card: looking...", "quiet", wrap=True)
        self._card_line.setToolTip("When there is no room on the graphics card, a model runs in its other place if it has one, "
                                   "and its line in the list says so. Groq models use nothing here.")
        row.addWidget(self._card_line)
        return holder

    def _set_runs_on(self, places: dict[str, str]) -> None:
        """New places for some models. A loaded one moves at once, or when it has finished."""
        self._settings.set("runs_on", model_memory.clean_places({**self._memory.places, **places}))
        self._memory.set_places(self._settings.get("runs_on"))
        self._paint_memory()

    def _register_speech_models(self) -> None:
        for name in speech_models():
            key = SPEECH_MODELS[name].key
            if key in model_memory.MODELS:
                self._memory.register(key, model_memory.Holder(
                    lambda name=name: self._load_beside(name),
                    lambda name=name: self._dictation is not None and self._dictation.unload(name),
                    lambda name=name: self._dictation is not None and self._dictation.in_memory(name)))

    def _load_beside(self, name: str) -> bool:
        """On the memory's thread. False: dictation is not ready yet, or changing its model."""
        if self._dictation is None or self._loading_model:
            return False
        self._dictation.load(name)
        return True

    def _chosen_models(self) -> set[str]:
        chosen = self._speaker.chosen_engines()
        if self._dictation is not None:
            chosen.add(SPEECH_MODELS[self._dictation.model].key)
        return chosen

    def _set_keep_loaded(self, times: dict[str, str]) -> None:
        """New times for some models. It counts at once."""
        self._settings.set("keep_loaded", model_memory.clean({**self._memory.choices, **times}))
        self._memory.set_choices(self._settings.get("keep_loaded"))
        self._paint_memory()

    def _load_now(self, key: str) -> None:
        if key == "omnivoice":
            self._speaker.try_omnivoice()
        self._memory.load(key)

    def _unload_now(self, key: str) -> None:
        # Ending a helper program can take a moment, so not on the window's thread.
        def work() -> None:
            if not self._memory.unload(key):
                self._memory.changed()

        threading.Thread(target=work, daemon=True).start()

    def _paint_memory(self) -> None:
        """How every local model is now: in both lists, and in the settings that are open."""
        models = {about["model"]: about for about in self._memory.describe_all()}
        lines = {key: state_line(about) for key, about in models.items()}
        self._model_list.show_states({name: lines[about.key] for name, about in SPEECH_MODELS.items() if about.key in lines})
        for card in (self._model_settings.place_card, self._voice_settings.place_card if self._voice_settings is not None else None):
            if isinstance(card, OnThisPc):
                card.paint(models[card.key])
        self._paint_voice_models()
        self._measure_card()

    def _paint_voice_models(self) -> None:
        if self._source_list is None:
            return
        about = {about["model"]: about for about in self._memory.describe_all()}
        states, badges = {}, {}
        backups = [split_voice(voice)[0] for voice in self._voice_backups()] if self._settings.get("groq_fallback") else []
        for index, source in reversed(list(enumerate(backups, 1))):
            badges[source] = (f"Backup {index}", None)
        for source in self._source_list.rows:
            model = about.get(SOURCE_KEYS.get(source, ""))
            if model is not None:
                states[source] = state_line(model)
                if model["state"] == model_memory.LOADING:
                    badges[source] = ("Loading...", "checking")
            else:
                states[source] = ("Online  ·  no memory here" if source in groq.VOICE_MODELS else "Part of Windows  ·  processor", False)
        chosen = self._source_list.current()
        if badges.get(chosen, ("",))[0] != "Loading...":
            badges[chosen] = ("In use", "ok")
        self._source_list.paint(badges)
        self._source_list.show_states(states)

    def _measure_card(self) -> None:
        if not self._window.isVisible():
            return

        def measure() -> None:
            card = model_memory.graphics_card()  # can take a moment
            loaded = [about for about in self._memory.describe_all() if about["state"] == model_memory.LOADED]
            on_card = sum(about["runs_on"] == CARD for about in loaded)

            def show() -> None:
                if card is None:
                    self._card_line.setText("Graphics card: none that the models can use. They run on the processor.")
                    return
                warning = self._memory.too_much(card[1])
                self._card_line.setText(f"Graphics card: {card[0]}  ·  {card[2] / 1024:.1f} of {card[1] / 1024:.1f} GB free  ·  "
                                        f"{len(loaded)} model{'' if len(loaded) == 1 else 's'} loaded, {on_card or 'none'} on the card"
                                        + (f"\n{warning}" if warning else ""))
                self._card_line.setStyleSheet(f"color: {TONES['warning'][3]}; font-size: 12px;" if warning else "")

            self._post(show)

        threading.Thread(target=measure, daemon=True).start()

    # ---- settings changed by a program ----

    def _apply_remote(self, changes: dict) -> None:
        """Checked changes from the local API, made the way the window's own controls make them."""
        model = changes.get("speech_model")
        if model is not None and (self._dictation is None or model != self._dictation.model or self._loading_model):
            if self._dictation is None or self._loading_model:
                raise Refused("A speech model is still loading. Try again in a moment.", 409)
            if self._recording() or self._processing:
                raise Refused("The owner is dictating. The speech model can be changed after that.", 409)
        else:
            model = None
        if "voice" in changes:
            self._choose_voice(changes["voice"])
        if "voice_speed" in changes:
            if self._speed_row is not None:
                self._speed_row.slider.setValue(changes["voice_speed"] // SPEEDS["step"])
            self._on_speed(changes["voice_speed"] // SPEEDS["step"])
        if "keep_loaded" in changes:
            self._set_keep_loaded(changes["keep_loaded"])
        if "runs_on" in changes:
            self._set_runs_on(changes["runs_on"])
        if model is not None:
            self._on_speech_model(model)
        log.info("a program changed the settings: %s", changes)

    def _choose_voice(self, voice: str) -> None:
        """Uses a voice, whoever chose it. Every place that shows the voice follows the setting."""
        source, name = split_voice(voice)
        self._speaker.voice = voice
        self._settings.set("voice_by_source", {**self._settings.get("voice_by_source"), source: name})
        self._settings.set("voice", voice)
        self._speaker.try_omnivoice()
        self._speaker.warm_up()  # load that model now, not at the first reply

    # ---- the settings of each speech model ----

    def _open_model_settings(self, name: str) -> None:
        """The settings of one speech model, in the place of the list."""
        self._model_settings.show_model(name)
        self._open_place("Models", 0)
        self._models_stack.setCurrentIndex(1)
        self._models_stack.currentWidget().verticalScrollBar().setValue(0)

    def _show_model_list(self) -> None:
        """Both tabs of the Models page start at their list."""
        self._model_settings.flush()
        self._models_stack.setCurrentIndex(0)
        self._voices_stack.setCurrentIndex(0)

    def _back_to_list(self) -> None:
        """Back from the settings of a model: the list is where it was, and the keyboard is on the same model."""
        voices = self._views["Models"][1].currentIndex() == 1
        by_keyboard = bool((self._voice_settings if voices else self._model_settings).back_button.property("keys"))
        self._show_model_list()
        if by_keyboard:
            (self._source_list.settings_buttons[self._voice_settings.source] if voices
             else self._model_list.settings_buttons[self._model_settings.model]).setFocus()

    def _paint_models(self) -> None:
        """How each speech model is used now: in the list, and above its settings."""
        self._model_settings.refresh()
        badges: dict[str, tuple[str, str | None]] = {}
        if self._settings.get("groq_fallback"):
            chosen = self._model_list.current()
            chain = [name for name in list(self._settings.get("speech_chain")) or default_speech_chain() if name != chosen]
            badges = {name: (f"Backup {index}", None) for index, name in enumerate(chain, 1)}
        if self._dictation is not None:
            badges[self._dictation.model] = ("In use", "ok")
        if self._loading_model:
            badges[self._loading_model] = ("Loading...", "checking")
        self._model_list.paint(badges, self._settings.get("speech_options"))
        self._sync_speech_choice()
        self._value_backups()
        self._paint_warnings()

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
            return "This model is one of your backups. It uses these settings when it steps in.", "checking"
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
                                     lambda name: self._services.set_in_use("speech", name),
                                     lambda: self._post(self._paint_warnings))
            self._apply_speech_options()
            self._post(self._paint_in_use)

    def _fill_words(self, into: Folded, switch) -> None:
        into.inside.addWidget(label("Names and terms the speech model should expect: companies, products, projects, people. "
                                    "The assistant adds to this list too.", "quiet", wrap=True))
        into.inside.addSpacing(8)
        self._words_list = WordsList(lambda: self._store.words)
        self._words_list.added.connect(lambda word: self._store.change_word(word, "add_word"))
        self._words_list.removed.connect(lambda word: self._store.change_word(word, "remove_word"))
        into.inside.addWidget(self._words_list)
        use = switch(into, "assistant_words", "Use these words when I speak",
                     "They go to the speech model with each recording; a Groq model runs online. The extra words in the settings "
                     "of a model come first")
        use.toggled.connect(lambda _on: self._apply_words())
        self._show_words_used()

    # ---- the assistant window ----

    def _connect_assistant(self) -> None:
        """What the assistant window does in the app, and its settings."""
        window = self._assistant
        window.on_send = lambda text: self._on_finished(text, False, from_chat=True)
        window.on_answer = lambda question, choice, details="": self._answer(question, choice, details)
        window.on_open_task = lambda task: self._tell_program("open", task=task)
        window.talk_button = lambda: self._shortcut_name("request_button")
        window.on_voice = self._set_voice
        window.on_quiet = self._on_chat_quiet
        window.on_avatar = self._set_avatar
        window.on_moved = self._on_view_dropped
        window.on_full_moved = lambda place: self._settings.set("assistant_full", place)
        window.on_showing = lambda on: setattr(self, "_reply_open", on)
        window.voice_busy = self._voice_coming
        self._read_reply_time()
        window.seconds = self._settings.get("caption_seconds")
        window.auto_close = bool(self._settings.get("caption_auto_close"))
        window.set_place(self._settings.get("caption_place"), (self._settings.get("caption_x"), self._settings.get("caption_y")))
        window.set_look(self._settings.get("window_look"))
        window.set_effects(bool(self._settings.get("assistant_effects")))
        window.full.put(self._settings.get("assistant_full"))
        self._load_character()
        self._sync_avatar()

    def _voice_coming(self) -> bool:
        """A reply is heard, being made, or waits in the queue. Voice off and text only are no voice to wait for."""
        return self._speaker.coming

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

    def _answer(self, question: str, choice: str, details: str) -> bool:
        self._waiting.spoke()
        return self._tell_program("answer", question=question, choice=choice, **({"details": details} if details else {}))

    def _on_store(self, what: str) -> None:
        if what == "words":
            self._apply_words()
        else:
            self._assistant.changed(what)
            self._waiting.board_changed()

    def _on_spoken(self, text: str, about: dict) -> None:
        """A program had a text spoken. Called from the server's thread; the store takes calls from any thread."""
        self._store.add_message("manager", text, task=about.get("task", ""), message_id=about.get("message_id", ""))

    def _on_view_dropped(self, x: int, y: int) -> None:
        self._settings.set("caption_x", x)
        self._settings.set("caption_y", y)
        self._settings.set("caption_place", VIEW_DROPPED)
        self._place_menu.setCurrentText(VIEW_DROPPED)

    def _set_look(self, look: str) -> None:
        """How much of the screen the reply window covers. At once, from the Home and the Replies page."""
        self._settings.set("window_look", look)
        self._assistant.set_look(look)

    def _sync_look(self) -> None:
        look = self._settings.get("window_look")
        self._quick.show_look(look)
        self._look_picker.show_look(look)

    def _load_character(self) -> None:
        """Reads the pictures in the background; a damaged character is no character."""
        name = characters.chosen(self._settings.get("assistant_character"))

        def show(made) -> None:
            if name == characters.chosen(self._settings.get("assistant_character")):  # not changed again meanwhile
                self._assistant.set_character(made)

        def read() -> None:
            made = characters.load(name)
            self._post(lambda: show(made))

        if name:
            threading.Thread(target=read, name="character", daemon=True).start()
        else:
            show(None)

    def _list_characters(self) -> None:
        """The characters whose folders are there now. With the avatar off, the one that comes back is shown."""
        menu, there = self._character_menu, characters.names()
        menu.blockSignals(True)
        menu.clear()
        for folder, shown in there.items():
            menu.addItem(shown, folder)
        now = characters.chosen(self._settings.get("assistant_character")) or characters.chosen(self._settings.get("assistant_character_before"))
        menu.setCurrentIndex(max(0, menu.findData(now)))
        menu.blockSignals(False)

    def _on_character(self, folder: str) -> None:
        """A folder, or `characters.NOBODY` for the voice wave. The one before is kept for the avatar switch."""
        before = self._settings.get("assistant_character")
        if folder == characters.NOBODY and before != characters.NOBODY:
            self._settings.set("assistant_character_before", before)
        self._settings.set("assistant_character", folder)
        self._load_character()
        self._sync_avatar()

    # ---- the avatar on and off ----
    # The switches on the Home and Replies pages, the one in the tray and the one in the full view all show the same
    # setting: `assistant_character` is "none" or a character.

    def _avatar_on(self) -> bool:
        return bool(characters.chosen(self._settings.get("assistant_character")))

    def _set_avatar(self, on: bool) -> None:
        if on != self._avatar_on():
            before = self._settings.get("assistant_character_before")
            back = before if before in characters.names() else characters.FIRST
            self._on_character(back if on else characters.NOBODY)
        self._sync_avatar()

    def _sync_avatar(self) -> None:
        on, possible = self._avatar_on(), bool(characters.names())
        self._assistant.set_avatar(on, possible)
        quick = getattr(self, "_quick", None)
        for shown in (getattr(self, "_tray_avatar", None), getattr(self, "_avatar_switch", None), quick.avatar if quick is not None else None):
            if shown is not None:
                shown.setChecked(on)  # comes back to `_set_avatar`, which then has nothing to change
                shown.setEnabled(possible)
        if hasattr(self, "_character_menu"):
            self._list_characters()
            self._character_menu.setEnabled(on)

    def _add_tray_avatar(self, menu: QMenu) -> None:
        self._tray_avatar = QAction("Show the avatar", menu)
        self._tray_avatar.setCheckable(True)
        self._tray_avatar.toggled.connect(self._set_avatar)
        menu.addAction(self._tray_avatar)
        self._sync_avatar()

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
        used, short = "used", name.partition(" (")[0]
        if not words:
            note = "The list is empty."
        elif about is None or not any(option.key == "words" for option in about.options):
            note = f"{len(words)} words. {short}, the speech model you use now, cannot be given words."
            used = f"{short} cannot use them"
        else:
            typed = str((self._settings.get("speech_options").get(about.key) or {}).get("words", ""))
            taken = {part.strip().casefold() for part in expected(typed, words, MOST_LETTERS, MOST_PIECES).split(",")}
            fit = sum(" ".join(entry["word"].replace(",", " ").split()).casefold() in taken for entry in words)
            note = (f"{len(words)} words." if fit == len(words) else
                    f"{len(words)} words. The speech model you use now takes only a short list: {fit} of them, from the top.")
            used = "all used" if fit == len(words) else f"{short} uses the first {fit}"
        self._words_list.fill(note)
        if words and not self._settings.get("assistant_words"):
            used = "not used"
        self._groups["Words to expect"][0].set_value(f"{len(words)} word{'' if len(words) == 1 else 's'}  ·  {used}" if words else "None yet")

    def _fill_sign(self, into: Folded, switch) -> None:
        switch(into, "show_indicator", "Show the sign", "Red while recording, amber while processing", first=True)
        switch(into, "show_words", "Show the words it hears", "A line of text next to the sign, while you speak")
        into.inside.addWidget(divider())
        place = ChoiceRow("Place", PLACES, self._settings.get("sign_place"),
                          "You can also drag the sign with the mouse. It stays where you drop it.")
        self._sign_place = place.menu
        place.picked.connect(self._on_sign_place)
        into.inside.addWidget(place)
        switch(into, "sign_locked", "Lock the sign in place", "It cannot be dragged, and mouse clicks pass through it")
        switch(into, "steady_signs", "Keep the small signs on the screen", "Green: it listens for your word. Violet: it keeps the talk")

    def _page_voices(self) -> QWidget:
        """Text to speech: your voice, and the list of voice models, or the settings of one of them in its place."""
        page, column = self._page("The voice that reads text out loud, for you and for other programs.", scroll=True)
        card, switch = self._cards(column)
        self._voices_stack = QStackedWidget()
        self._voices_stack.addWidget(page)
        self._source_list: ModelList | None = None
        self._voice_settings: VoiceModelSettings | None = None
        self._speed_row: SliderRow | None = None
        if not self._speaker.available:
            card("Your voice").body.addWidget(label("No voice is installed.", "quiet"))
            column.addStretch(1)
            return self._voices_stack

        first = self._your_voice = card("Your voice")
        voices = ChoiceRow("Voice", [], "")
        self._voice_menu = voices.menu
        voices.picked.connect(self._on_voice)
        first.body.addWidget(voices)
        first.body.addSpacing(4)
        line = QHBoxLayout()
        line.setSpacing(8)
        self._source_note = label("", "quiet", wrap=True)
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
        self._source_cost.hide()  # only what is worth a warning; the settings of the model always say the cost
        first.body.addWidget(self._source_cost)
        first.body.addSpacing(4)
        first.body.addWidget(divider())
        speed = SliderRow("Speed", "", 14, 30, round(self._settings.get("voice_speed") / 5), lambda step: f"{step * 5}%")
        speed.moved.connect(self._on_speed)
        self._speed_row = speed
        first.body.addWidget(speed)
        first.body.addWidget(divider())
        loud = SliderRow("Loudness", "", 4, 40, round(self._settings.get("voice_loudness") / 25), loudness_in_words, ends=("100%", "1000%"))

        def on_loud(step: int) -> None:
            self._settings.set("voice_loudness", step * 25)
            self._speaker.loudness = step * 25 / 100  # heard at once, also in the middle of a sentence

        loud.moved.connect(on_loud)
        first.body.addWidget(loud)

        arabic = [voice for voice in chain_voices() if reads_arabic(voice)]
        if arabic:
            other = self._group("Arabic text", page, column)
            auto = SwitchRow("Read Arabic text with an Arabic voice",
                             "Your chosen voice still reads everything else. English voices cannot read Arabic",
                             bool(self._settings.get("arabic_auto")), below=True)
            other.inside.addWidget(auto)
            wanted = self._settings.get("arabic_voice")
            which = ChoiceRow("Arabic voice", arabic, wanted if wanted in arabic else arabic[0])
            which.setEnabled(auto.switch.isChecked())
            other.inside.addWidget(which)

            def on_arabic(on: bool) -> None:
                which.setEnabled(on)
                self._settings.set("arabic_auto", on)
                self._settings.set("arabic_voice", which.menu.currentText())
                self._apply_arabic()
                self._speaker.warm_up_arabic()

            auto.toggled.connect(on_arabic)
            which.picked.connect(lambda _name: on_arabic(auto.switch.isChecked()))

        fails = self._group("If it fails", page, column, VOICE_BACKUPS)
        self._fill_backups(fails, switch, "The voice a reply asks for comes first, then this list from the top. "
                                          "Keep them all male or all female, so a backup sounds alike.")

        def save_voices(chain: list[str]) -> None:
            self._settings.set("voice_chain", chain)
            self._apply_fallback()
            log.info("voice backups: %s", " > ".join(chain))

        self._voice_chain_editor = ChainEditor(chain_voices(), list(self._settings.get("voice_chain")), save_voices)
        fails.inside.addWidget(self._voice_chain_editor)
        fails.inside.addSpacing(6)

        self._source_list = ModelList(voice_sources(), "", about=lambda source: (source, SOURCE_NOTES.get(source, "").partition(". ")[0].rstrip(".")),
                                      nothing="No voice is installed.")
        self._source_list.picked.connect(self._on_source)
        self._source_list.settings_wanted.connect(self._open_voice_settings)
        card("Voice models").body.addWidget(self._source_list)
        column.addWidget(label("Choosing a model goes back to the voice you last used in it.", "quiet", wrap=True))
        column.addStretch(1)

        detail, inner = self._page(scroll=True)
        self._voice_settings = VoiceModelSettings(lambda source: SOURCE_NOTES.get(source, ""), self._voice_model_card, self._guard_wheel)
        self._voice_settings.back.connect(self._back_to_list)
        inner.addWidget(self._voice_settings)
        inner.addStretch(1)
        self._voices_stack.addWidget(detail)
        return self._voices_stack

    def _voice_model_card(self, source: str) -> QWidget | None:
        """The settings of one voice model."""
        if source in SOURCE_KEYS:
            return self._on_this_pc(SOURCE_KEYS[source])
        if source not in groq.VOICE_MODELS:
            return None
        made = Card("On Groq's servers", radius=12, margins=(16, 12, 16, 8))
        made.body.addWidget(self._link("Your Groq key is under Setup", "Setup"))
        return made

    def _open_voice_settings(self, source: str) -> None:
        """The settings of one voice model, in the place of the list. The voice stays as it is."""
        self._voice_settings.show_model(source)
        self._open_place("Models", 1)
        self._voices_stack.setCurrentIndex(1)
        self._voices_stack.currentWidget().verticalScrollBar().setValue(0)
        self._show_source_cost(source)

    def _page_replies(self) -> QWidget:
        page, column = self._page("What happens when it answers: spoken, as text on the screen, or both.", scroll=True)
        card, switch = self._cards(column)
        output = card("How a reply reaches me")
        replies = OutputChoice(self._settings.get("voice_output"))
        self._output_choices.append(replies)
        replies.picked.connect(self._set_output)
        output.body.addWidget(replies)
        output.body.addSpacing(6)
        output.body.addWidget(label("In a meeting, choose Text only: no sound is made. Also in the tray menu and in the assistant window.", "quiet", wrap=True))
        self._muted_note = QWidget()
        muted = QHBoxLayout(self._muted_note)
        muted.setContentsMargins(0, 6, 0, 0)
        banner = Banner()
        banner.set("The voice is muted: replies are played without sound, and can be heard again at once.", "warning")
        unmute = button("Unmute", "secondary")
        unmute.clicked.connect(lambda: self._set_voice(True))
        banner.add_button(unmute)
        muted.addWidget(banner)
        output.body.addWidget(self._muted_note)
        links = QHBoxLayout()
        links.setSpacing(12)
        links.addWidget(self._link("Choose the voice", "Models", 1))
        links.addWidget(self._link("Stop it with Escape", "Talking"))
        links.addStretch(1)
        output.body.addLayout(links)

        size = card("How much of the screen the reply window covers")
        self._look_picker = LookPicker(self._settings.get("window_look"))
        self._look_picker.picked.connect(self._set_look)
        size.body.addWidget(self._look_picker)
        size.body.addWidget(label("In all of them a question opens by itself, with all its buttons. When no voice reads it, the whole text is shown. "
                                  "The avatar is only in Now, and in the large window with all messages.", "quiet", wrap=True))

        answers = card("When something needs your answer")
        self._review_picker = review_look_picker(self._settings.get("review_look"))
        self._review_picker.picked.connect(lambda name: self._settings.set("review_look", name))
        answers.body.addWidget(self._review_picker)
        answers.body.addWidget(label("Programs can ask several questions at once here, or show a list, a report or a plan. The answers stay when you change the look.", "quiet", wrap=True))
        switch(answers, "review_urgent", "Open by itself when an answer is needed now",
               "It never takes the keyboard, and waits for the end of a game or a call. Off: only the round sign")
        opens = QHBoxLayout()
        now = button("Open what waits for me  ›", "link")
        now.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        now.clicked.connect(lambda _on=False: self._waiting.open_waiting())
        opens.addWidget(now)
        opens.addStretch(1)
        answers.body.addLayout(opens)

        look = card("Avatar")
        avatar = SwitchRow("Show the avatar", "Off: a voice wave takes its place, for meetings and work. Its colour still shows the mood",
                           self._avatar_on(), below=True)
        avatar.toggled.connect(self._set_avatar)
        self._avatar_switch = avatar.switch
        look.body.addWidget(avatar)
        look.body.addWidget(divider())
        who = ChoiceRow("Character", [], "", "The picture in the assistant window. Each folder in assets/characters is one.")
        self._character_menu = who.menu
        self._character_menu.opening.connect(self._list_characters)
        who.picked.connect(lambda _name: self._on_character(self._character_menu.currentData()))
        look.body.addWidget(who)
        self._sync_avatar()

        talk = card("While the voice talks")
        lower = switch(talk, "lower_others", "Turn other programs down", "Games, music, videos and calls get quieter, then come back", first=True)
        lower.toggled.connect(lambda on: None if on else self._duck.end())
        others = SliderRow("How loud they stay", "", 0, 20, round(self._settings.get("others_volume") / 5), others_in_words, ends=("0%", "100%"))

        def on_others(step: int) -> None:
            self._settings.set("others_volume", step * 5)
            self._duck.adjust(step * 5)  # heard at once when the voice is talking

        others.moved.connect(on_others)
        others.setEnabled(bool(self._settings.get("lower_others")))
        lower.toggled.connect(others.setEnabled)
        talk.body.addWidget(others)

        away = self._group("While you were away", page, column)
        self._sign_row = switch(away, "away_sign", "Show the round sign", "Always there, with a number for what waits and what you missed. A click opens it, and you can drag it anywhere. "
               "Hidden with a right-click, it comes back here or in the tray menu", first=True)
        switch(away, "away_say", "Say it when a decision waits", "One short line when you come back, once for each decision. For news there is never a sound")
        minutes = SliderRow("You count as away after", "Without the mouse, the keyboard, a game pad or a word from you. Reading for longer counts as away too.",
                            1, MOST_MINUTES, self._settings.get("away_minutes"), minutes_in_words)
        minutes.picked.connect(lambda step: self._settings.set("away_minutes", step))
        away.inside.addWidget(minutes)
        self._value_away()

        output = self._group("Reply window", page, column)
        def on_place(place: str) -> None:
            self._settings.set("caption_place", place)
            self._assistant.set_place(place)

        seconds = self._settings.get("caption_seconds")
        shown_time = next((name for name, value in CAPTION_TIMES.items() if value == seconds), "Long enough to read it")

        def on_time(name: str) -> None:
            self._settings.set("caption_seconds", CAPTION_TIMES[name])
            self._assistant.seconds = CAPTION_TIMES[name]

        where = ChoiceRow("Where the text appears", VIEW_PLACES, self._settings.get("caption_place"))
        self._place_menu = where.menu
        where.picked.connect(on_place)
        output.inside.addWidget(where)
        closes = switch(output, "caption_auto_close", "Close by itself",
                        "After the voice has finished. Off: a reply stays until you close it")
        stays = ChoiceRow("How long it stays", CAPTION_TIMES, shown_time)
        stays.picked.connect(on_time)
        stays.setEnabled(bool(self._settings.get("caption_auto_close")))
        closes.toggled.connect(stays.setEnabled)
        closes.toggled.connect(self._assistant.set_auto_close)
        output.inside.addWidget(stays)
        effects = switch(output, "assistant_effects", "Let it move", "Off: the avatar or the wave stands still and only shows the mood. It also stays still "
                         "when Windows animations are off")
        effects.toggled.connect(self._assistant.set_effects)
        column.addStretch(1)
        return page

    def _page_setup(self) -> QWidget:
        page, column = self._page("What you set up once.", scroll=True)
        card, switch = self._cards(column)
        self._fill_groq(card("Groq"))
        self._fill_programs(self._group("Other programs", page, column))
        self._fill_problems(self._group("Finding problems", page, column), switch)
        column.addStretch(1)
        return page

    def _fill_groq(self, online: Card) -> None:
        online.body.addWidget(label("Groq runs speech to text and voices on its own servers, over the internet. Your recordings and the text "
                                    "to speak are sent to it while a Groq model is selected. Get a key at console.groq.com.", "quiet", wrap=True))
        online.body.addSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(8)
        key_box = QLineEdit()
        key_box.setEchoMode(QLineEdit.Password)
        key_box.setPlaceholderText("Paste your Groq key here")
        key_box.setAccessibleName("Groq key")
        save = button("Save", "primary")
        save.setMinimumWidth(76)
        test = button("Test", "secondary")
        test.setMinimumWidth(76)
        line.addWidget(key_box, 1)
        line.addWidget(save)
        line.addWidget(test)
        online.body.addLayout(line)
        online.body.addSpacing(4)
        key_state = label(" ", "saved", wrap=True)
        online.body.addWidget(key_state)
        online.body.addSpacing(4)

        def show_key_state(message: str = "") -> None:
            key_state.setText(message or ("A key is saved in the Windows password store. Save an empty box to remove it."
                                          if groq.has_key() else "No key saved yet."))

        def save_key() -> None:
            try:
                groq.save_key(key_box.text())
            except OSError as error:
                show_key_state(str(error))
                return
            key_box.clear()
            show_key_state("Saved in the Windows password store." if groq.has_key() else "The key was removed.")
            self._paint_warnings()

        def test_key() -> None:
            show_key_state("Checking...")
            threading.Thread(target=lambda: (lambda result: self._post(lambda: show_key_state(
                f"Not working: {result}" if result else "The key works.")))(groq.check()), daemon=True).start()

        save.clicked.connect(save_key)
        key_box.returnPressed.connect(save_key)
        test.clicked.connect(test_key)
        show_key_state()

    def _fill_problems(self, into: Folded, switch) -> None:
        switch(into, "keep_last_sound", "Keep the sound of my last recording on this PC",
               "To find out why a text was wrong. Only the newest one is kept", first=True)
        again = switch(into, watcher.SETTING, "Start again by itself after an unexpected end",
                       "Not after Quit. At most three times in ten minutes")
        again.toggled.connect(lambda on: self.watch() if on else None)
        into.inside.addWidget(divider())
        into.inside.addSpacing(8)
        into.inside.addWidget(label("Recent volume changes of the microphone", "strong"))
        into.inside.addSpacing(6)
        self._mic_log = QTextEdit()
        self._mic_log.setReadOnly(True)
        self._mic_log.setAccessibleName("Recent volume changes of the microphone")
        self._mic_log.setPlaceholderText(f"No other app has changed the microphone volume since {APP_NAME} started.")
        self._mic_log.setFixedHeight(130)
        into.inside.addWidget(self._mic_log)
        into.inside.addSpacing(6)

    def _fill_programs(self, into: Folded) -> None:
        into.inside.addWidget(label("Other programs on this PC can listen for speech and send text to be spoken.", "quiet", wrap=True))
        into.inside.addSpacing(8)
        if self._speak_error:
            problem = Banner()
            problem.set(f"The connection is not working: {self._speak_error}", "problem")
            into.inside.addWidget(problem)
            into.inside.addSpacing(8)

        into.inside.addWidget(label("Send requests to", "strong"))
        into.inside.addSpacing(2)
        into.inside.addWidget(label("What you say to the assistant goes to this address. Leave empty if programs listen on their own.", "quiet", wrap=True))
        into.inside.addSpacing(8)
        line = QHBoxLayout()
        line.setSpacing(8)
        send_to = QLineEdit(self._settings.get("send_to"))
        send_to.setPlaceholderText("http://127.0.0.1:3080/api/...")
        send_to.setAccessibleName("Send requests to")
        save = button("Save", "primary")
        save.setMinimumWidth(76)
        line.addWidget(send_to, 1)
        line.addWidget(save)
        into.inside.addLayout(line)
        saved = label(" ", "saved")
        into.inside.addWidget(saved)

        def save_address() -> None:
            self._settings.set("send_to", send_to.text().strip())
            saved.setText("Saved.")
            QTimer.singleShot(2000, lambda: saved.setText(" "))

        save.clicked.connect(save_address)
        send_to.returnPressed.connect(save_address)
        send_to.editingFinished.connect(lambda: self._settings.set("send_to", send_to.text().strip()))

        into.inside.addWidget(divider())
        into.inside.addSpacing(8)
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
        into.inside.addLayout(row)
        into.inside.addSpacing(12)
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
        into.inside.addWidget(box)
        into.inside.addSpacing(10)
        into.inside.addWidget(label("Every request needs the key in the X-Voice-Key header.", "quiet"))
        into.inside.addSpacing(6)

    def _fill_microphone(self, into: Folded, switch) -> None:
        use = ChoiceRow("Microphone", [], "")
        self._mic_menu = use.menu
        self._mic_menu.setToolTip("Pick one to keep it when a headset is plugged in. Follow Windows uses the Windows default microphone.")
        self._mic_menu.activated.connect(lambda index: self._choose_microphone(self._mic_menu.itemData(index) or ""))
        into.inside.addWidget(use)
        self._mic_in_use = label("", "quiet", wrap=True)
        into.inside.addWidget(self._mic_in_use)
        into.inside.addSpacing(6)
        self._show_microphone()
        into.inside.addWidget(divider())
        into.inside.addSpacing(8)
        row = QHBoxLayout()
        self._mic_label = QLabel()
        self._mic_label.setStyleSheet("color: #F3F5F8; font-size: 14px; font-weight: 600;")
        self._mic_now = Badge("Now: ...")
        row.addWidget(self._mic_label)
        row.addStretch(1)
        row.addWidget(self._mic_now)
        into.inside.addLayout(row)
        into.inside.addSpacing(10)
        self._mic_slider = QSlider(Qt.Horizontal)
        self._mic_slider.setAccessibleName("Microphone volume")
        self._mic_slider.setRange(0, 100)
        self._mic_slider.setValue(self._settings.get("mic_level"))
        self._mic_slider.valueChanged.connect(self._on_mic_slider)
        into.inside.addWidget(self._mic_slider)
        ticks = QHBoxLayout()
        ticks.addWidget(label("0%", "tick"))
        ticks.addStretch(1)
        ticks.addWidget(label("100%", "tick"))
        into.inside.addLayout(ticks)
        into.inside.addSpacing(6)
        switch(into, "keep_mic_level", "Keep this volume", "Put it back when another program changes it")
        switch(into, "raise_mic_while_dictating", "Raise it to 100% while I record",
               "So faint speech is heard clearly, then back to this volume")

        self._show_mic(self._settings.get("mic_level"))

    # ---- the home page ----

    def _paint_home(self, state: str, hint: str = "") -> None:
        """Dress the big status card for one state: loading, ready, recording, processing, problem."""
        _top, _bottom, _border, dot, title_color, hint_color = HERO[state]
        escape = bool(self._settings.get("escape_cancels"))
        titles = {"loading": "Loading model...", "ready": "Ready", "recording": "Recording...", "processing": "Processing...", "problem": "Problem"}
        hints = {
            "loading": "Please wait a moment.",
            "ready": f"Press {self._shortcut_name('dictate_button')} and speak. Text goes to your cursor.",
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
        if recording and self._by_name or self._called:  # nobody pressed a button: the owner must see it, whatever the settings say
            self._overlay.show_sign(title="Listening")
        elif recording and sign:
            self._overlay.show_sign()
        elif self._processing and sign:
            self._overlay.show_sign(processing=True)
        else:
            self._overlay.hide_sign()
        self._tray.setIcon(self._tray_icon(recording))
        self._tray.setToolTip(f"{APP_NAME}: recording" if recording else APP_NAME)
        self._paint_listening()  # and with it the small sign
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
        line = QTextCursor(self._history.document().lastBlock())
        shape = line.blockFormat()
        shape.setLayoutDirection(layout_direction(sentence))
        line.setBlockFormat(shape)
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
        """Another voice model was picked: go back to the voice last used in it."""
        names = voices_of(source)
        remembered = self._settings.get("voice_by_source").get(source)
        self._choose_voice(join_voice(source, remembered if remembered in names else names[0]))

    def _show_source_cost(self, source: str) -> None:
        """Says what this model costs on this PC, measured now: in its settings, and with your voice when it is a warning."""
        self._voice_settings.cost.set("Checking what this costs on your PC...", "checking")
        self._source_cost.hide()
        place = self._memory.place(SOURCE_KEYS[source]) if SOURCE_KEYS.get(source) in self._memory.keys else ""

        def measure() -> None:
            # Asking the graphics card can take a moment, so it never runs on the window's thread.
            message, level = source_cost(source, place)

            def show() -> None:
                if self._voice_settings.source == source:
                    self._voice_settings.cost.set(message, level)
                if self._source_list.current() == source and level != "ok":
                    self._source_cost.set(message, level)
                    self._source_cost.show()

            self._post(show)

        threading.Thread(target=measure, daemon=True).start()

    def _on_voice(self, name: str) -> None:
        self._choose_voice(join_voice(self._source_list.current(), name))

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
        self._paint_listening()

    def _on_sign_place(self, place: str) -> None:
        if place == DROPPED and self._overlay.place is None:
            place = PLACES[0]  # it was never dropped anywhere
            self._sign_place.setCurrentText(place)
        self._settings.set("sign_place", place)
        self._overlay.put(place)
        self._paint_listening()  # its small sign goes along

    def _on_talking(self, talking: bool, about: dict | None = None, heard: bool = True) -> None:
        """The voice started or ended: turn the other programs down, or back up."""
        self._assistant.set_talking(talking, about)
        if talking:
            self._was_heard = heard  # at the end the speaker no longer knows it
        elif not (about or {}).get("reading"):
            self._waiting.voice_ended(about or {}, self._was_heard or heard)
        if (heard or not talking and self._was_heard) and not (about or {}).get("voice_only"):  # a notice of Voice Hub itself is no talk
            self._talked_at = time.monotonic()
        if self._talk is not None:  # what Voice Hub says is no talk between people
            self._talk.leave_out(talking and self._speaker.heard)
        if talking:
            self._duck_timer.stop()
            if self._settings.get("lower_others") and self._speaker.heard:  # a muted voice needs no room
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

    def _add_tray_sign(self, menu: QMenu) -> None:
        """The way back for the owner who hid the round sign."""
        self._tray_sign = QAction("Show the round sign", menu)
        self._tray_sign.setCheckable(True)
        self._tray_sign.setChecked(bool(self._settings.get("away_sign")))
        self._tray_sign.triggered.connect(lambda on: self._settings.set("away_sign", on))
        menu.addAction(self._tray_sign)

    def _add_tray_silent(self, menu: QMenu) -> None:
        self._tray_silent = QAction("Text only", menu)
        self._tray_silent.setCheckable(True)
        self._tray_silent.setChecked(self._settings.get("voice_output") == SILENT)
        self._tray_silent.toggled.connect(lambda on: self._set_output(SILENT) if on else self._leave_silent())
        menu.addAction(self._tray_silent)

    def _set_output(self, name: str) -> None:
        """Speak, show the text with no sound, or both. Used by the Home and Replies pages, the tray and the assistant window."""
        if name not in OUTPUTS or name == self._settings.get("voice_output"):
            return
        if name == SILENT:
            self._settings.set("voice_output_before_silent", self._settings.get("voice_output"))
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

    def _leave_silent(self) -> None:
        """Back to the way replies were given before silent, whichever control ends it."""
        before = self._settings.get("voice_output_before_silent")
        self._set_output(before if before in OUTPUTS and before != SILENT else SPEAK_AND_SHOW)

    # ---- voice on and off ----
    # Two different things. Text only makes no sound at all, so it saves work, but a reply in progress cannot come
    # back. Muted (the Voice button of the assistant window) keeps playing at volume 0, so it is heard again at once.

    def _voice_on(self) -> bool:
        return self._speaker.output != "show" and not self._speaker.muted

    def _sync_voice(self) -> None:
        self._assistant.set_voice(self._voice_on(), self._speaker.output == "show")

    def _set_voice(self, on: bool) -> None:
        """The Voice button: off plays speech at volume 0, on at the chosen loudness."""
        self._settings.set("voice_muted", not on)
        self._speaker.muted = not on
        if not on:
            self._waiting.reader.pause()
            self._speaker.hush()
        if on and self._speaker.output == "show":
            self._leave_silent()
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
            self._leave_silent()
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
                swap = lambda: self._speaker.swap_output(reload_devices)
                if self._cue is None:
                    swap()
                else:
                    self._cue.swap_output(swap)
                    self._cue.prepare()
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
                self._mic_changes.append(note)
                self._value_problems()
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

    def _toggle(self, typing: bool = True, by_name: bool = False) -> None:
        """Starts or stops a recording. `by_name`: started by the owner's word, see "always listening" below."""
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
        self._by_name = by_name
        if by_name:  # it begins with the sentence that has the word in it, and a silence has ended it already
            self._dictation.earlier_sound = self._listening.said_so_far
            self._dictation.start_sound = False  # the cue has said it already
            self._dictation.stop_delay_ms = self._dictation.too_short_seconds = 0
        if self._asking is not None:
            self._spoken_before = len(self._dictation.earlier_sound()) / SAMPLE_RATE if by_name else 0.0
            if typing:
                self._asking.request_dropped()
            else:  # the talk before this request, in case it asks for that
                self._asking.request_begins(time.monotonic() - self._spoken_before)
        if by_name:
            self._wake_ends = wake_log.CANCELLED
        elif not typing:
            self._wake, self._heard = self._wakes.add(wake_log.BUTTON), {}
            self._wake_ends = wake_log.CANCELLED
        self._dictation.toggle(typing)

    # ---- always listening: the owner's word starts a request, see always_listening.py ----

    _listening: always_listening.AlwaysListening | None = None
    _listening_sign: ListeningSign | None = None
    _cue: listening_cue.ListeningCue | None = None  # "Yes?" the moment the word was recognised
    _called = False  # the word was said, and its recording begins in a moment
    _by_name = False  # the recording that runs, or ran last, was started by the word
    _listening_tip = ""
    _teaching: Teaching | None = None  # the owner teaches or tries the word
    _testing = False  # it listens for a test, also when it is switched off
    _learned: tuple = ()  # what the listener knows of the owner's voice: the word, and when it was learned
    _wake = ""  # the record of the request that runs, or ran last, in the owner's list (wake_log.py)
    _wake_ends = wake_log.CANCELLED  # what became of it, when it ends without a text
    _heard: dict = {}  # what was known of its word: how sure, and over the own voice
    _asked_about = ""  # the record of the request that was not sent, while the owner can say "send it"
    _asked_at = float("-inf")  # time.monotonic()
    _talked_at = float("-inf")  # the same, when the owner last heard the assistant, or sent it a request
    _word_tried = 0  # counts the words that were tried, so an old result is not shown

    def _begin_listening(self) -> None:
        """Makes the listener. It hears nothing until the owner switches it on."""
        root, nano = model_root(), SPEECH_MODELS[COHERE_NANO]
        silero = root / "silero" / "silero_vad.onnx"
        self._ear = always_listening.Ear(root / nano.folder / nano.files[0])
        self._listening = always_listening.AlwaysListening(
            lambda: always_listening.Voices(silero), self._ear,
            on_call=self._word_was_said,
            on_done=lambda: self._post(lambda: self._end_by_name(True)),
            on_nothing=lambda: self._post(lambda: self._end_by_name(False)),
            on_state=lambda _state, _why: self._post(self._paint_listening),
            recording=self._recording, speaking=self._sounds, others=self._others_on_microphone, memory=self._bridge.memory)
        self._listening.on_heard = self._note_word
        self._listening.on_peak = lambda sure: self._wakes.set(self._wake, peak=round(float(sure), 2))
        self._listening.on_answer = self._read_answer
        self._listening.pc = PcSound(lambda: (self._cue.prepare(), self._post(self._paint_talk)))
        self._cue = self._listening.cue = listening_cue.ListeningCue(lambda: next(iter(self._listening.pc.outputs), ""))
        self._cue.on_over = lambda: self._post(self._start_by_name)  # what is wanted and waited for it begins now
        self._speaker.ready.want_own([listening_cue.SAYS, NOT_SENT])
        self._teaching = Teaching(
            LOG_DIR / "my-voice", self._listening, self._bridge.memory, lambda: always_listening.Voices(silero), self._sounds,
            lambda view: self._post(lambda: self._listening_card.coach.show_view(view)), lambda _learned: self._post(self._teaching_over))
        self._listening_sign = ListeningSign()
        self._assistant.small.keep_clear_of(self._overlay, self._listening_sign)
        self._listening_sign.clicked.connect(self._word_sign_clicked)
        self._listening_sign.talk_clicked.connect(self._talk_sign_clicked)
        self._listening_sign.wake_clicked.connect(lambda: self._send_kept_back(self._asked_about, "the sign"))
        self._wakes.tidy()
        self._apply_listening()

    def _sounds(self) -> bool:
        """Voice Hub can be heard now. A reply that is only being prepared, or that is muted, disturbs nobody."""
        return self._speaker.speaking and self._speaker.heard

    # ---- the owner's list of what started a request, see wake_log.py ----

    def _note_word(self, heard: dict) -> None:
        """Something was taken for the word. Called from the listener's thread."""
        starts = heard["starts"]
        since = 0.0 if self._sounds() else time.monotonic() - self._talked_at
        facts = {key: None if heard[key] is None else round(float(heard[key]), 2) for key in ("sure", "alike")}
        record = self._wakes.add(wake_log.WORD, heard["sound"], over=heard["over"] or None, became=None if starts else wake_log.IGNORED,
                                 why=heard["why"] or None, since=round(since) if since < 86400 else None, level=self._settings.get("listen_level"), **facts)
        if starts:
            self._wake, self._heard = record, heard

    def _about_now(self) -> dict:
        """What is written beside a record. Called from the thread of the list."""
        found = {"mic": self._others_on_microphone(), "front": _front_program()}
        return {key: value for key, value in found.items() if value}

    def _ordinary_talk(self, text: str) -> bool:
        """The word was recognised by its sound, but not surely enough for the owner's step, it is not in the text, and the owner was not
        talking with the assistant. Cohere writes the word down reliably; of other models that is not known. Over the own voice the word
        itself may be cut, so there the sound alone counts."""
        sure, over = self._heard.get("sure"), self._heard.get("over")
        return (sure is not None and not over and self._dictation.model.startswith("Cohere")
                and not strictness.in_talk(self._wakes.get(self._wake) or {})
                and self._listening.call.doubted(text, sure, strictness.level(self._settings.get("listen_level")).written))

    def _keep_back(self, text: str) -> None:
        """Not sent. The owner is asked at once, aloud: a sign alone was not noticed (28 December 2026)."""
        record = self._wake
        self._wakes.hold(record, text)
        self._wakes.set(record, became=wake_log.STOPPED)
        log.info("a request was not sent: the word is not in the text, and there was no talk with the assistant (how sure: %.1f). The owner is asked",
                 self._heard["sure"])
        self._on_cancelled(False)
        self._post(lambda: self._ask_to_send(record))

    def _ask_to_send(self, record: str) -> None:
        self._asked_about, self._asked_at = record, time.monotonic()
        self._listening.wait_for_answer(ANSWER_SECONDS)
        self._paint_small_sign()
        QTimer.singleShot(ANSWER_SECONDS * 1000 + 50, self._courier, self._paint_small_sign)
        if self._voice_on():
            self._speaker.say(NOT_SENT, about={"task": APP_NAME, "voice_only": True})

    def _asking_to_send(self, seconds: float = ANSWER_SECONDS) -> bool:
        return bool(self._asked_about) and time.monotonic() - self._asked_at < seconds

    def _read_answer(self, sound: np.ndarray) -> None:
        """Something short was said after the question. Only "send it" does something; anything else is forgotten.
        Called from the listener's thread, which must go on listening."""
        record = self._asked_about

        def work() -> None:
            try:
                said = self._dictation.read_with(self._dictation.model, sound)
            except Exception:
                log.exception("the answer could not be read")
                return
            if record == self._asked_about and calling.says_send(self._listening.call.without(said, said=True)):
                self._post(lambda: self._send_kept_back(record, "the voice"))

        if self._asking_to_send() and not self._recording():
            threading.Thread(target=work, name="read-answer", daemon=True).start()

    def _send_kept_back(self, record: str, by: str = "the list") -> None:
        text = self._wakes.release(record)
        if record == self._asked_about:
            self._no_question()
        if text:
            log.info("a request that was held back is sent after all, by %s", by)
            text = self._listening.call.without(text, said=True)
            self._wakes.set(record, became=wake_log.SENT, mark=wake_log.RIGHT, text=text[:wake_log.MOST_TEXT])
            self._deliver(text, "assistant", "spoken")

    def _no_question(self) -> None:
        self._asked_about = ""
        self._listening.wait_for_answer(0)
        self._post(self._paint_small_sign)

    def _mark_wake(self, record: str, mark: str | None) -> None:
        self._wakes.set(record, mark=mark)
        if mark == wake_log.WRONG:  # it was talk between people: nobody needs its text
            self._wakes.release(record)
            if record == self._asked_about:
                self._no_question()

    def _hear_clip(self, record: str) -> None:
        """Plays the word. The listener is deaf meanwhile, or it would start a request."""
        clip, listening = self._wakes.clip(record), self._listening
        if clip is None or listening.held or self._recording():
            return
        listening.held = True
        winsound.PlaySound(str(clip), winsound.SND_FILENAME | winsound.SND_ASYNC)
        QTimer.singleShot(int(clip.stat().st_size / 32) + 700, self._courier, lambda: setattr(listening, "held", False))

    def _forget_wakes(self) -> None:
        self._wakes.forget_all()

    def _wakes_changed(self) -> None:
        self._groups[WAKES][0].set_value(wake_page.in_short(self._wakes.day()))
        self._wake_panel.refresh()
        self._listening_card.coach.strictness.refresh()

    def _word_was_said(self) -> None:
        """Called from the listener's thread. The voice stops at once, also in the middle of a word."""
        self._speaker.stop()
        if self._dictation is not None and not self._no_microphone:
            self._give_cue()
        self._post(self._start_by_name)

    def _give_cue(self) -> None:
        """At once: "Yes?" or a tone. The owner who wants no sound now has the sign."""
        if self._cue is None:
            return
        self._cue.forget()
        if self._settings.get("voice_output") == SILENT or self._settings.get("voice_muted"):
            return
        try:
            sound = listening_cue.sound_for(self._settings.get("listen_cue"), self._speaker)
            if sound is not None:
                self._cue.play(sound)
        except Exception:
            log.exception("the cue could not be made")

    def _pick_cue(self, kind: str) -> None:
        self._settings.set("listen_cue", kind)
        self._give_cue()  # to hear it

    def _add_tray_listening(self, menu: QMenu) -> None:
        self._tray_listening = QAction("Always listening", menu)
        self._tray_listening.setCheckable(True)
        self._tray_listening.toggled.connect(lambda on: self._settings.set("always_listening", on))
        menu.addAction(self._tray_listening)

    @staticmethod
    def _others_on_microphone() -> list[str]:
        """The other programs that record now: a call, most of the time. Called from the listener's thread."""
        try:
            active, _idle = audio_thread.call(mic_volume.apps_using_microphone)
        except Exception:
            log.exception("could not look which programs use the microphone")
            return []
        return [name.removesuffix(".exe") for name in active if name not in ("pythonw.exe", "python.exe")]

    def _apply_listening(self) -> None:
        """The settings changed, or the app has just started."""
        get, listening = self._settings.get, self._listening
        on = bool(get("always_listening"))
        for control in (self._quick.listening, self._listening_card.switch.switch, getattr(self, "_tray_listening", None)):
            if control is not None and control.isChecked() != on:
                control.setChecked(on)
        if listening is None:
            return
        listening.pause, listening.in_calls = get("listen_pause"), bool(get("listen_in_calls"))
        if listening.call.word != get("listen_word"):
            listening.call = calling.Call(get("listen_word"))
        listening.only_owner = bool(get("listen_only_me"))
        listening.strictness = strictness.level(get("listen_level"))
        self._use_learned()
        on = on or self._testing
        if on and not listening.on:
            self._bridge.keep("the word", always_listening.KEEP_SECONDS)
            listening.start()
        elif not on and listening.on:
            listening.stop()
            self._bridge.keep("the word", 0)
        if listening.on and listening.name is not None:  # to take the own voice out of the microphone's sound
            listening.pc.start(own_voice.KEEP_SECONDS, "the word")
        else:
            listening.pc.stop("the word")
        self._paint_listening()

    def _use_learned(self) -> None:
        """The listener knows the word by its sound when exactly this word was taught. Otherwise it reads the words, as before."""
        folder, word, listening = self._teaching.folder, self._settings.get("listen_word"), self._listening
        learned = name_sound.learned_word(folder)
        known = learned == word and name_sound.installed()
        found = (word, (folder / name_sound.LEARNED).stat().st_mtime) if known else ()
        if found != self._learned:
            self._learned = found
            was_on = listening.on
            listening.stop()
            listening.name = name_sound.NameEar(folder) if known else None
            listening.voice = voice_print.VoicePrint(folder) if known and voice_print.installed() else None
            if was_on:
                listening.start()
        self._listening_card.coach.show_state(word, learned, self._settings.get("listen_level"), self._teaching.has_takes)

    def _teach_word(self) -> None:
        if self._teaching.busy or self._no_microphone:
            return
        if not name_sound.installed():
            self._listening_card.say("The program that learns your word is not installed. Run tools/get_name_sound.py.", "problem")
            return
        self._bridge.keep("teaching", always_listening.KEEP_SECONDS)
        self._teaching.teach(self._settings.get("listen_word"))

    def _test_word(self) -> None:
        if self._teaching.busy or self._no_microphone:
            return
        self._testing = True
        self._apply_listening()
        self._teaching.test(self._listening.name is not None)

    def _teaching_over(self) -> None:
        self._testing = False
        self._bridge.keep("teaching", 0)
        self._apply_listening()

    def _forget_voice(self) -> None:
        """The owner deletes the recordings. The listener goes back to reading the words."""
        listening = self._listening
        was_on = listening.on
        listening.stop()
        listening.name, listening.voice, self._learned = None, None, ()
        self._teaching.forget()
        if was_on:
            listening.start()
        self._apply_listening()
        self._listening_card.say("Your recordings and what was learned from them are deleted.", "ok")

    def _paint_listening(self) -> None:
        """Says everywhere whether it listens: the Home page, the settings, the tray and the small sign."""
        listening = self._listening
        if listening is None:
            return
        state, word = listening.state if listening.on else always_listening.OFF, listening.call.word
        text, tone = {
            always_listening.OFF: ("", "checking"),
            always_listening.LOADING: ("Getting ready. This takes a few seconds.", "checking"),
            always_listening.LISTENING: (f"Listening for “{word}”.", "ok"),
            always_listening.REQUEST: ("Recording your request.", "ok"),
            always_listening.PAUSED: (f"Not listening now: {listening.why}.", "warning"),
            always_listening.PROBLEM: (f"It cannot listen: {listening.why}", "problem"),
        }[state]
        self._listening_card.show_state(text, tone)
        self._listening_tip = f"{text}\nClick to switch it off."
        short = {always_listening.OFF: "", always_listening.LISTENING: f"Say “{word}”",
                 always_listening.REQUEST: "Recording"}.get(state, "Not listening now")
        self._quick.listening_state.setText(short)
        if (tray := getattr(self, "_tray_listening", None)) is not None:
            tray.setText(f"Always listening: {short[0].lower()}{short[1:]}" if short else "Always listening")
        if state == always_listening.REQUEST and listening.why and self._settings.get("show_indicator"):
            self._overlay.set_words("I am listening. What can I do?")  # only the name was said
        self._paint_small_sign()

    def _paint_small_sign(self) -> None:
        """The small sign: messages, and with `steady_signs` a part for the owner's word and one for the talk memory."""
        if self._listening_sign is None:
            return
        self._look_for_problems()
        parts, listening = [], self._listening
        if not (self._recording() or self._processing or self._called):  # then the big sign has its place
            if not self._settings.get("steady_signs"):
                if LISTEN in self._problems_shown:
                    parts.append(problem_part(LISTEN, self._problems_shown[LISTEN]))
            elif listening is not None and listening.on and listening.state not in (always_listening.OFF, always_listening.REQUEST):
                parts.append(listening_part(listening.state, listening.call.word, self._listening_tip))
            if (part := self._talk_part()) is not None:
                parts.append(part)
            if self._asking_to_send():
                parts.append(not_sent_part(self._settings.get("listen_word")))
        self._listening_sign.show_parts(parts, self._overlay)

    def _word_sign_clicked(self) -> None:
        if self._settings.get("steady_signs"):  # a click on a message changes nothing
            self._settings.set("always_listening", False)

    def _sign_problem(self, name: str) -> str | None:
        """What keeps this part from working now, "" when it works, or None while nobody can tell (loading, paused)."""
        if name == TALK:
            state = self._talk.state if self._talk is not None else talk_memory.OFF
            return self._talk.problem if state == talk_memory.KEEPING else "" if state == talk_memory.OFF else None
        listening = self._listening
        if listening is None or not listening.on:
            return ""
        if listening.state == always_listening.PROBLEM:
            return f"Cannot listen for “{listening.call.word}”: {listening.why}"
        if listening.state == always_listening.PAUSED and listening.why == always_listening.NO_SOUND:
            return "No sound from the microphone"
        return "" if listening.state in (always_listening.LISTENING, always_listening.REQUEST) else None

    def _look_for_problems(self) -> None:
        """A problem is said once, for a few seconds, and again only when it had gone away. Many end by themselves at once,
        such as at the start or when a headset is plugged in, so it must last a moment first."""
        for name in (LISTEN, TALK):
            problem = self._sign_problem(name)
            if problem == "":
                self._problems_told.pop(name, None)
                self._problems_shown.pop(name, None)
            elif problem and self._problems_told.get(name) != problem:
                self._problems_told[name] = problem
                QTimer.singleShot(PROBLEM_LASTS_MS, self._courier, lambda name=name, problem=problem: self._tell_problem(name, problem))

    def _tell_problem(self, name: str, problem: str) -> None:
        if self._problems_told.get(name) != problem:
            return
        if self._sign_problem(name) != problem:  # it ended by itself, so it counts as new when it comes back
            del self._problems_told[name]
            return
        self._problems_shown[name] = problem
        self._paint_small_sign()
        QTimer.singleShot(PROBLEM_SHOWN_MS, self._courier, lambda: self._forget_problem(name, problem))

    def _forget_problem(self, name: str, problem: str) -> None:
        if self._problems_shown.get(name) == problem:
            del self._problems_shown[name]
            self._paint_small_sign()

    # ---- the talk memory: the last moments of talk, sent only when the owner asks, see talk_memory.py ----

    _talk: talk_memory.TalkMemory | None = None
    _asking: talk_asking.TalkAsking | None = None
    _session_watch: SessionWatch | None = None
    _talk_step: tuple[str, str] = ("", "")  # what comes of the owner's asking now, for the sign
    _spoken_before = 0.0  # seconds of the request that were spoken before its recording began

    def _begin_talk_memory(self) -> None:
        """Makes the memory. It keeps nothing until the owner switches it on."""
        silero = model_root() / "silero" / "silero_vad.onnx"
        changed = lambda: self._post(self._paint_talk)
        self._talk = talk_memory.TalkMemory(self._bridge, self._listening.pc, silero,
                                            lambda sound: self._dictation.read_with(COHERE_LARGE, sound), changed)
        self._asking = talk_asking.TalkAsking(self._talk, self._write_talk, lambda: self._dictation is not None and COHERE_LARGE in speech_models(),
                                              self._hub.publish, lambda step, words: self._post(lambda: self._show_talk_step(step, words)))
        self._session_watch = SessionWatch(self._pc_is_away)
        self._apply_talk()

    def _pc_is_away(self, reason: str, begins: bool) -> None:
        """The PC is locked or goes to sleep, or that is over."""
        self._talk.hold(reason, begins)
        self._waiting.hold(reason, begins)

    def _write_talk(self, taken: talk_memory.Snapshot) -> str:
        """The text of the talk. Cohere large does not stay in memory when it was loaded only for this."""
        dictation = self._dictation
        was_loaded = dictation.in_memory(COHERE_LARGE)
        try:
            return self._talk.write_down(taken)
        finally:
            if not was_loaded and dictation.model != COHERE_LARGE and self._memory.keep(SPEECH_MODELS[COHERE_LARGE].key) == model_memory.AUTO:
                dictation.unload(COHERE_LARGE)

    def _add_tray_talk(self, menu: QMenu) -> None:
        self._tray_talk = QAction("Talk memory", menu)
        self._tray_talk.setCheckable(True)
        self._tray_talk.toggled.connect(self._switch_talk)
        menu.addAction(self._tray_talk)
        self._tray_talk_pause = QAction("Pause talk memory", menu)
        self._tray_talk_pause.setVisible(False)
        self._tray_talk_pause.triggered.connect(lambda: self._settings.set("talk_paused", not self._settings.get("talk_paused")))
        menu.addAction(self._tray_talk_pause)

    def _switch_talk(self, on: bool) -> None:
        if on == bool(self._settings.get("talk_memory")):
            return  # only a control that follows the setting
        if on:  # switched on by hand it always begins to keep, also when it was paused before
            self._settings.set("talk_paused", False)
        self._settings.set("talk_memory", on)

    def _talk_sign_clicked(self) -> None:
        if self._talk.writing:
            self._talk.cancel()
        elif self._settings.get("steady_signs") and not self._talk_step[0] and self._talk.state != talk_memory.OFF:
            self._settings.set("talk_paused", not self._settings.get("talk_paused"))

    def _apply_talk(self) -> None:
        """The settings changed, or the app has just started."""
        get = self._settings.get
        on = bool(get("talk_memory"))
        for control in (self._quick.talk, self._talk_card.switch.switch, getattr(self, "_tray_talk", None)):
            if control is not None and control.isChecked() != on:
                control.setChecked(on)
        self._talk_card.show_length(get("talk_seconds"))
        if self._talk is None:
            return
        began = self._talk.state != talk_memory.KEEPING
        self._talk.apply(on, bool(get("talk_paused")), get("talk_seconds"))
        if began and self._talk.state == talk_memory.KEEPING:
            threading.Thread(target=self._talk.warm_up, name="talk-warm-up", daemon=True).start()
        self._paint_talk()

    def _paint_talk(self) -> None:
        """Says everywhere how the talk memory is: the Home page, the settings, the tray and the small sign."""
        talk = self._talk
        if talk is None:
            return
        state, length = talk.state, in_short(talk.seconds)
        heard = f" The PC's sound comes from {' and '.join(talk.pc.outputs)}." if talk.pc.outputs else ""
        text, tone = {
            talk_memory.OFF: ("", "checking"),
            talk_memory.KEEPING: ((talk.problem, "warning") if talk.problem else
                                  (f"The last {length} are kept, in memory only.{heard}", "ok")),
            talk_memory.PAUSED: ("Paused. Everything is forgotten, and nothing is kept until you go on.", "warning"),
            talk_memory.HELD: ("Nothing is kept while the PC is locked.", "warning"),
        }[state]
        self._talk_card.show_state(text, tone, state == talk_memory.PAUSED)
        short = {talk_memory.KEEPING: f"Keeping {length}", talk_memory.OFF: ""}.get(state, "Paused")
        self._quick.talk_state.setText(short)
        if (tray := getattr(self, "_tray_talk", None)) is not None:
            tray.setText(f"Talk memory: {short.lower()}" if short else "Talk memory")
            self._tray_talk_pause.setVisible(state != talk_memory.OFF)
            self._tray_talk_pause.setText("Go on with talk memory" if self._settings.get("talk_paused") else "Pause talk memory")
        self._paint_small_sign()

    def _talk_part(self) -> Part | None:
        """What comes of the owner's asking, a problem, or with `steady_signs` the violet part of the small sign."""
        step, words = self._talk_step
        if step == talk_asking.WRITING:
            return Part(TALK, words, AMBER, tip="The talk is turned into text on this PC.\nClick or press Escape to stop it.")
        if step == talk_asking.SENT:
            return Part(TALK, f"Sent to {self._settings.get('listen_word')}", VIOLET)
        if step == talk_asking.PROBLEM:
            return Part(TALK, words, AMBER)
        if not self._settings.get("steady_signs"):
            return problem_part(TALK, self._problems_shown[TALK]) if TALK in self._problems_shown else None
        if self._talk is None or self._talk.state == talk_memory.OFF:
            return None
        return talk_part(self._talk.state, self._talk.seconds, self._talk.problem)

    def _show_talk_step(self, step: str, words: str) -> None:
        now = self._talk_step = (step, words)
        self._paint_small_sign()
        if step in (talk_asking.SENT, talk_asking.PROBLEM):
            QTimer.singleShot(2500 if step == talk_asking.SENT else 4000, self._courier, lambda: self._forget_talk_step(now))

    def _forget_talk_step(self, step: tuple[str, str]) -> None:
        if self._talk_step is step:
            self._talk_step = ("", "")
            self._paint_small_sign()

    def _send_talk(self) -> None:
        """The key: the talk goes out without a word of the owner, and the answer comes on the screen."""
        if self._asking is None or self._talk.state == talk_memory.OFF:
            return
        if not self._hub.listeners:
            self._show_talk_step(talk_asking.PROBLEM, "No assistant is connected")
            return
        self._asking.by_key()

    def _start_by_name(self) -> None:
        """The word was said: the same as the assistant button, with the whole sentence from its beginning."""
        if self._dictation is None or not self._listening.wanted or self._recording() or self._no_microphone:
            self._call_is_over()
            return
        if not self._called:
            self._called = True  # the sign at once: the recording begins a little later
            self._refresh()
        if self._talk is not None and self._cue is not None and self._cue.sounding:
            self._talk.leave_out(True)  # the cue is no talk between people
        if self._processing:  # the request before is still being written down; the listener keeps the sound
            QTimer.singleShot(200, self._courier, self._start_by_name)
            return
        QTimer.singleShot(20, self._courier, self._record_by_name)

    def _record_by_name(self) -> None:
        if self._cue is not None and self._cue.sounding and self._listening.wanted:
            # A recording would mute the PC, and the cue with it. It begins with `on_over`; this is for an output that hangs.
            # The listener keeps the sound.
            QTimer.singleShot(int(self._cue.rest * 1000) + 50, self._courier, self._record_by_name)
            return
        if self._listening.wanted and not self._recording():
            self._toggle(False, by_name=True)
        self._call_is_over()

    def _call_is_over(self) -> None:
        """It is recorded now, or it could not be: then the sign goes away again."""
        if self._called:
            self._called = False
            if self._talk is not None:
                self._talk.leave_out(False)
            self._refresh()

    def _end_by_name(self, send: bool) -> None:
        if self._recording() and self._by_name:
            if send:
                self._dictation.stop()
            else:
                self._wake_ends = wake_log.NOTHING
                self._dictation.cancel()

    def _save_word(self, word: str) -> None:
        if problem := calling.problem(word):
            self._listening_card.say(problem, "problem")
            return
        self._settings.set("listen_word", word)
        self._try_word(word)

    def _try_word(self, word: str) -> None:
        """Finds out whether the speech model understands this word, with made-up voices and without a sound."""
        self._word_tried += 1
        turn, card = self._word_tried, self._listening_card
        card.say(f"“{word}” is saved. Trying it with made-up voices, without a sound...", "checking")
        chosen = dict.fromkeys((self._speaker.voice, self._settings.get("arabic_voice")))
        voices = [(voice, reads_arabic(voice)) for voice in chosen if voice in voice_names() and not is_groq_voice(voice)
                  and (reads_arabic(voice) or not is_arabic(word))]  # an English voice cannot say a word in Arabic letters

        def say(text: str, voice: str):
            sound, rate = self._speaker.render(text, voice, 1.0)
            return always_listening.resampled(sound, rate)

        def work() -> None:
            try:
                found = verdict(word, *try_word(word, say, self._ear.read, voices))
            except Exception as error:
                log.exception("the word could not be tried")
                found = (f"“{word}” is saved, but could not be tried: {error}", "warning")
            if not self._listening.on or self._listening.name is not None:
                self._ear.close()
            self._post(lambda: card.say(*found) if turn == self._word_tried else None)

        if self._listening is not None:
            threading.Thread(target=work, name="try-word", daemon=True).start()

    def _on_speech_model(self, name: str) -> None:
        """The owner picked another speech model, on the Models or the Home page: load it in the background, then switch."""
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
                # A model that is kept loaded is there at once.
                transcriber = self._dictation.take(name, options, words) or Transcriber(name, options, words, self._memory)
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

    def _cancelled(self, typed: bool) -> None:
        """The recording was thrown away: by the owner, or because nothing was said after the word."""
        if not typed:
            self._wakes.set(self._wake, became=self._wake_ends)
        self._on_cancelled(typed)

    def _on_cancelled(self, typed: bool) -> None:
        if self._asking is not None:
            self._asking.request_dropped()
        self._hub.publish("speech.cancelled", shortcut="dictate" if typed else "assistant")

    def _on_finished(self, text: str, typed: bool, from_chat: bool = False) -> None:
        """A recording ended: tell the listeners, and deliver a Mouse 4 request to its address.

        A message typed in the assistant window comes here too (`from_chat`), and goes out the same way,
        marked as typed: its spelling can be trusted.
        """
        shortcut = "dictate" if typed else "assistant"
        how = "typed" if from_chat else "spoken"
        if self._by_name and not typed and not from_chat:
            whole, call = text, self._listening.call
            place = call.written(whole)
            self._wakes.set(self._wake, written=place is not None, around=wake_log.few_words(whole, place))
            if self._answers_question(call.without(whole, said=True), typed, from_chat):
                return
            if self._ordinary_talk(whole):
                self._keep_back(whole)
                return
            text = call.without(text, said=self._listening.name is not None)  # "Phantom, stop talking" must arrive as "Stop talking"
            if calling.stops_listening(text):
                text = ""
                self._wake_ends = wake_log.SWITCHED_OFF
                self._post(lambda: self._settings.set("always_listening", False))
            elif not text:
                self._wake_ends = wake_log.EMPTY
        elif self._answers_question(text, typed, from_chat):
            return
        elif not typed and not from_chat:
            self._wake_ends = wake_log.EMPTY
        if not typed and not from_chat:
            self._wakes.set(self._wake, **({"became": wake_log.SENT, "text": text[:wake_log.MOST_TEXT]} if text else {"became": self._wake_ends}))
        self._deliver(text, shortcut, how, typed)

    def _answers_question(self, text: str, typed: bool, from_chat: bool) -> bool:
        """"Phantom, send it", or the same with the button, a moment after a request was held back: that one goes out, not these words."""
        if typed or from_chat or not self._asking_to_send(ANSWER_BY_WORD_SECONDS) or not calling.says_send(text):
            return False
        self._wakes.set(self._wake, became=wake_log.SENT, text=text)
        self._send_kept_back(self._asked_about, "a new request")
        return True

    def _deliver(self, text: str, shortcut: str, how: str, typed: bool = False) -> None:
        """Tells the listeners, and sends a request to its address."""
        url = self._settings.get("send_to").strip()
        if not typed and text:
            self._talked_at = time.monotonic()
            if self._asked_about:  # the owner went on: from here "send it" may mean something else
                self._no_question()
        if not typed and text:  # kept first: the program's board may come back with it at once
            self._store.add_message("you", text, how, unheard=not (self._hub.listeners or url))
        asked = self._asking.in_request(text, typed=how == "typed") if self._asking is not None and not typed else None
        body = self._hub.publish("speech.finished", shortcut=shortcut, text=text, input=how, **({"talk": asked.id} if asked else {}))
        if asked is not None:  # it follows as an event of its own, to those who listen to the live stream
            self._asking.send(asked)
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
        if self._talk is not None:  # what the owner says to Voice Hub is no talk between people
            self._talk.leave_out(True, only_microphone=True, earlier=self._spoken_before + self._settings.get("catch_before_ms") / 1000)
        request = self._shortcut() == "assistant"
        self._post(lambda: (self._waiting.spoke(), self._assistant.set_listening(request)))
        if self._settings.get("raise_mic_while_dictating"):
            self._mic_before = self._mic_seen
            self._set_mic(100)
        self._quiet.begin(self._settings.get("pause_media"), self._settings.get("mute_sound"))

    def _listen_stop(self) -> None:
        self._post(lambda: (self._waiting.spoke(), self._assistant.set_listening(False)))
        if self._talk is not None:
            self._talk.leave_out(False, only_microphone=True)
        self._quiet.end()
        if self._settings.get("raise_mic_while_dictating"):
            before = self._settings.get("mic_level") if self._settings.get("keep_mic_level") else self._mic_before
            if before is not None:
                self._set_mic(before)

    def _quit(self) -> None:
        log.info("Voice Hub was closed with Quit")  # without this line before a gap, something else ended it
        last_run.quit_normally(LOG_DIR)
        if self._dictation is not None:
            self._dictation.cancel()
            self._dictation.close()
        self._teaching.close()
        self._listening.stop()
        self._listening.pc.stop("the word")
        if self._cue is not None:
            self._cue.close()
        if self._talk is not None:
            self._talk.close()
            self._session_watch.stop()
        self._model_settings.flush()
        self._assistant.close()
        self._waiting.close()
        self._reload_timer.stop()
        self._devices_timer.stop()
        self._bridge.stop()
        self._memory.close()
        self._speaker.close()
        self._duck.end(wait=True)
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
            wanted = wanted if wanted in models else (models[0] if models else wanted)
            # The owner can speak at once: the model loads right after this, and the first sentence waits for it.
            # With a time chosen for it, it loads when it is first needed.
            time_chosen = self._memory.keep(SPEECH_MODELS[wanted].key) in model_memory.SECONDS if wanted in SPEECH_MODELS else False
            transcriber = Transcriber(wanted, self._settings.get("speech_options"), self._expected_words(),
                                      self._memory, load=False)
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
            on_cancelled=self._cancelled,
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
        if not time_chosen:
            transcriber.fallback = bool(self._settings.get("groq_fallback"))
            transcriber.chain = list(self._settings.get("speech_chain"))
            transcriber.load_early()

    def _first_input(self) -> None:
        """The owner was away and touches the mouse or the keyboard. From a hook, once."""
        self._waiting.away = False
        self._post(self._waiting.input_came)

    def _on_key_message(self, message, data) -> bool:
        # Runs inside the Windows keyboard hook, so it must return quickly.
        # Note: suppress_event() raises, so nothing after it runs.
        if self._waiting.away and not data.flags & LLKHF_INJECTED:  # a program that types is no owner
            self._first_input()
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
                if self._settings.get("talk_memory") and shortcuts.matches_key(self._settings.get("talk_button"), vk, mods):
                    self._swallow_keys.add(vk)
                    if "Alt" in mods or "Win" in mods:
                        self._post(shortcuts.tap_mask_key)
                    self._post(self._send_talk)
                    self._keys.suppress_event()
        # Escape while recording cancels the recording, and while the voice talks it stops the voice.
        # At any other time Escape is left alone.
        if data.vkCode == VK_ESCAPE and self._recording() and self._settings.get("escape_cancels"):
            if message in (WM_KEYDOWN, WM_SYSKEYDOWN):
                self._post(self._cancel)
            self._keys.suppress_event()  # the app in front does not see this Escape
        elif data.vkCode == VK_ESCAPE and self._talk is not None and self._talk.writing:
            if message in (WM_KEYDOWN, WM_SYSKEYDOWN):
                self._swallow_keys.add(vk)  # its key-up is hidden too
                self._talk.cancel()
            self._keys.suppress_event()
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
        if self._waiting.away and not data.flags & LLMHF_INJECTED:
            self._first_input()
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
            if self._settings.get("talk_memory") and shortcuts.matches_mouse(self._settings.get("talk_button"), number):
                self._swallow_mouse.add(number)
                self._post(self._send_talk)
                self._mouse.suppress_event()
        return True


def short_voice(voice: str) -> str:
    """"Groq (English): Austin (male)" -> "Groq Austin", for a heading."""
    source, name = split_voice(voice)
    return f"{source.partition(' (')[0]} {name.partition(' (')[0]}"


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


def _front_program() -> str:
    """Only the program the owner is working in. A title of a window can say too much for a list that is kept."""
    try:
        import psutil

        process_id = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(), ctypes.byref(process_id))
        return psutil.Process(process_id.value).name() if process_id.value else ""
    except Exception:
        return ""


def already_running() -> bool:
    """True when another copy of the app holds the lock. Two copies would fight over Mouse 5."""
    # A test copy with its own settings folder and port names itself, see AGENTS.md.
    name = watcher.app_lock(os.environ.get("VOICE_HUB_INSTANCE", ""))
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
    restarted = os.environ.pop(watcher.RESTARTED, "")  # not for the programs the app starts
    if already_running():
        if "--tray" in sys.argv[1:]:  # started by a program, not by hand: nobody waits for a window
            log.info("a second copy was started and ended at once: Voice Hub is running already")
            logging.shutdown()
            os._exit(0)
        ctypes.windll.user32.MessageBoxW(None, f"{APP_NAME} is already running. Look for its icon in the tray.", APP_NAME, 0x40)
        sys.exit(0)
    last_run.begin(LOG_DIR, "the watcher" if restarted else "")
    try:
        # So Windows shows this app's own icon in the taskbar, not Python's.
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("voice-hub.app")
        qt = QApplication(sys.argv[:1])
        qt.setApplicationName(APP_NAME)
        qt.setQuitOnLastWindowClosed(False)
        qt.commitDataRequest.connect(lambda _: last_run.ended_by(LOG_DIR, "Windows, at sign-out or shutdown"))
        # `--tab=Speaking` opens the window on that tab.
        tab = next((arg.split("=", 1)[1] for arg in sys.argv[1:] if arg.startswith("--tab=")), "")
        app = App(qt, start_hidden="--tray" in sys.argv[1:], open_tab=tab)  # noqa: F841 (must stay alive)
        watcher.say_ready()
        app.watch()
        if restarted:
            app.say_restarted(restarted)
        code = qt.exec()
        log.info("the window loop ended with code %s", code)
        logging.shutdown()
        # Leave at once: a helper thread that is slow to end must never keep a hidden copy
        # of the app alive, because that copy would block the next start.
        os._exit(code)
    except Exception:
        log.exception("the app stopped with an error")
        traceback.print_exc()  # the watcher reads it
        logging.shutdown()
        os._exit(1)  # a thread that is left must not keep a copy without a window alive


if __name__ == "__main__":
    main()
