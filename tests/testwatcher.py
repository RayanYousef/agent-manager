"""The watcher with real processes: what it starts again, what it leaves closed, and when it stops trying."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import watcher

# Stands in for app.py: takes the lock, writes the marker, says that it is up, and then ends in the way `how` names.
APP = """
import json, os, sys, time
sys.path.insert(0, {root!r})
import watcher
data = os.path.join(os.environ["LOCALAPPDATA"], "voice-hub")
marker = os.path.join(data, "running.json")
with open(os.path.join(data, "starts"), "a") as file: file.write(os.environ.get(watcher.RESTARTED, "") + "\\n")
how = open(os.path.join(data, "how")).read()
if how == "broken": raise SyntaxError("a bad line")
lock = watcher.Lock(watcher.app_lock(os.environ["VOICE_HUB_INSTANCE"])); lock.take()
json.dump({{"process": os.getpid()}}, open(marker, "w"))
watcher.say_ready()
if how == "ends": time.sleep(0.1); os._exit(7)
while not os.path.exists(os.path.join(data, "stop")): time.sleep(0.05)
os.remove(marker)
"""


class WatcherTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.data = self.folder / "voice-hub"
        self.data.mkdir()
        self.instance = f"-unittest-{uuid4().hex}"
        (self.folder / "app.py").write_text(APP.format(root=watcher.ROOT), "utf-8")
        self.how("stays")
        for name, value in (("ROOT", str(self.folder)), ("PAUSES", (0.05, 0.05, 0.05)), ("SIGN_OUT_SECONDS", 0.3)):
            self.enterContext(patch.object(watcher, name, value))
        self.made = watcher.Watcher(sys.executable, str(self.data), self.instance)
        self.told: list[str] = []
        self.thread = threading.Thread(target=lambda: self.told.append(self.made.run()), daemon=True)
        self.addCleanup(self.finish)

    def finish(self) -> None:
        (self.data / "stop").touch()
        if self.thread.ident is not None:
            self.thread.join(20)

    def how(self, what: str) -> None:
        (self.data / "how").write_text(what)

    @property
    def starts(self) -> list[str]:
        try:
            return (self.data / "starts").read_text().splitlines()
        except FileNotFoundError:
            return []

    @property
    def log(self) -> str:
        return (self.data / "app.log").read_text("utf-8")

    def until(self, what) -> None:
        end = time.monotonic() + 15
        while not what():
            self.assertLess(time.monotonic(), end, "waited too long")
            time.sleep(0.02)

    def up(self, count: int) -> None:
        self.until(lambda: len(self.starts) == count and watcher.held(watcher.app_lock(self.instance)) and self.process())

    def process(self) -> int:
        try:
            return json.loads((self.data / "running.json").read_text())["process"]
        except (OSError, ValueError):
            return 0

    def launch(self) -> subprocess.Popen:
        (self.data / "running.json").unlink(missing_ok=True)
        made = subprocess.Popen([sys.executable, "app.py"], cwd=self.folder, env={
            **os.environ, "LOCALAPPDATA": str(self.folder), "VOICE_HUB_INSTANCE": self.instance})
        self.until(self.process)
        return made

    def kill(self, process: int) -> None:
        os.kill(process, 9)

    def test_a_killed_one_comes_back_and_quit_stays_closed(self) -> None:
        first = self.launch()
        self.thread.start()
        old = self.process()
        self.kill(old)
        first.wait(5)
        self.until(lambda: self.process() not in (0, old))
        self.up(2)
        self.assertEqual(self.starts, ["", "was closed unexpectedly"])
        (self.data / "stop").touch()  # as Quit: the marker goes, then the process ends
        self.thread.join(10)
        self.assertEqual((self.told, len(self.starts)), ([""], 2))
        self.assertIn("closed with Quit", self.log)

    def test_it_stops_after_three_times(self) -> None:
        self.how("ends")
        self.launch().wait(5)
        self.thread.start()
        self.thread.join(20)
        self.assertEqual(len(self.starts), 1 + watcher.MOST)
        self.assertIn("It ended by itself again and again", self.told[0])
        self.assertIn("exit code 0x7", self.log)

    def test_a_code_error_is_named_in_plain_words(self) -> None:
        first = self.launch()
        self.thread.start()
        self.how("broken")
        self.kill(self.process())
        first.wait(5)
        self.thread.join(20)
        self.assertEqual(len(self.starts), 1 + watcher.MOST)
        self.assertIn("error in its program code", self.told[0])
        self.assertIn("SyntaxError: a bad line (app.py, line", self.told[0])

    def test_an_old_start_does_not_count(self) -> None:
        self.made.tries = [time.monotonic() - watcher.WITHIN - 1] * watcher.MOST
        first = self.launch()
        self.thread.start()
        self.kill(self.process())
        first.wait(5)
        self.up(2)

    def test_a_restart_by_the_script_makes_no_second_copy(self) -> None:
        first = self.launch()
        self.thread.start()
        with watcher.Lock(watcher.restart_lock(self.instance)):
            self.kill(self.process())
            first.wait(5)
            time.sleep(0.5)
            self.assertEqual(len(self.starts), 1)  # it waits for the script
            second = self.launch()
        time.sleep(0.5)
        self.assertEqual(self.starts, ["", ""])
        self.kill(self.process())  # and watches the new one
        second.wait(5)
        self.up(3)
        self.assertEqual(self.starts[-1], "was closed unexpectedly")

    def test_a_script_that_did_not_bring_it_back(self) -> None:
        first = self.launch()
        self.thread.start()
        with watcher.Lock(watcher.restart_lock(self.instance)):
            self.kill(self.process())
            first.wait(5)
        self.up(2)

    def test_a_script_that_was_ended_halfway_leaves_nothing_closed(self) -> None:
        """Also with the owner's switch off: that is about ends nobody asked for, not about a restart."""
        first = self.launch()
        (self.data / "settings.json").write_text('{"start_again": false}')
        self.thread.start()
        script = subprocess.Popen([sys.executable, "-c", f"""
import json, os, sys; sys.path.insert(0, {watcher.__file__.rpartition(os.sep)[0]!r}); import watcher, last_run; from pathlib import Path
watcher.Lock(watcher.restart_lock({self.instance!r})).take()
last_run.ended_by(Path({str(self.data)!r}), watcher.RESTART); os.kill({self.process()}, 9); os._exit(1)"""])
        script.wait(10)
        first.wait(5)
        self.up(2)

    def test_signing_out_starts_nothing(self) -> None:
        with patch.object(watcher, "SIGN_OUT_SECONDS", 600), patch.object(watcher.time, "sleep", side_effect=SystemExit) as sleep, \
                patch.object(watcher, "signing_out", return_value=True):
            (self.data / "running.json").write_text('{"process": 0}')
            with self.assertRaises(SystemExit):
                self.made.run()
        sleep.assert_called_once_with(600)
        (self.data / "running.json").write_text('{"process": 0, "reason": "Windows, at sign-out or shutdown"}')
        with patch.object(watcher.time, "sleep", side_effect=SystemExit), self.assertRaises(SystemExit):
            self.made.run()
        self.assertEqual(self.starts, [])

    def test_the_switch(self) -> None:
        first = self.launch()
        (self.data / "settings.json").write_text('{"start_again": false}')
        self.thread.start()
        self.kill(self.process())
        first.wait(5)
        self.thread.join(5)
        self.assertEqual((self.told, len(self.starts)), ([""], 1))

    def test_how_it_ended(self) -> None:
        self.assertEqual(watcher.how_it_ended(0xC0000005), "crashed")
        for code in (0, 1, 15, None):
            self.assertEqual(watcher.how_it_ended(code), "was closed unexpectedly")
        self.assertEqual(watcher.code_error("only a warning\n"), "")

    def test_ensure_starts_one_and_none_for_a_test_copy(self) -> None:
        with patch.object(watcher, "through_explorer", return_value="") as start, patch.dict(os.environ, VOICE_HUB_INSTANCE=self.instance):
            os.environ.pop("VOICE_HUB_WATCH", None)
            watcher.ensure(self.data)
            start.assert_not_called()
            os.environ["VOICE_HUB_WATCH"] = "1"
            with watcher.Lock(watcher._watcher_lock(self.instance)):
                watcher.ensure(self.data)
            start.assert_not_called()
            watcher.ensure(self.data)
            start.assert_called_once()
            (self.data / "settings.json").write_text('{"start_again": false}')
            watcher.ensure(self.data)
            start.assert_called_once()
            watcher.ensure(self.data, always=True)
            self.assertEqual(start.call_count, 2)


if __name__ == "__main__":
    unittest.main()
