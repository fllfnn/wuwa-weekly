import unittest
from unittest.mock import patch
from PIL import Image
from vision import observe


class WeeklyTrackTests(unittest.TestCase):
    def setUp(self):
        self.frame = Image.new("RGB", (2560, 1600))
        self.rows = [("周度游历", 479, 105), ("丨幻梦游园", 239, 371),
                     ("千道门扉的异想", 690, 371), ("游历值", 308, 826)]
        self.rows.extend((str(1000*i), 318+i*160, 827) for i in range(1, 7))

    def test_zero_progress_routes_to_park_without_model(self):
        with patch("vision.screen_rows", return_value=self.rows), patch("vision.read_gold_count", return_value=0), patch("vision.ask_frame") as model:
            view = observe(self.frame, "test", "")
            model.assert_not_called()
        self.assertEqual((view["action"], view["points"], view["cap"]), ("enter_park", 0, 6000))
        self.assertEqual((view["x"], view["y"]), (425, 660))

    def test_earned_reward_requires_visible_claim(self):
        from vision import weekly_track
        with patch("vision.read_gold_count", return_value=2000):
            frame = self.frame.resize((1440, 900))
            self.assertIsNone(weekly_track(frame, self.rows))
            action = weekly_track(frame, self.rows + [("一键领取", 1250, 850)])
            self.assertEqual((action["action"], action["x"]), ("claim", 1250))

    def test_unclear_progress_incomplete_track_or_overlay(self):
        from vision import weekly_track
        frame = self.frame.resize((1440, 900))
        for points, rows in [(None, self.rows), (6001, self.rows), (0, self.rows[:-1]),
                             (0, self.rows + [("取消", 500, 340)])]:
            with self.subTest(points=points), patch("vision.read_gold_count", return_value=points):
                self.assertIsNone(weekly_track(frame, rows))
