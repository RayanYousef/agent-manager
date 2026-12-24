"""The app's settings, kept in a small file so they survive a restart."""
from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger("settings")

DEFAULTS = {
    "speech_model": "Parakeet (more accurate, English)",  # the model that turns speech into text
    "speech_options": {},  # what the owner changed per speech model, see speech_options.py: {"whisper-large-v3-turbo": {"beam_size": 5}}
    "type_live": True,  # type while speaking; False types everything once when dictation stops
    "show_indicator": True,
    "show_words": True,  # show the heard words under the sign on top of the screen
    "stop_delay_ms": 500,  # keep the microphone open briefly after a normal stop; 0 turns this off
    "sign_place": "Top centre",  # one of overlay.PLACES
    "sign_locked": False,  # locked: the sign cannot be dragged and mouse clicks pass through it
    "sign_x": -100000,  # where the sign was dragged to; this value means "top centre"
    "sign_y": -100000,
    "escape_cancels": True,  # Escape while recording throws the recording away
    "escape_stops_voice": True,  # Escape while the voice talks stops it
    "voice_loudness": 300,  # percent of the voice model's own level, up to 1000
    "lower_others": True,  # turn other programs down while the voice talks
    "others_volume": 20,  # how loud they sound next to the voice, in percent
    "ignore_short": True,  # a recording stopped almost at once is a mistake: do not process it
    "short_seconds": 0.7,  # how short "almost at once" is
    "keep_last_sound": True,  # keep the sound of the last recording, to examine a bad result
    "pause_media": True,
    "mute_sound": True,
    "catch_before_ms": 750,  # sound kept from just before the click, so the first word is not cut; 0 is off
    "start_sound": True,  # a short tone when recording starts
    "voice_output": "Speak out loud",  # or "Show on screen, no sound" or "Speak and show"
    "voice_muted": False,  # the reply box's Voice off: speech plays at volume 0
    "caption_place": "Top right",  # where the assistant's small view appears, one of assistant_window.PLACES
    "caption_x": -100000,  # where it was dragged to, used with "Where I dropped it"
    "caption_y": -100000,
    "assistant_full": [],  # place and size of the assistant's full view: x, y, width, height
    "assistant_character": "",  # a folder in assets/characters; empty: the first one found; "none": no character
    "assistant_effects": True,  # the character and its lights move
    "assistant_words": True,  # the assistant's list of words helps the speech model
    "caption_seconds": -1,  # how long a reply stays: -1: time to read it; else seconds. Never shorter than the voice
    "caption_auto_close": True,  # False: a reply stays until the owner closes it (once saved as caption_seconds 0)
    "groq_fallback": True,  # a voice or speech model fails: go down the fallback order (the chains below)
    # The voices tried in order when the one a reply asks for cannot be used (speaker.DEFAULT_VOICE_CHAIN).
    "voice_chain": ["Groq (English): Austin (male)", "Kokoro: Michael (American, male)"],
    # The speech models tried after the chosen one; empty: the first local model.
    "speech_chain": [],
    "groq_at_end": True,  # Groq dictation: one request when recording stops, not one per sentence
    "microphone": "",  # the microphone to use, by name; empty: the Windows default one
    "mic_level": 100,  # the microphone volume the user wants, 0 to 100
    "keep_mic_level": True,  # put the volume back when something else changes it
    "raise_mic_while_dictating": True,  # 100% while recording
    "voice": "Kokoro: Bella (American, female)",  # the voice used for speaking
    "voice_by_source": {},  # the voice last used in each source, e.g. {"Kokoro": "Heart (American, female)"}
    "arabic_auto": False,  # Arabic text is read by `arabic_voice`, whatever voice is chosen
    "arabic_voice": "Supertonic (Arabic): Voice 1 (male)",
    "voice_speed": 100,  # percent of normal speed
    "speak_port": 47800,  # other programs send text to speak to this local port
    "assistant_shortcut": True,  # the request shortcut is on: it records a request that is sent out, not typed
    "dictate_button": {"mouse": 5},  # the dictation shortcut, see shortcuts.py
    "request_button": {"mouse": 4},  # the request shortcut, see shortcuts.py
    "send_to": "",  # web address that gets the finished Mouse 4 request; empty = only the live stream
    "speak_key": "",  # secret those programs must send; made on first start
}


class Settings:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._values = dict(DEFAULTS)
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            for key, default in DEFAULTS.items():
                if key in saved:
                    try:
                        self._values[key] = type(default)(saved[key])
                    except (ValueError, TypeError):  # one bad value must not cost the others
                        log.warning("the saved setting %s is not usable, using its default", key)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError):
            log.exception("the settings file could not be read, using the defaults")

    def get(self, key: str):
        return self._values[key]

    def set(self, key: str, value) -> None:
        self._values[key] = type(DEFAULTS[key])(value)
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(self._values, indent=2), encoding="utf-8")
        except OSError:
            log.exception("the settings file could not be saved")
