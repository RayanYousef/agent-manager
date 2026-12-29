"""A tiny local web address that lets other programs make Voice Hub speak.

Only programs on this computer can reach it, and they must send the secret key.

    POST /speak       {"text": "Hello", "interrupt": false}  -> says the text; optional voice and speed, and
                                                                `speech` for one piece of a longer reply
    POST /phrases     {"phrases": ["On it."]}                -> keeps the sound of short phrases ready
    POST /stop                                               -> stops speaking
    GET  /status                                             -> {"speaking": true/false, ...}
    GET  /voices                                             -> the voices that can be used
    GET  /settings/shortcuts                                 -> the talk shortcuts in words, e.g. {"dictate": "Mouse 5",
                                                                "assistant": "Mouse 4", "assistant_enabled": true}
    GET  /events                                             -> live recording and playback events
    POST /synthesize  {"text": "Hello", "format": "mp3"}     -> the spoken text as a sound file
         optional: "voice" (a name from /voices), "speed" (1.0 = normal),
         "save_to" (a file path; the answer is then JSON with the path, not the sound itself)
         formats: wav, mp3, ogg, webm, m4a, flac (all but wav need ffmpeg)
    GET  /settings                                           -> the settings a program may change, and what each can be
    POST /settings    {"voice": "...", "keep_loaded": {"kokoro": "always"}}  -> changes them, at once
    GET  /models                                             -> the local models: loaded, loading, failed, and their size
    POST /models/load, /models/unload  {"model": "kokoro"}   -> loads or unloads one now
    POST /assistant/board  the tasks, questions and messages for the assistant window
    POST /assistant/words  {"words": [{"word": "AcmeLabs", "from": "you"}]}  -> words the speech model should expect
    POST /reviews  a list, questions, a report or a plan for the owner to answer in the review window
    GET, PUT, DELETE /reviews/{id}, POST /reviews/{id}/show, POST /reviews/{id}/fill,
    POST, DELETE /reviews/{id}/read-aloud  -> see docs/api.md and reviews.py

The key goes in the header `X-Voice-Key`.
"""
from __future__ import annotations

import hmac
import json
import logging
import io
import math
import queue
import shutil
import subprocess
import threading
import wave
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import numpy as np

import reviews
from assistant_board import clean_about, clean_name
from events import EventHub
from names import APP_NAME
from read_aloud import for_the_ear
from ready_phrases import clean_phrases
from remote_control import Refused
from speaker import Speaker, current_name, voice_names

log = logging.getLogger("speak-server")

HOST = "127.0.0.1"
MAX_BODY = 200_000
MAX_BOARD = 8_000_000  # the whole board with every text in it
MAX_REVIEW = 2_000_000

# Sound formats: (media type, ffmpeg options). wav needs no ffmpeg.
FORMATS = {
    "wav": ("audio/wav", None),
    "mp3": ("audio/mpeg", ["-f", "mp3", "-b:a", "128k"]),
    "ogg": ("audio/ogg", ["-f", "ogg", "-c:a", "libvorbis"]),
    "webm": ("audio/webm", ["-f", "webm", "-c:a", "libopus"]),
    "m4a": ("audio/mp4", ["-f", "ipod", "-c:a", "aac", "-movflags", "frag_keyframe+empty_moov"]),
    "flac": ("audio/flac", ["-f", "flac"]),
}


def encode(samples: np.ndarray, rate: int, format_: str) -> bytes:
    """Turns raw sound into the bytes of a sound file."""
    plain = io.BytesIO()
    with wave.open(plain, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes())
    options = FORMATS[format_][1]
    if options is None:
        return plain.getvalue()
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise FileNotFoundError("ffmpeg is needed for this format and was not found; use wav")
    done = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", *options, "pipe:1"],
        input=plain.getvalue(), capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if done.returncode != 0 or not done.stdout:
        raise RuntimeError(done.stderr.decode("utf-8", "replace")[-300:] or "ffmpeg failed")
    return done.stdout


