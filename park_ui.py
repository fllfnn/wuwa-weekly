"""Recognize stable controls observed in the 16:10 weekly park client."""
from functools import lru_cache
import io
from pathlib import Path
import re

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat


@lru_cache(maxsize=None)
def template(name):
    with Image.open(Path(__file__).with_name("ui") / (name + ".png")) as im:
        return im.convert("RGB")


def matches(frame, name, x, y, tolerance=15):
    sample = template(name)
    crop = frame.crop((x, y, x + sample.width, y + sample.height))
    return max(ImageStat.Stat(ImageChops.difference(crop, sample)).mean) < tolerance


def ui_reference_frame(frame):
    """Match the JPEG sampling used when collecting the 1440×900 UI templates."""
    if frame.size != (1440, 900):
        return frame
    buffer = io.BytesIO()
    frame.save(buffer, format="JPEG", quality=91, subsampling=2)
    buffer.seek(0)
    with Image.open(buffer) as reference:
        return reference.convert("RGB")


def card_income(frame, offsets, read_text):
    if not read_text:
        return {}
    sheet = Image.new("RGB", (300, 75*len(offsets)), "white")
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 52)
    except OSError:
        return {}
    for row, offset in enumerate(offsets):
        digits = frame.crop((479+offset, 283, 522+offset, 313)).convert("L")
        mask = digits.point(lambda v: 255 if v > 227 else 0)
        columns, _ = mask.getprojection()
        ink = "".join("1" if value else "0" for value in columns).rstrip("0")
        # The ticket icon sits to the left of single digits. Exclude it from OCR.
        for gap in re.finditer("0{6,}", ink):
            mask.paste(0, (0, 0, gap.end(), mask.height))
        mask = mask.resize((86, 60))
        ImageDraw.Draw(sheet).text((10, 75*row), "数值", font=font, fill="black")
        sheet.paste("black", (150, 75*row), mask)
    values = {}
    for label, _, y in read_text(sheet):
        row = y // 75
        m = re.fullmatch(r"数值\D{0,3}(\d{1,3})", label)
        if m and 0 <= row < len(offsets):
            values[offsets[row]] = int(m[1])
    return values


def event_option(frame, read_text):
    if not read_text:
        return None
    rows = read_text(frame)
    if not any(s == "确认" and 1010 < x < 1140 and 520 < y < 580 for s, x, y in rows):
        return None
    options = [(s, y) for s, x, y in rows if 570 < x < 1190 and 255 < y < 508]
    skip = [y for s, y in options if s == "你对此不感兴趣"]
    if len(skip) != 1:
        return None
    labels = [s.replace("的乐园", "乐园") for s, y in sorted(options, key=lambda opt: opt[1])]
    if labels == ["获得随机1只金色稀有度乐园声骸", "获得随机3只紫色稀有度乐园声骸", "你对此不感兴趣"]:
        return min(y for _, y in options), "获得一只随机金色乐园声骸"
    return skip[0], "选择「你对此不感兴趣」"


