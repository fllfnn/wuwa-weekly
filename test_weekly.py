import unittest

from weekly import Pause, Session
from vision import explicit_completion


def read(screen, action, points=-1, cap=-1, rewards="unknown", risk=False):
    return dict(screen=screen, action=action, points=points, cap=cap, rewards=rewards, risk=risk)


class WeeklyTests(unittest.TestCase):
    def setUp(self):
        self.session = Session()

    def test_play_then_claim_and_verify(self):
        observations = [
            (read("world", "guide"), "f2"),
            (read("guide", "weekly_tab"), "click"),
            (read("weekly", "enter_park", 3200, 6000, "locked"), "click"),
            (read("park", "play"), "click"),
            (read("park", "drag"), "drag"),
            (read("result", "back_to_weekly"), "click"),
            (read("weekly", "claim", 6000, 6000, "claimable"), "click"),
            (read("reward_popup", "dismiss_reward"), "click"),
            (read("weekly", "inspect", 6000, 6000, "all_claimed"), "wait"),
            (read("weekly", "inspect", 6000, 6000, "all_claimed"), "done"),
        ]
        for obs, expected in observations:
            self.assertEqual(self.session.step(obs), expected)

    def test_partial_rewards_before_next_game(self):
        for points in (1000, 2400, 4800):
            self.assertEqual(self.session.step(read("weekly", "claim", points, 6000, "claimable")), "click")
            self.assertEqual(self.session.step(read("weekly", "enter_park", points, 6000, "locked")), "click")
            self.assertEqual(self.session.step(read("result", "back_to_weekly")), "click")

    def test_full_but_unclear_claims(self):
        with self.assertRaises(Pause):
            self.session.step(read("weekly", "inspect", 6000, 6000, "unknown"))

    def test_no_growth_two_rounds(self):
        start = read("weekly", "enter_park", 0, 6000, "locked")
        for _ in range(2):
            self.session.step(start)
            self.session.step(read("result", "back_to_weekly"))
        with self.assertRaises(Pause):
            self.session.step(start)

    def test_guardrails(self):
        for obs in (read("park", "play"), read("reward_popup", "dismiss_reward"),
                    read("world", "guide", risk=True), read("weekly", "claim", -1, 6000, "claimable"),
                    read("weekly", "enter_park", 9000, 6000, "locked"), read("unknown", "play")):
            with self.subTest(obs=obs), self.assertRaises(Pause):
                Session().step(obs)

    def test_full_on_start(self):
        obs = read("weekly", "inspect", 4200, 4200, "all_claimed")
        self.assertEqual(self.session.step(obs), "wait")
        self.assertEqual(self.session.step(obs), "done")

    def test_no_reentry_from_settlement(self):
        self.session.step(read("weekly", "enter_park", 0, 6000, "locked"))
        self.session.step(read("result", "back_to_weekly"))
        with self.assertRaises(Pause):
            self.session.step(read("park", "play"))

    def test_week_changed(self):
        self.session.step(read("weekly", "enter_park", 2000, 6000, "locked"))
        with self.assertRaises(Pause):
            self.session.step(read("weekly", "enter_park", 0, 6000, "locked"))

    def test_explicit_reward_label(self):
        text = "周度游历\n本周游历值 6000 / 6000\n周度奖励：全部已领取"
        self.assertEqual(explicit_completion(text)["rewards"], "all_claimed")
        for wrong in (text.replace("6000 /", "5000 /"), text.replace("全部已领取", "领取"),
                      text.replace("周度奖励", "上周奖励"), text.replace("周度游历", "先约电台")):
            self.assertIsNone(explicit_completion(wrong))
