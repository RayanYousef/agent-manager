"""A run that ended without Quit is named at the next start, and a restart by a script waits for an owed reply."""
from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import last_run

spec = importlib.util.spec_from_file_location("restart", Path(__file__).resolve().parent.parent / "tools" / "restart.py")
restart = importlib.util.module_from_spec(spec)
spec.loader.exec_module(restart)


class LastRunTest(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.file = self.folder / last_run.NAME
        clean = patch.dict(os.environ)
        clean.start()
        self.addCleanup(clean.stop)
        for mark in last_run.AGENT_MARKS:
            os.environ.pop(mark, None)

    def begin(self) -> str:
        with self.assertLogs("last-run", "INFO") as seen:
            last_run.begin(self.folder)
        return "\n".join(seen.output)

    def test_first_start_and_start_after_quit_say_nothing_about_before(self) -> None:
        self.assertNotIn("run before", self.begin())
        last_run.quit_normally(self.folder)
        self.assertFalse(self.file.exists())
        self.assertNotIn("run before", self.begin())
        last_run.quit_normally(self.folder)
        last_run.quit_normally(self.folder)  # twice does no harm

    def test_a_run_that_vanished_is_a_warning(self) -> None:
        self.begin()
        said = self.begin()
        self.assertIn("WARNING", said)
        self.assertIn("WITHOUT Quit", said)

    def test_an_end_on_purpose_names_the_reason_once(self) -> None:
        self.begin()
        last_run.ended_by(self.folder, "tools/restart.py")
        said = self.begin()
        self.assertIn("was ended by tools/restart.py", said)
        self.assertNotIn("WARNING", said)
        self.assertIn("WITHOUT Quit", self.begin())  # the reason belonged to the run before only

    def test_a_restart_of_the_pc_is_no_warning(self) -> None:
        self.begin()
        with patch.object(last_run.psutil, "boot_time", return_value=time.time() + 60):
            said = self.begin()
        self.assertIn("the PC was started again since", said)
        self.assertNotIn("WARNING", said)

    def test_a_broken_file_does_not_stop_the_start(self) -> None:
        for broken in ("", "[1]", "{"):
            self.file.write_text(broken, "utf-8")
            self.assertIn("WITHOUT Quit", self.begin())
            self.assertEqual(os.getpid(), json.loads(self.file.read_text("utf-8"))["process"])

    def test_a_start_from_an_agents_session_is_a_warning(self) -> None:
        self.assertNotIn("agent", self.begin())
        os.environ["AI_AGENT"] = "1"
        self.assertIn("ended when that session closes", self.begin())
        self.assertIn("agent", json.loads(self.file.read_text("utf-8"))["by"])


class RestartTest(unittest.TestCase):
    ASKED = "2026-12-25 22:00:57,171 INFO dictation: recording ended: 6 s of sound, mode send only"
    SPOKEN = "2026-12-25 22:01:21,147 INFO duck: turning 9 other programs down to 20% while the voice talks"

    def owed(self, lines: list[str], seconds: float) -> bool:
        asked = time.mktime(time.strptime(self.ASKED[:19], "%Y-%m-%d %H:%M:%S"))
        return restart.reply_owed(lines, asked + seconds)

    def test_waits_for_the_reply_to_a_spoken_request(self) -> None:
        self.assertTrue(self.owed([self.ASKED], 30))
        self.assertFalse(self.owed([self.ASKED, self.SPOKEN], 30))
        self.assertTrue(self.owed([self.SPOKEN.replace("22:01:21", "22:00:40"), self.ASKED], 30))
        self.assertFalse(self.owed([self.ASKED], 300))
        self.assertFalse(self.owed([], 0))

    def test_two_restarts_at_once_start_one_copy(self) -> None:
        new = SimpleNamespace(create_time=lambda: time.time() + 1)
        with (patch.object(restart, "alone", return_value=True), patch.object(restart, "running", return_value=[new]),
              patch.object(restart.watcher, "through_explorer") as explorer, patch("builtins.print")):
            restart.main()
        explorer.assert_not_called()

    def test_the_second_restart_waits_for_the_first(self) -> None:
        name, order = f"voice-hub-test-{os.getpid()}", []
        held, go_on = threading.Event(), threading.Event()

        def first() -> None:
            restart.alone(name)
            held.set()
            go_on.wait(5)
            order.append("first ended")  # and with its thread the lock

        def second() -> None:
            restart.alone(name)
            order.append("second goes on")

        threads = [threading.Thread(target=first), threading.Thread(target=second)]
        threads[0].start()
        held.wait(5)
        threads[1].start()
        time.sleep(0.2)
        self.assertEqual(order, [])
        go_on.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(order, ["first ended", "second goes on"])

    def test_changes_nothing_when_explorer_cannot_start_it_again(self) -> None:
        with patch.object(restart.watcher, "through_explorer", return_value="no desktop"), \
                patch.object(restart, "broken", return_value=""), \
                patch.object(restart, "alone", return_value=True), patch.object(restart, "running") as running:
            old = running.return_value = [MagicMock(create_time=lambda: 1.0)]
            with self.assertRaises(SystemExit):
                restart.main()
        old[0].terminate.assert_not_called()


    def test_changes_nothing_when_the_code_is_broken(self) -> None:
        with patch.object(restart, "alone", return_value=True), patch.object(restart, "broken", return_value="SyntaxError"), \
                patch.object(restart, "running") as running:
            old = running.return_value = [MagicMock(create_time=lambda: 1.0)]
            with self.assertRaisesRegex(SystemExit, "nothing was changed: SyntaxError"):
                restart.main()
        old[0].terminate.assert_not_called()

    def test_a_request_that_the_word_began_is_not_cut_off(self) -> None:
        now = time.time()
        line = lambda ago, text: f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(now - ago))},000 INFO {text}"
        heard = "always-listening: the word was heard: starting a request"
        ended = "dictation: recording ended: 19 s of sound, mode send only"
        self.assertTrue(restart.word_heard([line(200, ended), line(60, heard)], now))
        self.assertTrue(restart.word_heard([line(5, "always-listening: the word was recognised by its sound (how sure: 2.5)")], now))
        self.assertFalse(restart.word_heard([line(60, heard), line(40, ended)], now))
        self.assertTrue(restart.word_heard([line(60, heard), line(40, ended), line(30, heard)], now))
        self.assertFalse(restart.word_heard([line(400, heard)], now))  # it was cancelled
        self.assertFalse(restart.word_heard([line(5, ended)], now))

    def test_the_app_is_ended_only_when_a_watcher_could_bring_it_back(self) -> None:
        """This script can be ended together with its session, between the end of the app and the new start."""
        def run(ensure: str, there: bool) -> tuple[MagicMock, MagicMock, str]:
            old = MagicMock(create_time=lambda: 1.0)
            with patch.object(restart, "alone", return_value=True), patch.object(restart, "broken", return_value=""), \
                    patch.object(restart, "GUARD_SECONDS", 0), patch.object(restart, "wait_for_quiet", return_value=True), \
                    patch.object(restart, "running", return_value=[old]), patch.object(restart.last_run, "ended_by"), \
                    patch.object(restart.psutil, "wait_procs", return_value=([], [old])), \
                    patch.object(restart.watcher, "through_explorer", return_value=""), \
                    patch.object(restart.watcher, "watching", return_value=there), \
                    patch.object(restart.watcher, "ensure", return_value=ensure) as asked, self.assertRaises(SystemExit) as ended:
                restart.main()
            return old, asked, str(ended.exception)
        for ensure, there in (("no desktop", False), ("", False)):
            old, _asked, said = run(ensure, there)
            old.terminate.assert_not_called()
            self.assertIn("nothing was changed", said)
        old, asked, _said = run("", True)
        old.terminate.assert_called_once()
        asked.assert_called_once_with(restart.DATA, always=True)

    def test_a_copy_from_another_folder_is_named_and_nothing_is_started(self) -> None:
        with patch.object(restart, "alone", return_value=True), patch.object(restart, "broken", return_value=""), patch.object(restart, "running", return_value=[]), \
                patch.object(restart.watcher, "through_explorer", return_value="") as explorer, patch.object(restart, "ask", return_value={}):
            with self.assertRaises(SystemExit) as ended:
                restart.main()
        self.assertIn("from another folder", str(ended.exception))
        self.assertEqual([call.args for call in explorer.call_args_list], [()], "only looked whether Explorer is there")

    def test_the_app_ended_while_it_waited(self) -> None:
        with patch.object(restart, "busy", side_effect=OSError), patch.object(restart, "running", return_value=[]):
            self.assertTrue(restart.wait_for_quiet())


if __name__ == "__main__":
    unittest.main()
