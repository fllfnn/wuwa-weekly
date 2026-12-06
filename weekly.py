"""Decision rules for the Weekly Activity page. No Windows or model dependency."""
from dataclasses import dataclass


class Pause(RuntimeError):
    pass


SCREENS = ("world", "guide", "weekly", "park", "result", "reward_popup", "loading", "unknown")
ACTIONS = ("guide", "weekly_tab", "enter_park", "start_park", "confirm_stage", "board_control", "play", "drag", "back_to_weekly",
           "claim", "dismiss_reward", "wait", "inspect", "pause")
REWARDS = ("claimable", "all_claimed", "locked", "unknown")


@dataclass
class Session:
    in_park: bool = False
    returning: bool = False
    claimed_popup: bool = False
    last_points: int | None = None
    last_cap: int | None = None
    stalled_rounds: int = 0
    completed_read: tuple | None = None

    def step(self, view):
        screen, action = view["screen"], view["action"]
        if screen != "weekly":
            self.completed_read = None
        if screen == "unknown" or view["risk"] or action == "pause":
            raise Pause("画面不明确或涉及账号资源，请人工检查。")
        if screen == "loading" and action == "wait":
            return "wait"
        if screen == "reward_popup" and self.claimed_popup and action == "dismiss_reward":
            return "click"
        self.claimed_popup = False
        if screen == "result" and action == "back_to_weekly" and view.get("result_verified") is True:
            self.in_park = self.returning = True
            return "click"
        if (screen == "park" and action == "board_control"
                and view.get("control_verified") is True and not self.returning):
            self.in_park = True
            return "click"
        if (screen == "park" and action == "confirm_stage"
                and view.get("stage_verified") is True and not self.returning):
            self.in_park = True
            return "click"
        if screen == "park" and action == "start_park" and view.get("lobby_verified") is True:
            if self.returning:
                return "esc"
            self.in_park = True
            return "click"
        if screen in ("guide", "world"):
            if self.in_park:
                self.returning = True
            if screen == "guide" and action == "weekly_tab":
                return "click"
            if screen == "world" and action == "guide":
                return "f2"
        if screen == "weekly":
            points, cap = view["points"], view["cap"]
            if type(points) is not int or type(cap) is not int or not 0 <= points <= cap or cap <= 0:
                raise Pause("无法读取本周游历值和上限。")
            if self.last_cap is not None and (cap != self.last_cap or points < self.last_points):
                raise Pause("周度进度发生倒退或上限变化，请检查是否跨周或识别有误。")
            if self.in_park:
                self.stalled_rounds = self.stalled_rounds + 1 if points == self.last_points else 0
            self.in_park = self.returning = False
            self.last_points, self.last_cap = points, cap
            reward = view["rewards"]
            if points == cap and reward == "all_claimed" and action == "inspect":
                if self.completed_read == (points, cap):
                    return "done"
                self.completed_read = (points, cap)
                return "wait"
            self.completed_read = None
            if reward == "claimable" and action == "claim":
                self.claimed_popup = True
                return "click"
            if self.stalled_rounds >= 2:
                raise Pause("连续两局游历值未增长。")
            if points < cap and reward == "locked" and action == "enter_park":
                self.in_park = True
                return "click"
        if self.in_park:
            if screen == "result" and action == "back_to_weekly":
                self.returning = True
                return "click"
            if screen == "park":
                if self.returning and action == "back_to_weekly":
                    return "click"
                if not self.returning and action in ("play", "drag"):
                    return "drag" if action == "drag" else "click"
        raise Pause(f"页面和操作不匹配：{screen} / {action}。")
