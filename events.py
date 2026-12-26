"""Sends what happens in the app out to other programs.

Two ways to receive an event:
- listen: a program keeps a connection open to GET /events and gets every event as it happens;
- be called: the app posts finished speech to a web address set in the settings.

Events (JSON):
    {"event": "listening.started",  "shortcut": "dictate" | "assistant"}
    {"event": "speech.sentence",    "shortcut": ..., "text": "one sentence"}
    {"event": "speech.finished",    "shortcut": ..., "text": "the whole recording", "input": "spoken" | "typed"}
    {"event": "talk.recent",        "id": ..., "asked": "voice" | "key", "text": ..., ...}   the last moments of talk, see docs/api.md
    {"event": "assistant.action",   "action": ..., ...}   a button in the assistant window, see docs/api.md
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
import urllib.request

log = logging.getLogger("events")


class EventHub:
    def __init__(self) -> None:
        self._listeners: set[queue.Queue] = set()
        self._lock = threading.Lock()
        self.on_listeners = lambda count: None  # called when a program starts or stops listening

    def _tell(self) -> None:
        try:
            self.on_listeners(len(self._listeners))
        except Exception:
            log.exception("the listener for listeners failed")

    def subscribe(self) -> queue.Queue:
        listener: queue.Queue = queue.Queue(maxsize=200)
        with self._lock:
            self._listeners.add(listener)
        self._tell()
        return listener

    def unsubscribe(self, listener: queue.Queue) -> None:
        with self._lock:
            self._listeners.discard(listener)
        self._tell()

    @property
    def listeners(self) -> int:
        return len(self._listeners)

    def publish(self, event: str, **fields) -> dict:
        body = {"event": event, "time": time.time(), **fields}
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener.put_nowait(body)
            except queue.Full:  # a listener that stopped reading must not block the app
                self.unsubscribe(listener)
        return body


def post(url: str, body: dict, key: str, on_result=lambda ok, detail: None) -> None:
    """Posts `body` as JSON to `url` in the background and reports how it went."""

    def run() -> None:
        try:
            request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST")
            request.add_header("Content-Type", "application/json")
            request.add_header("X-Voice-Key", key)  # lets the receiver check it is really this app
            with urllib.request.urlopen(request, timeout=10) as response:
                on_result(True, f"delivered ({response.status})")
        except Exception as error:
            log.warning("could not deliver to %s: %s", url, error)
            on_result(False, str(error))

    threading.Thread(target=run, name="event-post", daemon=True).start()