def start(speaker: Speaker, port: int, key: str, hub: EventHub, shortcuts=lambda: {},
          on_spoken=lambda text, about: None, assistant=None, control=None,
          review_store: reviews.ReviewStore | None = None) -> ThreadingHTTPServer:
    """`shortcuts` returns the talk shortcuts in words, for GET /settings/shortcuts.

    `on_spoken` gets the text of every accepted POST /speak and what it is about, on the server's thread. For a piece
    of a longer reply it gets the whole reply so far.
    `assistant` is the AssistantStore that takes the board and the words; without it those addresses are unknown.
    `control` is the Control for the settings and the loaded models; without it those addresses are unknown.
    `review_store` takes the requests for the review window; without it those addresses are unknown.
    """
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args) -> None:  # keep the console quiet
            pass

        def _reply(self, status: int, body: dict) -> None:
            data = json.dumps(body).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _allowed(self) -> bool:
            # A web page in a browser always sends Origin; local programs do not.
            if self.headers.get("Origin"):
                self._reply(403, {"error": "requests from web pages are not accepted"})
                return False
            if not hmac.compare_digest(self.headers.get("X-Voice-Key", ""), key):
                self._reply(401, {"error": "missing or wrong X-Voice-Key"})
                return False
            return True

        def do_GET(self) -> None:
            if not self._allowed():
                return
            if self.path == "/status":
                self._reply(200, {"speaking": speaker.speaking, "available": speaker.available,
                                  "voice": speaker.voice, "event_listeners": hub.listeners,
                                  "reading": review_store.reading if review_store is not None else None})
            elif self.path == "/voices":
                self._reply(200, {"selected": speaker.voice, "voices": voice_names()})
            elif self.path == "/settings/shortcuts":
                self._reply(200, shortcuts())
            elif control is not None and self.path == "/settings":
                self._control(control.settings)
            elif control is not None and self.path == "/models":
                self._control(control.models)
            elif self.path == "/events":
                self._stream_events()
            elif not self._review("GET"):
                self._reply(404, {"error": "unknown address"})

        def do_PUT(self) -> None:
            if self._allowed() and not self._review("PUT"):
                self._reply(404, {"error": "unknown address"})

        def do_DELETE(self) -> None:
            if self._allowed() and not self._review("DELETE"):
                self._reply(404, {"error": "unknown address"})

        def _review(self, method: str) -> bool:
            """A request for the review window. False when the address is not one of those."""
            if review_store is None or reviews.ADDRESS.match(self.path) is None:
                return False
            body: dict | None = None
            if method != "GET" and (method != "DELETE" and reviews.ADDRESS.match(self.path)["more"] != "/show" or self.headers.get("Content-Length", "0") != "0"):
                try:
                    body = self._read_body(MAX_REVIEW)
                except ValueError as error:  # also broken JSON and broken text
                    self._reply(400, {"error": f"{error}. The format is in docs/api.md."})
                    return True
            try:
                answer = reviews.handle(review_store, method, self.path, body)
            except Exception:
                log.exception("a request for the review window failed")
                answer = 500, {"error": f"{APP_NAME} could not take it. See app.log."}
            self._reply(*(answer or (404, {"error": "unknown address"})))
            return True

        def _stream_events(self) -> None:
            """Keeps the connection open and writes one line per event (server-sent events)."""
            listener = hub.subscribe()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                while True:
                    try:
                        body = listener.get(timeout=15)
                        self.wfile.write(f"event: {body['event']}\ndata: {json.dumps(body)}\n\n".encode("utf-8"))
                    except queue.Empty:
                        self.wfile.write(b": still here\n\n")  # keeps the connection alive
                    self.wfile.flush()
            except OSError:
                pass  # the listener went away
            finally:
                hub.unsubscribe(listener)

        def _read_body(self, most: int = MAX_BODY) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= most:
                self.close_connection = True  # what was not read must not be taken for the next request
                raise ValueError("empty or too large")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("not a JSON object")
            return body

        def _read_json(self) -> dict:
            body = self._read_body()
            if not str(body.get("text", "")).strip():
                raise ValueError("no text")
            return body

        def _assistant(self, take) -> None:
            """Hands a board or a word list to the assistant window, or says what is wrong with it."""
            try:
                take(self._read_body(MAX_BOARD))
            except ValueError as error:  # also broken JSON and broken text
                self._reply(400, {"error": f"{error}. The format is in docs/api.md."})
            except Exception:
                log.exception("could not take what the program sent")
                self._reply(500, {"error": f"{APP_NAME} could not take it. See app.log."})
            else:
                self._reply(200, {"ok": True})

        def _control(self, work, *arguments) -> None:
            """Answers with what `work` returns, or says what is wrong."""
            try:
                body = work(*arguments)
            except Refused as error:
                self._reply(error.status, {"error": str(error)})
            except Exception:
                log.exception("a request for the settings or the models failed")
                self._reply(500, {"error": f"{APP_NAME} could not do it. See app.log."})
            else:
                self._reply(200, body)

        def _change(self) -> None:
            try:
                body = self._read_body()
            except ValueError as error:  # also broken JSON
                self._reply(400, {"error": f"{error}. The format is in docs/api.md."})
                return
            self._control({"/settings": control.change, "/models/load": control.load, "/models/unload": control.unload}[self.path], body)

        def _keep_ready(self) -> None:
            try:
                body = self._read_body()
                phrases, voice = clean_phrases(body), body.get("voice")
                voice = current_name(voice) if isinstance(voice, str) else voice
                if voice is not None and voice not in voice_names():
                    raise ValueError(f"unknown voice: {voice!r}. Choose a name from GET /voices")
            except ValueError as error:  # also broken JSON
                self._reply(400, {"error": f"{error}. The format is in docs/api.md."})
                return
            self._reply(200, {"ok": True, "phrases": len(phrases), "ready": speaker.ready.want(phrases, voice)})

        def _synthesize(self) -> None:
            try:
                body = self._read_json()
                format_ = str(body.get("format", "wav")).lower()
                if format_ not in FORMATS:
                    raise ValueError(f"format must be one of {', '.join(FORMATS)}")
                speed = None if body.get("speed") is None else float(body["speed"])
            except Exception as error:
                self._reply(400, {"error": f"send JSON like {{\"text\": \"Hello\", \"format\": \"mp3\"}} ({error})"})
                return
            try:
                log.info("a program asked for a sound file: voice %s, %d letters", body.get("voice") or "as chosen", len(str(body["text"])))
                samples, rate = speaker.render(for_the_ear(str(body["text"])), body.get("voice"), speed)
                data = encode(samples, rate, format_)
                if body.get("save_to"):
                    target = Path(str(body["save_to"])).expanduser()
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                    self._reply(200, {"ok": True, "path": str(target), "seconds": round(len(samples) / rate, 2), "bytes": len(data)})
                    return
            except Exception as error:
                log.exception("could not make the sound file")
                self._reply(500, {"error": str(error)})
                return
            self.send_response(200)
            self.send_header("Content-Type", FORMATS[format_][0])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Voice-Seconds", str(round(len(samples) / rate, 2)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            if not self._allowed():
                return
            if self.path == "/synthesize":
                self._synthesize()
                return
            if self.path == "/stop":
                speaker.stop()
                self._reply(200, {"ok": True})
                return
            if self.path == "/phrases":
                self._keep_ready()
                return
            if control is not None and self.path in ("/settings", "/models/load", "/models/unload"):
                self._change()
                return
            if assistant is not None and self.path == "/assistant/board":
                self._assistant(assistant.set_board)
                return
            if assistant is not None and self.path == "/assistant/words":
                self._assistant(assistant.set_words)
                return
            if self._review("POST"):
                return
            if self.path != "/speak":
                self._reply(404, {"error": "unknown address"})
                return
            try:
                body = self._read_json()
                text = for_the_ear(str(body["text"]).strip())
                voice = body.get("voice")
                speed = body.get("speed")
                about = clean_about(body)
                reply = clean_name(body, "speech")
                show_only, aloud = body.get("show_only", False), body.get("aloud", False)
                if not isinstance(show_only, bool) or not isinstance(aloud, bool):
                    raise ValueError("show_only and aloud must be true or false")
                if show_only and aloud:
                    raise ValueError("show_only and aloud exclude each other")
                if speed is not None:
                    if isinstance(speed, bool):
                        raise ValueError("speed must be a positive number")
                    try:
                        speed = float(speed)
                    except (ValueError, TypeError, OverflowError):
                        raise ValueError("speed must be a positive number") from None
                    if not math.isfinite(speed) or speed <= 0:
                        raise ValueError("speed must be a positive number")
            except Exception as error:
                self._reply(400, {"error": f"send JSON like {{\"text\": \"Hello\"}} ({error})"})
                return
            if isinstance(voice, str):
                voice = current_name(voice)
            if voice is not None and voice not in voice_names():
                self._reply(400, {"error": f"Unknown voice: {voice!r}. Choose a name from GET /voices."})
                return
            if not speaker.available:
                self._reply(503, {"error": "the voice model is not installed"})
                return
            speech_id = uuid4().hex
            sentences = speaker.say(text, interrupt=bool(body.get("interrupt", False)),
                                    voice=voice, speed=speed, speech_id=speech_id, about=about, reply=reply, show_only=show_only, aloud=aloud)
            if reply and not sentences:
                self._reply(200, {"ok": True, "sentences": 0, "dropped": True})  # the owner stopped this reply
                return
            if sentences:
                try:
                    on_spoken(speaker.so_far(reply) or text if reply else text, about)
                except Exception:
                    log.exception("could not pass the spoken text on")
            self._reply(200, {"ok": True, "sentences": sentences, "speech_id": speech_id})

    server = ThreadingHTTPServer((HOST, port), Handler)
    threading.Thread(target=server.serve_forever, name="speak-server", daemon=True).start()
    log.info("speak address ready on http://%s:%d", HOST, port)
    return server
