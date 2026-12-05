import unittest
from unittest.mock import patch

from PIL import Image

from park import choose_park, is_recruitment
from vision import observe
from weekly import Pause, Session


def offer(name, daily=0, **changes):
    item = dict(name=name, kind="echo", trait="", daily=daily, cost=0, immediate=0,
                active_days=0, x=120, y=200)
    return {**item, **changes}


def stage(*offers, **changes):
    return dict(dict(page="choice", coupons=40, target=100, days=1, board_daily=10,
                     vacancies=3, owned_traits=[], relics=[], options=list(offers)), **changes)


def decide(data, memory=None):
    return choose_park(data, (1000, 600), memory if memory is not None else {})


class ParkTests(unittest.TestCase):
    def test_same_offers_different_time_horizons(self):
        options = [offer("甲", 12), offer("乙", 2, immediate=20)]
        for days, expected, forecast in ((1, "乙", "72/100"), (4, "甲", "128/100")):
            selected, why = decide(stage(*options, days=days))
            self.assertEqual(selected["name"], expected)
            self.assertIn(forecast, why)

    def test_temporary_income_expires_and_price_is_deducted(self):
        short = offer("短效", 30, active_days=1, cost=8)
        steady = offer("常驻", 7)
        self.assertEqual(decide(stage(short, steady, days=4, target=1000))[0], steady)
        self.assertEqual(decide(stage(short, steady, days=1))[0], short)

    def test_meeting_quota_beats_long_term_income(self):
        urgent, slow = offer("即时", immediate=52), offer("增产", 45)
        self.assertEqual(decide(stage(urgent, slow))[0], urgent)

    def test_relic_pairing_only_with_correct_board_and_no_imaginary_income(self):
        neutral = offer("甲", 8)
        for relic, board_trait, candidate_trait in (("窥猫镜域", "融合", "换取"),
                                                     ("失序星仪", "吞噬", "融合")):
            candidate = offer("乙", 8, trait=candidate_trait + "之梦")
            config = stage(neutral, candidate, relics=[relic], owned_traits=[board_trait + "之梦"])
            selected, why = decide(config)
            self.assertEqual(selected, candidate)
            self.assertIn("58/100", why)
            self.assertIn(relic, why)
            self.assertEqual(decide({**config, "owned_traits": []})[0], neutral)

    def test_free_recruit_carries_board_only_into_immediate_choice(self):
        memory = {}
        open_card = offer("征聘", kind="open_recruit")
        tomorrow = offer("下一天", kind="advance")
        self.assertEqual(decide(stage(tomorrow, open_card, page="board", days=4), memory)[0], open_card)
        hidden = stage(offer("甲", 12), offer("乙", 2, immediate=20),
                       days=-1, coupons=-1, target=-1, board_daily=-1, vacancies=-1)
        self.assertEqual(decide(hidden, memory)[0]["name"], "甲")
        result, why = decide(hidden, memory)
        self.assertEqual(result["name"], "乙")
        self.assertIn("下一次结算", why)

    def test_tree_bonus_requires_confirmed_tile_level_and_ownership(self):
        neutral, fixed = offer("甲", 12), offer("乙", 10, fixed_special_tile=True)
        config = stage(neutral, fixed, relics=["非定态光积树"], tree_level=2)
        selected, why = decide(config)
        self.assertEqual(selected, fixed)
        self.assertIn("每日额外 4 券", why)
        for override in ({"tree_level": -1}, {"relics": []},
                         {"options": [neutral, {**fixed, "fixed_special_tile": False}]}):
            self.assertEqual(decide({**config, **override})[0], neutral)

    def test_full_board_unaffordable_and_bad_coordinates(self):
        skip = offer("跳过", kind="skip")
        self.assertEqual(decide(stage(skip, offer("候选", 100), vacancies=0))[0], skip)
        for candidate in [offer("超预算", 99, cost=41), offer("不可读", -1), offer("界外", 20, x=1000)]:
            with self.assertRaises(Pause):
                decide(stage(candidate))

    def test_ocr_dialog_with_payment_confirmation_does_not_shortcut(self):
        rows = [("幻梦游园·狂想", 80, 20), ("声骸征聘", 80, 45)]
        self.assertTrue(is_recruitment(rows))
        self.assertFalse(is_recruitment(rows + [("是否支付星声", 100, 60)]))

    def test_normal_vision_path_uses_planner_then_scales_click(self):
        first = dict(screen="park", action="play", risk=False, rewards="unknown",
                     points=-1, cap=-1, evidence="征聘", x=10, y=20, end_x=0, end_y=0)
        facts = stage(offer("甲", 12), offer("乙", 2, immediate=20, x=800, y=400))
        with patch("vision.screen_rows", return_value=[]), patch("vision.ask_frame", side_effect=[first, facts]):
            result = observe(Image.new("RGB", (2880, 1800)), "test", "")
        self.assertEqual((result["x"], result["y"]), (1600, 800))
        self.assertEqual(Session(in_park=True).step(result), "click")
        self.assertIn("乙", result["evidence"])
