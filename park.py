"""Evaluate the visible offers before the next phase settlement."""
import re

from weekly import Pause


def object_schema(fields):
    return {"type": "object", "properties": fields, "required": list(fields),
            "additionalProperties": False}


NUMBER = {"type": "integer"}
STRING = {"type": "string"}
KINDS = ("echo", "bonus", "skip", "advance", "open_recruit")
OPTION = object_schema({
    "name": STRING, "kind": {"enum": list(KINDS), "type": "string"},
    "trait": STRING, "daily": NUMBER, "immediate": NUMBER, "cost": NUMBER,
    "active_days": NUMBER, "x": NUMBER, "y": NUMBER,
    "fixed_special_tile": {"type": "boolean"},
})
PHASE = ("coupons", "target", "days", "board_daily", "vacancies")
PARK_SCHEMA = object_schema({
    "page": {"type": "string", "enum": ["board", "choice", "navigation", "unclear"]},
    **dict.fromkeys(PHASE, NUMBER),
    "owned_traits": {"type": "array", "items": STRING},
    "relics": {"type": "array", "items": STRING},
    "tree_level": NUMBER,
    "options": {"type": "array", "items": OPTION, "maxItems": 8},
})
PARK_PROMPT = """你是《幻梦游园·狂想》的画面读数员。只抄当前画面，不推荐，不计算，不猜测。
page=choice 声骸征聘或可比较的收益选择；board 棋盘日结经营；navigation 仅开始、确定、继续或必须拖放的过场；看不清、商店或非目标页面填 unclear。
coupons 当前用于本阶段目标的累计乐园券，target 阶段经营目标，days 剩余未结算天数（含今天尚未结算的那一次），board_daily 为现有全场合计日产，vacancies 可用空位。不清楚填 -1。
owned_traits 仅在场声骸的梦境属性，relics 仅已拥有的珍品名称。不要把候选或商店里的东西列为已拥有。
options 抄全体可点选项，灰色不可选、账号付费、刷新商店、要替换声骸的一律排除。按钮中心用原图像素 x,y。
kind=echo 声骸卡，bonus 确定的乐园券收益，skip 跳过，advance 明天或结算，open_recruit 可用的免费征聘机会。
name 抄卡名或按钮原文，trait 抄该候选的梦境属性。daily 为候选本身每日产券或明确的无条件每日增量；immediate 是立即确定的一次性乐园券；cost 只可为明确的局内乐园券费用；普通免费征聘和明确无该项效果时填0。
active_days 普通常驻填0，明确临时收益填生效天数。读不清或随机效果导致收益完全不明的数值填-1。不得将“概率、吞噬、换取、融合后”才得到的券填入立即收益。
tree_level 抄已装备的非定态光积树等级，不明填-1。fixed_special_tile 仅在确定候选声骸将在非空白梦块定身且daily是未计珍品的基础日产时填true；位置随机、预期移动或收益含珍品时填false。
skip/advance/open_recruit 的收益、费用和持续时间填0。其他货币或账号资源不能折算。"""


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def traits(names):
    return {s.strip().removesuffix("之梦") for s in names if isinstance(s, str)}


def pairing(trait, roster, relics):
    """Compatibility is a tie-breaker. Untriggered effects add no coupons."""
    if "窥猫镜域" in relics and (
        (trait == "换取" and "融合" in roster) or (trait == "融合" and "换取" in roster)
    ):
        return "窥猫镜域可让换取声骸参与融合"
    if "失序星仪" in relics and (
        (trait == "融合" and "吞噬" in roster) or (trait == "吞噬" and "融合" in roster)
    ):
        return "失序星仪可联动融合和吞噬"
    return ""


