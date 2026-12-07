import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from park_ui import template
from vision import observe, stage_goal
from weekly import Pause, Session


class ParkUITests(unittest.TestCase):
    def screen(self, parts):
        image = Image.new("RGB", (1440, 900))
        for name, position in parts:
            image.paste(template(name), position)
        return image

    def test_final_stage_success_has_confirm_button(self):
        frame = self.screen([("won", (655, 305)), ("loss_ok", (857, 563))])
        with patch("vision.ask_frame", side_effect=AssertionError("unexpected model fallback")):
            view = observe(frame, "test", "")
        self.assertEqual((Session().step(view), view["x"], view["y"]), ("click", 889, 580))
        self.assertIn("目标已完成", view["evidence"])

    def test_success_summary_returns_to_weekly_from_fresh_session(self):
        frame = self.screen([("result_success", (811, 214)), ("result_home", (908, 717))])
        session = Session()
        with patch("vision.ask_frame", side_effect=AssertionError("unexpected model fallback")):
            view = observe(frame, "test", "")
        self.assertEqual((view["action"], session.step(view)), ("back_to_weekly", "click"))
        self.assertTrue(session.returning)

    def test_read_event_choices_at_actual_row_positions(self):
        event = self.screen([("event", (808, 174))])
        rows = [("获得随机1只金色稀有度的乐园声骸", 769, 286),
                ("获得随机3只紫色稀有度乐园声骸", 758, 359),
                ("你对此不感兴趣", 674, 432), ("确认", 1077, 551)]
        memory = {}
        with patch("vision.screen_rows", return_value=rows), patch("vision.ask_frame") as model:
            view = observe(event, "test", "", memory)
            self.assertEqual(view["y"], 286)
            event.paste(template("event_ok"), (1044, 533))
            self.assertEqual(observe(event, "test", "", memory)["y"], 551)
            model.assert_not_called()
        rows[0] = ("消耗乐园券", 768, 286)
        with patch("vision.screen_rows", return_value=rows):
            self.assertEqual(observe(event, "test", "", {})["y"], 432)

    def test_lossless_live_board_heading_uses_same_control_as_saved_preview(self):
        board = self.screen([("next_day", (1225, 784)), ("blessing_ready", (221, 682))])
        with Image.open(Path(__file__).with_name("testdata") / "raw_board_heading.png") as heading:
            board.paste(heading, (48, 32))
        with patch("vision.ask_frame", side_effect=AssertionError("unexpected model fallback")):
            view = observe(board, "test", "")
        self.assertEqual((view["action"], view["x"], view["y"]), ("board_control", 260, 722))

    def test_stage_goal_ocr_only_resumes_and_rejects_ambiguous_confirmation(self):
        rows = [("下乐园阶段1/7目标", 725, 237), ("请完成当前阶段目标", 720, 317),
                ("+本阶段天数", 467, 400), ("+本阶段乐园收益目标", 512, 453),
                ("+本阶段通关奖励", 489, 506), ("确认", 720, 580)]
        with patch("vision.screen_rows", return_value=rows), patch("vision.ask_frame") as model:
            view = observe(Image.new("RGB", (2560, 1600)), "test", "", {"stage_deadline": 1e12})
        model.assert_not_called()
        self.assertEqual((view["x"], view["y"]), (1280, 1031))
        self.assertEqual(Session().step(view), "click")
        for extra in [("取消", 800, 580), ("确认", 850, 600)]:
            self.assertIsNone(stage_goal((1440, 900), rows + [extra]))

    def test_board_into_cards_and_confirmation(self):
        memory = {}
        state = Session()
        board = self.screen([("board", (52, 34)), ("next_day", (1225, 784))])
        card_parts = [("skip", (817, 722)), ("hide", (639, 817)), ("echo", (824, 233)),
                      ("recommend", (851, 170))]
        with patch("vision.ask_frame") as model, patch("vision.screen_rows") as ocr:
            for image, expected in [(board, (1300, 804)), (self.screen(card_parts), (720, 262)),
                                    (self.screen(card_parts + [("confirm_choice", (1083, 722))]), (1108, 738))]:
                view = observe(image, "test", "", memory)
                self.assertEqual((view["x"], view["y"]), expected)
                self.assertEqual(state.step(view), "click")
            model.assert_not_called()
            ocr.assert_not_called()
        with self.assertRaises(Pause):
            Session().step({**view, "control_verified": False})

    def test_unrecommended_cards_compare_visible_base_income(self):
        cards = self.screen([("skip", (817, 722)), ("hide", (639, 817)),
                             ("echo", (484, 233)), ("echo", (824, 233))])
        rows = [("数值。2", 110, 38), ("数值、18", 110, 113)]
        with patch("vision.screen_rows", return_value=rows), patch("vision.ask_frame") as model:
            view = observe(cards, "test", "")
        model.assert_not_called()
        self.assertEqual(view["x"], 720)
        self.assertIn("基础日产 18", view["evidence"])

    def test_animation_after_advancing_day_waits_for_a_new_frame(self):
        memory = {"control_deadline": 1e12}
        with patch("vision.screen_rows", return_value=[]), patch("vision.ask_frame") as model:
            view = observe(Image.new("RGB", (1440, 900)), "test", "", memory)
        model.assert_not_called()
        self.assertEqual(Session(in_park=True).step(view), "wait")

    def test_result_animation_then_lobby_preserves_return_to_weekly(self):
        memory = {"transition_from": "result", "return_deadline": 1e12}
        result = self.screen([("result_rows", (601, 420)), ("result_home", (908, 717))])
        lobby = self.screen([("lobby_title", (120, 44)), ("lobby_start", (1246, 823)),
                             ("lobby_close", (1336, 27))])
        session = Session(in_park=True, returning=True)
        with patch("vision.screen_rows", return_value=[]), patch("vision.ask_frame") as model:
            for frame in (result, Image.new("RGB", result.size)):
                view = observe(frame, "test", "", memory, returning=True)
                self.assertEqual(session.step(view), "wait")
            view = observe(lobby, "test", "", memory, returning=True)
            self.assertEqual((session.step(view), view["action"]), ("click", "back_to_weekly"))
            self.assertNotIn("return_deadline", memory)
            model.assert_not_called()

    def test_endless_mode_explanation_shifts_result_table(self):
        result = self.screen([("result_rows", (601, 385)), ("result_home", (908, 717))])
        with patch("vision.ask_frame", side_effect=AssertionError("unexpected model fallback")):
            view = observe(result, "test", "")
        self.assertEqual((view["screen"], view["action"]), ("result", "back_to_weekly"))
        self.assertEqual(Session().step(view), "click")