def park_controls(frame, memory, read_text=None, returning=False):
    if frame.size != (1440, 900):
        return None
    def decision(action, x, y, why):
        return dict(screen="park", action=action, control_verified=True, risk=False,
                    points=-1, cap=-1, rewards="unknown", x=x, y=y, end_x=0, end_y=0,
                    evidence=why)

    if (matches(frame, "lobby_title", 120, 44) and matches(frame, "lobby_start", 1246, 823)
            and matches(frame, "lobby_close", 1336, 27)):
        if returning:
            return decision("back_to_weekly", 1353, 44, "从狂想大厅返回周度游历")
        return {**decision("start_park", 1294, 839, "开始本周游园"), "lobby_verified": True}
    # The additional endless-mode explanation moves the score table upward.
    if matches(frame, "result_home", 908, 717) and (
            matches(frame, "result_success", 811, 214) or
            any(matches(frame, "result_rows", 601, y) for y in (420, 385))):
        return {**decision("back_to_weekly", 954, 733, "整局已结算，点击返回主页"),
                "screen": "result", "result_verified": True}
    if matches(frame, "obtained", 684, 232) and matches(frame, "dismiss", 655, 791):
        return {**decision("dismiss_reward", 720, 805, "奖励已到账，点击空白处继续"),
                "screen": "reward_popup"}
    if matches(frame, "stage_lost", 584, 303) and matches(frame, "loss_ok", 857, 563):
        return decision("board_control", 889, 580, "阶段收益目标未完成，确认并查看本局游历值")
    if matches(frame, "won", 655, 305):
        if matches(frame, "new_stage", 832, 565):
            return decision("board_control", 889, 580, "本阶段收益目标已完成，进入新阶段")
        if matches(frame, "loss_ok", 857, 563):
            return decision("board_control", 889, 580, "本阶段收益目标已完成，确认结算")
    if matches(frame, "shop", 249, 82) and matches(frame, "close_shop", 1148, 84):
        return decision("board_control", 1175, 98, "关闭乐园商店，继续本阶段")
    if (matches(frame, "goal", 617, 303) and matches(frame, "goal_fields", 423, 383)
            and matches(frame, "goal_ok", 688, 565)):
        return decision("board_control", 720, 580, "确认乐园阶段目标说明")
    if matches(frame, "event", 808, 174):
        if matches(frame, "free_relic", 595, 272) and matches(frame, "decline_second", 595, 346):
            target, label = 285, "获得珍品道具「布倒翁」"
        elif matches(frame, "decline_event", 595, 479):
            target, label = 494, "选择「你对此不感兴趣」"
        else:
            option = event_option(frame, read_text)
            if not option:
                return None
            target, label = option
        if memory.get("event_choice") == label and matches(frame, "event_ok", 1044, 533):
            return decision("board_control", 1075, 551, "确认奇缘异遇：" + label)
        memory["event_choice"] = label
        return decision("board_control", 1075, target, "奇缘异遇：" + label)
    if matches(frame, "board", 52, 34) and matches(frame, "next_day", 1225, 784, 25):
        memory.pop("card_column", None)
        memory.pop("event_choice", None)
        if matches(frame, "blessing_ready", 221, 682, 12):
            return decision("board_control", 260, 722, "棋盘有一次阶段祝福，查看效果")
        return decision("board_control", 1300, 804, "经营棋盘：进入下一天")
    if matches(frame, "use_blessing", 138, 670) and matches(frame, "blessing_name", 110, 390):
        return decision("board_control", 187, 683, "使用本阶段的美梦一瞬祝福")
    if not (matches(frame, "skip", 817, 722) and matches(frame, "hide", 639, 817, 23)):
        return None
    offsets = (0, 340, 680)
    echo = [i for i in offsets if (matches(frame, "echo", 484+i, 233, 37)
                                    or matches(frame, "echo_gold", 484+i, 233, 24)
                                    or matches(frame, "echo_gold", 485+i, 232, 24))]
    if not echo:
        return None
    if matches(frame, "confirm_choice", 1083, 722):
        if memory.get("card_column") in offsets or any(matches(frame, "tick", 503+i, 582, 28) for i in echo):
            return decision("board_control", 1108, 738, "已选中声骸且确认按钮亮起，加入棋盘")
        return None
    recommended = [i for i in echo if matches(frame, "recommend", 511+i, 170, 32)]
    candidates = recommended or echo
    values = card_income(frame, candidates, read_text) if len(candidates) > 1 else {}
    offset = max(candidates, key=lambda i: values.get(i, -1))
    memory["card_column"] = offset
    reason = "有游戏推荐标记" if recommended else "已识别为声骸"
    if offset in values:
        reason += f"，卡面基础日产 {values[offset]}"
    return decision("board_control", 380+offset, 262, f"征聘第 {offset//340+1} 张卡（{reason}）")


def tier_states(frame):
    if frame.size != (1440, 900) or not matches(frame, "weekly_card", 196, 356, 23):
        return None
    states = []
    for offset in range(0, 960, 160):
        if matches(frame, "ready_chest", 519+offset, 795, 22) and matches(frame, "red_dot", 552+offset, 773, 33):
            states.append("ready")
        elif matches(frame, "claimed_chest", 518+offset, 791, 32):
            states.append("claimed")
        elif matches(frame, "locked_chest", 514+offset, 795, 23):
            states.append("locked")
        else:
            return None
    return states