def choose_park(data, size, memory):
    """Return a button and explanation, or None for a non-strategic transition."""
    previous = memory.pop("recruit_board", {})
    if not isinstance(data, dict):
        raise Pause("经营页面读数不完整。")
    page = data.get("page")
    if page == "navigation":
        return None
    if page not in ("choice", "board"):
        raise Pause("无法辨认经营选择。")
    facts = {}
    for key in PHASE:
        value = data.get(key)
        if not integer(value, -1):
            raise Pause("经营页数值格式错误。")
        facts[key] = value
    # Only the choice opened from the immediately preceding board can inherit it.
    if page == "choice" and previous and all(
        facts[k] == -1 or previous[k] == -1 or facts[k] == previous[k] for k in PHASE
    ):
        for key in PHASE:
            if facts[key] == -1:
                facts[key] = previous[key]
    else:
        previous = {}
    coupons, target, days, board, spaces = (facts[k] for k in PHASE)
    if not all(isinstance(data.get(k), list) for k in ("options", "owned_traits", "relics")):
        raise Pause("无法读取经营候选或阵容。")
    roster = traits(data["owned_traits"] or previous.get("owned_traits", []))
    relics = {s for s in (data["relics"] or previous.get("relics", [])) if isinstance(s, str)}
    known = days >= 0 and coupons >= 0 and target > 0 and board >= 0
    horizon = 1 if days < 0 else days
    base = coupons + board * horizon if known else 0
    ranked = []
    for opt in data["options"]:
        if not isinstance(opt, dict) or not isinstance(opt.get("name"), str) or not opt["name"].strip():
            continue
        x, y = opt.get("x"), opt.get("y")
        if not (integer(x, 1) and integer(y, 1) and x < size[0] and y < size[1]):
            continue
        kind = opt.get("kind")
        if kind not in KINDS or not all(integer(opt.get(k)) for k in ("daily", "immediate", "cost", "active_days")):
            continue
        daily, now, cost, duration = (opt[k] for k in ("daily", "immediate", "cost", "active_days"))
        if cost and (coupons < cost):
            continue
        if kind in ("open_recruit", "skip", "advance") and any((daily, now, cost, duration)):
            continue
        if kind == "open_recruit":
            if page == "board" and spaces > 0 and days != 0:
                memory["recruit_board"] = {**facts, "owned_traits": list(roster), "relics": list(relics),
                                           "tree_level": data.get("tree_level", -1)}
                return opt, "有空位和免费征聘机会，先查看候选"
            continue
        if kind == "echo" and spaces == 0:
            continue
        tree = data.get("tree_level", -1)
        if tree == -1:
            tree = previous.get("tree_level", -1)
        tile_bonus = 0
        if (kind == "echo" and "非定态光积树" in relics and integer(tree, 1)
                and opt.get("fixed_special_tile") is True):
            tile_bonus = daily * tree // 5
            daily += tile_bonus
        recurring = daily if duration == 0 or duration > horizon else 0
        earned = daily * (min(horizon, duration) if duration else horizon)
        net = now - cost + earned
        total = base + net
        trait = opt.get("trait", "")
        synergy = ""
        if kind == "echo" and isinstance(trait, str):
            synergy = pairing(trait.strip().removesuffix("之梦"), roster, relics)
        meets = known and total >= target
        # Once current needs are covered, keep useful daily production for the next phase.
        if meets:
            score = (1, recurring, bool(synergy), total, -cost)
        else:
            score = (0, net, recurring, bool(synergy), -cost)
        if known:
            estimate = f"按现有日产 {board}、余 {days} 天估算 {total}/{target} 券"
        else:
            period = "下一次结算" if days < 0 else f"剩余 {days} 天"
            estimate = f"阶段读数不全，仅比较{period}的增量"
        why = f"{opt['name']}：立即 {now}，花费 {cost}，日收益贡献 {earned}，净增 {net}；{estimate}"
        if synergy:
            why += f"；{synergy}"
        if tile_bonus:
            why += f"；非定态光积树按固定梦块每日额外 {tile_bonus} 券估算"
        ranked.append((score, opt, why))
    if not ranked:
        raise Pause("未读到可比较的免费操作或乐园券收益数据。")
    _, selected, why = max(ranked, key=lambda item: item[0])
    return selected, why


def is_recruitment(rows):
    """Check both page labels before routing a card dialog to the planner."""
    labels = [s for s, x, y in rows]
    title = any(re.fullmatch(r"幻梦游园.{0,2}狂想", s) for s in labels)
    if not title or not {"声骸征聘", "乐园征聘"}.intersection(labels):
        return False
    return not any(re.search("消耗|支付|购买|星声|结晶波片|是否|取消|解锁", s) for s in labels)


def read_free_cards(rows):
    """Read labelled cards after is_recruitment has confirmed the dialog."""
    labels = [s for s, _, _ in rows]
    free_buttons = sorted((x, y) for s, x, y in rows if s == "免费征聘")
    buttons = sorted((x, y) for s, x, y in rows if s in ("选择", "选取")) or free_buttons
    if len(buttons) != len(free_buttons) or len(buttons) != sum(s.startswith("每日乐园券") for s in labels):
        return None
    if len(buttons) not in (2, 3) or max(y for x,y in buttons) - min(y for x,y in buttons) > 24:
        return None
    fields = {"coupons": "当前乐园券|已有乐园券", "target": "阶段目标|经营目标",
              "days": "剩余天数|剩余", "vacancies": "空位|空余位置", "board_daily": "全场日产|全场每日乐园券"}
    data = {"page": "choice", "relics": [], "owned_traits": [], "options": []}
    header_y = [y for s,x,y in rows if s in ("声骸征聘", "乐园征聘")]
    for key, names in fields.items():
        matches = [(m[1], y) for s,x,y in rows if (m := re.fullmatch(rf"(?:{names})[:：]?(\d+)天?", s))]
        values = {int(n) for n,y in matches}
        data[key] = next(iter(values)) if len(values) == 1 else -1
        header_y.extend(y for n,y in matches)
    columns = [[] for _ in buttons]
    for s, x, y in rows:
        col = min(range(len(buttons)), key=lambda i: abs(buttons[i][0] - x))
        if max(header_y) < y < buttons[col][1] - 6:
            columns[col].append((y, s))
    for (x, y), col in zip(buttons, columns):
        lines = [s for _, s in sorted(col)]
        if not lines or (buttons != free_buttons and "免费征聘" not in lines):
            return None
        name, *effects = lines
        if not re.fullmatch(r"[\w·・（）()]{2,20}", name):
            return None
        daily = immediate = duration = None
        trait = ""
        for s in effects:
            if m := re.fullmatch(r"每日乐园券[:：+]?(\d+)", s):
                if daily is not None:
                    return None
                daily = int(m[1])
            elif m := re.fullmatch(r"立即获得(\d+)(?:张)?乐园券", s):
                if immediate is not None:
                    return None
                immediate = int(m[1])
            elif m := re.fullmatch(r"持续(\d+)天", s):
                duration = int(m[1])
            elif re.fullmatch(r"(融合|换取|吞噬|递变|共通)之梦", s):
                trait = s
            elif s != "免费征聘":
                return None
        if daily is None:
            return None
        data["options"].append(dict(kind="echo", name=name, trait=trait, daily=daily,
                                    immediate=immediate or 0, active_days=duration or 0,
                                    cost=0, x=x, y=y))
    return data
