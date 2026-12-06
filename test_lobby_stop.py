import ctypes as ct
from contextlib import ExitStack
from PIL import Image
import sys
import threading
import time
import unittest
from unittest.mock import patch

from run import StopKey, read_while_running
from vision import observe, park_lobby
from weekly import Pause, Session


ROWS = [("幻梦游园·狂想", 215, 61), ("本周游园", 1126, 145),
        ("关卡目标", 950, 213), ("关卡环境", 950, 296), ("开始游戏", 1295, 838)]


class LobbyTests(unittest.TestCase):
    def test_transition_then_lobby_uses_fresh_frame_without_model(self):
        memory = {"lobby_deadline": time.monotonic() + 12}
        image = Image.new("RGB", (1440, 900))
        rows = [("·幻梦游园。狂想", 215, 61), *ROWS[1:]]
        with patch("vision.screen_rows", side_effect=[[], rows]), patch("vision.ask_frame") as model:
            loading = observe(image, "test", "", memory)
            lobby = observe(image, "test", "", memory)
            model.assert_not_called()
        self.assertEqual((loading["screen"], loading["action"]), ("loading", "wait"))
        self.assertEqual(lobby["action"], "start_park")
        self.assertNotIn("lobby_deadline", memory)

    def test_loading_grace_expires_into_normal_recognition(self):
        memory = {"lobby_deadline": time.monotonic() - 1}
        view = dict(screen="unknown", action="pause", risk=True, rewards="unknown",
                    points=-1, cap=-1, x=0, y=0, end_x=0, end_y=0, evidence="弹窗")
        with patch("vision.screen_rows", return_value=[]), patch("vision.ask_frame", return_value=view) as model:
            result = observe(Image.new("RGB", (800, 600)), "test", "", memory)
            model.assert_called_once()
        self.assertTrue(result["risk"])
        self.assertNotIn("lobby_deadline", memory)

    def test_resume_from_lobby_without_model(self):
        with patch("vision.screen_rows", return_value=ROWS), patch("vision.ask_frame") as model:
            view = observe(Image.new("RGB", (2560, 1600)), "test", "")
        model.assert_not_called()
        self.assertEqual((view["action"], view["x"], view["y"]), ("start_park", 2302, 1490))
        for session in (Session(), Session(in_park=True)):
            self.assertEqual(session.step(view), "click")
            self.assertTrue(session.in_park)
        self.assertEqual(Session(in_park=True, returning=True).step(view), "esc")

    def test_ambiguous_lobby_does_not_start(self):
        for rows in (ROWS[1:], ROWS[:-1], ROWS + [("取消", 500, 250)],
                     ROWS + [("开始游戏", 1100, 800)]):
            self.assertIsNone(park_lobby((1440, 900), rows))
        view = park_lobby((1440, 900), ROWS)
        with self.assertRaises(Pause):
            Session().step({**view, "lobby_verified": False})


class StopTests(unittest.TestCase):
    def test_wait_does_not_block_on_slow_reader(self):
        started, release = threading.Event(), threading.Event()

        def slow():
            started.set()
            release.wait(3)
            return "late"

        def stop():
            if started.is_set():
                raise Pause("F8")

        begin = time.monotonic()
        try:
            with self.assertRaisesRegex(Pause, "F8"):
                read_while_running(slow, stop)
            self.assertLess(time.monotonic() - begin, 1)
        finally:
            release.set()

    def test_reader_failure_is_propagated(self):
        def fail():
            raise ValueError("read error")
        with self.assertRaisesRegex(ValueError, "read error"):
            read_while_running(fail, lambda: None)

    @unittest.skipUnless(sys.platform == "win32", "Windows hotkey test")
    def test_windows_hotkey_message_interrupts_reader(self):
        release = threading.Event()
        with ExitStack() as resources:
            try:
                hotkey = resources.enter_context(StopKey())
            except Pause:
                self.skipTest("Global F8 is unavailable on this Windows desktop")
            thread_id = ct.windll.kernel32.GetCurrentThreadId()

            def slow():
                if not ct.windll.user32.PostThreadMessageW(thread_id, 0x0312, 1, 0x77 << 16):
                    raise RuntimeError("WM_HOTKEY delivery failed")
                release.wait(3)

            begin = time.monotonic()
            try:
                with self.assertRaisesRegex(Pause, "F8"):
                    read_while_running(slow, hotkey.check)
                self.assertLess(time.monotonic() - begin, 1)
            finally:
                release.set()
