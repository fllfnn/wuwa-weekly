"""Read the game client through a local Ollama vision model."""
import base64
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from urllib import error, request

from PIL import Image, ImageDraw, ImageFont

from park import PARK_PROMPT, PARK_SCHEMA, choose_park, is_recruitment, read_free_cards
from park_ui import park_controls, tier_states, ui_reference_frame
from weekly import ACTIONS, REWARDS, SCREENS, Pause


API = "http://127.0.0.1:11434"
local = request.build_opener(request.ProxyHandler({}))
cpu_models = set()


class IncompleteReply(ValueError):
    """The local server responded without a usable decision."""


def ollama_ready():
    try:
        with local.open(API + "/api/version", timeout=1) as reply:
            data = json.load(reply)
        return isinstance(data, dict) and bool(data.get("version"))
    except (OSError, ValueError):
        return False


def start_ollama():
    if ollama_ready():
        return
    executable = shutil.which("ollama")
    if not executable and sys.platform == "win32":
        installed = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/Ollama/ollama.exe"
        if installed.is_file():
            executable = str(installed)
    if not executable:
        raise Pause("无法连接本机 Ollama，也未找到 ollama 程序。请先安装并打开 Ollama。")
    print("正在启动本机 Ollama，首次识别可能需要一些时间……", flush=True)
    address = API.removeprefix("http://")
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(
            [executable, "serve"], env=dict(os.environ, OLLAMA_HOST=address),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if ollama_ready():
                return
            if process.poll() is not None:
                # Another launcher may have won the race to bind this port.
                for _ in range(3):
                    time.sleep(.4)
                    if ollama_ready():
                        return
                errors.seek(max(0, errors.seek(0, os.SEEK_END) - 8192))
                lines = errors.read().decode("utf-8", "replace").splitlines()
                detail = next((s for s in reversed(lines) if re.search(
                    r"error|fail|denied|listen tcp|bind:", s, re.I) and "env=" not in s), "")
                raise Pause(f"Ollama 启动进程已退出（退出码 {process.returncode}，{address}）。{detail[:500]}")
            time.sleep(.25)
        raise Pause(f"Ollama 进程 {process.pid} 仍在运行，等待 60 秒后 {address} 的版本接口仍未就绪。")


def read_decision(response):
    try:
        packet = json.load(response)
    except (ValueError, UnicodeError) as exc:
        raise IncompleteReply("服务响应不是完整 JSON") from exc
    if not isinstance(packet, dict):
        raise IncompleteReply("服务响应缺少消息")
    if packet.get("error"):
        raise Pause(f"Ollama 推理失败：{packet['error']}")
    if packet.get("done") is False:
        raise IncompleteReply("Ollama 未返回已完成的推理结果")
    if packet.get("done_reason") == "length":
        raise IncompleteReply("模型输出达到长度上限")
    message = packet.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise IncompleteReply("模型返回了空内容")
    content = content.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, re.DOTALL | re.IGNORECASE)
    try:
        decision = json.loads(fence[1] if fence else content)
    except ValueError as exc:
        raise IncompleteReply("模型输出不是完整 JSON") from exc
    if not isinstance(decision, dict):
        raise IncompleteReply("模型输出缺少决策对象")
    return decision


def request_decision(req, model, *, timeout=45):
    for attempt in range(2):
        try:
            with local.open(req, timeout=timeout) as response:
                return read_decision(response)
        except error.HTTPError as exc:
            if exc.code == 404:
                raise Pause(f"本机 Ollama 找不到模型 {model}。请先运行 ollama pull {model}") from exc
            details = exc.read(2048).decode(errors="replace")
            raise Pause(f"Ollama 返回 HTTP {exc.code}：{details}") from exc
        except error.URLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise IncompleteReply(f"模型请求等待 {timeout} 秒超时") from exc
            if not isinstance(exc.reason, ConnectionRefusedError) or attempt:
                raise Pause(f"无法连接本机 Ollama（{API}）：{exc.reason}") from exc
            start_ollama()
        except TimeoutError as exc:
            raise IncompleteReply(f"模型请求等待 {timeout} 秒超时") from exc


def model_response(req, model):
    if model not in cpu_models:
        try:
            return request_decision(req, model)
        except IncompleteReply as exc:
            print(f"Ollama：{exc}。正在用 CPU 重新识别同一画面……", flush=True)
    body = json.loads(req.data)
    options = body.setdefault("options", {})
    options["num_gpu"] = 0
    options.setdefault("num_predict", 512)
    fallback = request.Request(req.full_url, data=json.dumps(body).encode(), headers=req.headers)
    try:
        decision = request_decision(fallback, model, timeout=110)
    except IncompleteReply as exc:
        raise Pause(f"CPU 识别也未取得有效结果（{exc}）。本步已停止。") from exc
    cpu_models.add(model)
    return decision


def enum(values):
    return {"type": "string", "enum": list(values)}


fields = {
    "screen": enum(SCREENS), "risk": {"type": "boolean"}, "action": enum(ACTIONS),
    "rewards": enum(REWARDS), "points": {"type": "integer"}, "cap": {"type": "integer"},
    "evidence": {"type": "string"},
}
for key in ("x", "y", "end_x", "end_y"):
    fields[key] = {"type": "integer"}
SCHEMA = {"type": "object", "properties": fields, "required": list(fields),
          "additionalProperties": False}

PROMPT = """你观察《鸣潮》Windows 简中客户端，只处理索拉指南→周度游历→幻梦游园·狂想。
只依据当前截图。任务是累积本周游历值到界面显示的满值并领取全部档位。不要进入千道门扉、电台或普通幻梦游园。
输出 screen/action，以及对应按钮中心的截图像素坐标 x,y（左上原点），拖动终点 end_x,end_y，其他坐标填0。
world 大世界/guide 按F2。guide 指南或日常页/weekly_tab 点周常。weekly 是真实周度游历总览。
weekly 页读取本周实际 points 和最终档 cap，只读屏，不推算；读不清填-1。其他页两者填-1。
weekly 页只要有可领取的档位就用 rewards=claimable,action=claim，点可领图标或一键领取。
全部档位有领取标记且已满时 all_claimed/inspect；还有未解锁档且当前无待领取时 locked/enter_park，点幻梦游园·狂想入口。
看不清领取状态用 unknown/pause。reward_popup 是刚领取周度奖励的物品展示，dismiss_reward 点关闭。
park 包含狂想关卡入口、经营、招募、指挥、奇遇及阶段间选择；play 点下一步或选项，drag 仅用于游戏明确要求拖动。
遇到免费声骸征聘、经营选择或每日结算页，填 park/play。具体候选由下一步经营读数比较。
result 仅指整局已结束的最终结算（含失败），back_to_weekly 选择返回，勿直接开新局。
若上下文标明正在返回，park 选界面里的返回按钮。等加载用 loading/wait。
任何购买、星声、结晶波片、账号材料消耗、陌生弹窗或非目标玩法，risk=true 或 unknown/pause。
evidence 用简短中文给出屏幕上支持判断的文字和按钮。禁止用历史读数替代当前画面。"""


def ask_frame(model, encoded, prompt, schema, limit):
    body = {"model": model, "stream": False, "format": schema,
            "options": {"temperature": 0, "num_predict": limit},
            "messages": [{"role": "user", "content": prompt,
                          "images": [encoded]}]}
    req = request.Request(API + "/api/chat", data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
    return model_response(req, model)


def read_gold_count(frame, label):
    """Isolate the current counter immediately above 游历值, away from reward tiers."""
    _, x, y = label
    w, h = frame.size
    area = frame.crop((int(x-.025*w), int(y-.075*h), int(x+.09*w), int(y-.029*h)))
    mask = Image.new("L", area.size)
    mask.putdata([255 if r > 180 and g > 145 and g-b > 42 and r >= g else 0
                  for r, g, b in area.convert("RGB").getdata()])
    box = mask.getbbox()
    if box is None:
        return None
    glyphs = mask.crop(box)
    if not .012*h <= glyphs.height <= .047*h or not .16 <= glyphs.width/glyphs.height <= 5:
        return None
    glyphs = glyphs.resize((round(glyphs.width * 56 / glyphs.height), 56))
    try:
        font = ImageFont.truetype("msyh.ttc", 52)
    except OSError:
        return None
    # Windows Chinese OCR frequently drops isolated digits without a text baseline.
    panel = Image.new("RGB", (170+glyphs.width, 100), "white")
    ImageDraw.Draw(panel).text((8, 12), "数值", font=font, fill="black")
    panel.paste("black", (136, 22, 136+glyphs.width, 78), glyphs)
    text = "".join(s for s, _, _ in screen_rows(panel))
    match = re.fullmatch(r"数值(0|[1-9][0-9]{0,5})", text)
    return int(match[1]) if match else None


def weekly_track(frame, rows):
    """Use the game's labelled weekly track when it determines the next action."""
    w, h = frame.size
    if not any("周度游历" in s and y < .23*h for s, _, y in rows):
        return None
    if any(re.search(r"是否|取消|购买|确认消耗", s) for s, _, _ in rows):
        return None
    cards = [r for r in rows if "幻梦游园" in r[0] and .22*h < r[2] < .65*h]
    states = tier_states(ui_reference_frame(frame))
    if not cards and states:
        cards = [("幻梦游园·狂想", 280, 371)]
    others = [r for r in rows if "千道门扉" in r[0] and .22*h < r[2] < .65*h]
    labels = [r for r in rows if r[0].strip(" ,.:：") == "游历值" and r[2] > .72*h]
    if len(cards) != 1 or len(labels) != 1 or len(others) > 1 or (not others and not states):
        return None
    if others and (cards[0][1] >= others[0][1] or abs(cards[0][2]-others[0][2]) > .06*h):
        return None
    _, lx, ly = labels[0]
    tiers = sorted((x, int(s)) for s,x,y in rows if x > lx and abs(y-ly) < .018*h
                   and re.fullmatch("[1-9][0-9]{1,4}", s))
    # At the cap every chest must be independently recognizable as earned.
    # An OCR error on a middle milestone need not hide a visible reward.
    points = read_gold_count(frame, labels[0])
    if (states and points is not None and all(s in ("claimed", "ready") for s in states)
            and [n for x, n in tiers if abs(x-1278) < 23] == [points]):
        claimable = "ready" in states
        index = states.index("ready") if claimable else 0
        return dict(screen="weekly", action="claim" if claimable else "inspect", risk=False,
                    rewards="claimable" if claimable else "all_claimed", points=points, cap=points,
                    x=533+160*index if claimable else 0, y=809 if claimable else 0, end_x=0, end_y=0,
                    evidence=f"本周游历值 {points}/{points}，" +
                    (f"领取第 {index+1} 档亮起的宝箱" if claimable else "六档奖励均已显示领取勾选"))
    if len(tiers) != 6 or any(b[1] <= a[1] for a,b in zip(tiers, tiers[1:])):
        return None
    if points is None or points > tiers[-1][1]:
        return None
    cap = tiers[-1][1]
    claim = [r for r in rows if r[0] in ("一键领取", "领取") and r[2] > .7*h]
    if states:
        if any((status == "locked") == (points >= threshold)
               for status, (_, threshold) in zip(states, tiers)):
            return None
        if "ready" in states:
            i = states.index("ready")
            action, rewards, button = "claim", "claimable", ("宝箱", 533+160*i, 809)
            why = f"领取 {tiers[i][1]} 档亮起的宝箱"
        elif points == cap:
            action, rewards, button = "inspect", "all_claimed", ("", 0, 0)
            why = "六档奖励均已显示领取勾选"
        else:
            action, rewards, button = "enter_park", "locked", cards[0]
            why = "已领取当前可领档位，继续狂想"
    elif points < tiers[0][1] and not claim:
        action, rewards, button = "enter_park", "locked", cards[0]
        why = f"未达到首档 {tiers[0][1]}，前往幻梦游园·狂想"
    elif points >= tiers[0][1] and len(claim) == 1:
        action, rewards, button = "claim", "claimable", claim[0]
        why = f"检测到{button[0]}按钮"
    else:
        return None
    return dict(screen="weekly", action=action, rewards=rewards, risk=False,
                points=points, cap=cap, x=button[1], y=button[2], end_x=0, end_y=0,
                evidence=f"本周游历值 {points}/{cap}，{why}")


def park_lobby(size, rows):
    """Recognize the weekly park lobby from its title, rules panel and actual button."""
    w, h = size
    if not any(re.fullmatch(r"[·.。・]?幻梦游园[·.。・]?狂想", s) and x < .45*w and y < .18*h
               for s, x, y in rows):
        return None
    panel = {s for s, x, y in rows if x > .48*w and .08*h < y < .75*h}
    if not {"本周游园", "关卡目标", "关卡环境"}.issubset(panel):
        return None
    if any(re.search("是否|取消|购买|确认消耗|放弃", s) for s, _, _ in rows):
        return None
    buttons = [(x, y) for s, x, y in rows if s == "开始游戏" and x > .65*w and y > .75*h]
    if len(buttons) != 1:
        return None
    x, y = buttons[0]
    return dict(screen="park", action="start_park", lobby_verified=True, risk=False,
                points=-1, cap=-1, rewards="unknown", x=x, y=y, end_x=0, end_y=0,
                evidence="已确认幻梦游园·狂想入口和「开始游戏」按钮")


def stage_goal(size, rows):
    w, h = size
    if any(re.search("是否|取消|购买|消耗|放弃|支付", s) for s, _, _ in rows):
        return None
    panel = [s for s, x, y in rows if .22*w < x < .78*w and .16*h < y < .62*h]
    stages = [m[1] for s in panel if (m := re.fullmatch(r".?乐园阶段([1-7])/7目标", s))]
    if len(stages) != 1 or "请完成当前阶段目标" not in panel:
        return None
    if not {"本阶段天数", "本阶段乐园收益目标", "本阶段通关奖励"} <= {s.lstrip("+") for s in panel}:
        return None
    buttons = [(x, y) for s, x, y in rows if s == "确认"]
    if len(buttons) != 1:
        return None
    x, y = buttons[0]
    if not (.4*w < x < .6*w and .59*h < y < .75*h):
        return None
    return dict(screen="park", action="confirm_stage", stage_verified=True, risk=False,
                points=-1, cap=-1, rewards="unknown", x=x, y=y, end_x=0, end_y=0,
                evidence=f"乐园阶段 {stages[0]}/7 目标说明，点击确认")


def observe(image, model, context, park_memory=None, *, returning=False):
    memory = {} if park_memory is None else park_memory
    frame = image.convert("RGB")
    frame.thumbnail((1440, 900))
    control = park_controls(ui_reference_frame(frame), memory, screen_rows, returning)
    leaving = memory.get("transition_from") if time.monotonic() < memory.get("return_deadline", 0) else None
    if control and control["screen"] == leaving:
        control = None
    if (control and control["action"] == "start_park"
            and time.monotonic() < memory.get("stage_deadline", 0)):
        control = None
    if control:
        memory.pop("return_deadline", None)
        memory.pop("transition_from", None)
        memory.pop("stage_deadline", None)
        memory.pop("control_deadline", None)
        for axis, scale in (("x", image.width / frame.width), ("y", image.height / frame.height)):
            control[axis] = round(control[axis] * scale)
        return control
    rows = screen_rows(frame)
    lines = "\n".join(s for s,x,y in rows)
    completed = explicit_completion(lines)
    if completed:
        memory.clear()
        return completed
    caption = f"\n截图尺寸 {frame.width}×{frame.height}。{context}\n画面文字识别参考：\n{lines[:3000]}"
    track = stage_goal(frame.size, rows) or park_lobby(frame.size, rows)
    if leaving:
        if not track:
            track = weekly_track(frame, rows)
        if not track or track["screen"] == leaving:
            return dict(screen="loading", action="wait", risk=False, points=-1, cap=-1,
                        rewards="unknown", x=0, y=0, end_x=0, end_y=0,
                        evidence="等待结算或领奖页面切换，再核对新画面")
    memory.pop("return_deadline", None)
    memory.pop("transition_from", None)
    if not track and time.monotonic() < memory.get("control_deadline", 0):
        return dict(screen="loading", action="wait", risk=False, points=-1, cap=-1,
                    rewards="unknown", x=0, y=0, end_x=0, end_y=0,
                    evidence="等待棋盘结算或选卡动画结束")
    memory.pop("control_deadline", None)
    if time.monotonic() < memory.get("stage_deadline", 0) and (
            not track or track["action"] == "start_park"):
        return dict(screen="loading", action="wait", risk=False, points=-1, cap=-1,
                    rewards="unknown", x=0, y=0, end_x=0, end_y=0,
                    evidence="已开始游戏，等候阶段目标说明")
    memory.pop("stage_deadline", None)
    if track is None and time.monotonic() < memory.get("lobby_deadline", 0):
        return dict(screen="loading", action="wait", risk=False, points=-1, cap=-1,
                    rewards="unknown", x=0, y=0, end_x=0, end_y=0,
                    evidence="已点击狂想入口，等待大厅显示后重新读屏")
    memory.pop("lobby_deadline", None)
    track = track or weekly_track(frame, rows)
    recruit_page = not track and is_recruitment(rows)
    cards = read_free_cards(rows) if recruit_page else None
    if not track and not cards:
        buf = io.BytesIO()
        frame.save(buf, format="JPEG", quality=90)
        encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    if track:
        view = track
    elif recruit_page:
        view = dict(screen="park", action="play", risk=False, rewards="unknown",
                    points=-1, cap=-1, evidence="", x=0, y=0, end_x=0, end_y=0)
    else:
        view = ask_frame(model, encoded, PROMPT + caption, SCHEMA, 512)
    if not isinstance(view, dict) or not fields.keys() <= view.keys():
        raise Pause("模型返回的数据不完整。")
    if type(view["risk"]) is not bool or view["rewards"] not in REWARDS or view["action"] not in ACTIONS or view["screen"] not in SCREENS:
        raise Pause("模型返回了未知状态。")
    if view["screen"] == "park" and view["action"] in ("play", "drag") and not view["risk"]:
        locations = "\n".join(f"{s} @({x},{y})" for s,x,y in rows)
        park_caption = f"\n图像 {frame.width}×{frame.height}。{context}\n识别出的文字及中心像素：\n{locations[:3600]}"
        data = cards or ask_frame(model, encoded, PARK_PROMPT + park_caption, PARK_SCHEMA, 1800)
        if recruit_page and data.get("page") != "choice":
            raise Pause("无法核对征聘选项。")
        result = choose_park(data, frame.size, memory)
        if result:
            opt, why = result
            view.update(action="play", x=opt["x"], y=opt["y"], end_x=0, end_y=0, evidence=why)
        elif any(word in str(view["evidence"]) for word in ("征聘", "招募", "推进天数", "下一天", "选择声骸")):
            raise Pause("两次经营页面识别不一致。")
    elif view["screen"] != "loading":
        memory.clear()
    for x, y in (("x", "y"), ("end_x", "end_y")):
        if type(view[x]) is not int or type(view[y]) is not int:
            raise Pause("坐标无效。")
        view[x] = round(view[x] * image.width / frame.width)
        view[y] = round(view[y] * image.height / frame.height)
    return view


def screen_rows(frame):
    if sys.platform != "win32":
        return []
    snapshot = io.BytesIO()
    frame.save(snapshot, format="PNG")
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
             "-File", str(Path(__file__).with_name("read_text.ps1"))],
            input=snapshot.getvalue(), capture_output=True, timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode:
        return []
    rows = []
    output = result.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
    for group in output.strip().split("\n\n"):
        if not group:
            continue
        words = [json.loads(line) for line in group.splitlines()]
        label = unicodedata.normalize("NFKC", "".join(w["t"] for w in words)).strip()
        x = (min(w["x"] for w in words) + max(w["x"]+w["w"] for w in words)) // 2
        y = (min(w["y"] for w in words) + max(w["y"]+w["h"] for w in words)) // 2
        rows.append((label, x, y))
    return rows


def explicit_completion(lines):
    """An explicit full progress count and an all-rewards label require no click."""
    compact = re.sub(r"[^\S\n]+", "", unicodedata.normalize("NFKC", lines))
    if "周度游历" not in compact or not re.search(r"(?:周度奖励|本周奖励|各档奖励)[:：]?全部已领取", compact):
        return None
    count = re.search(r"(?:本周游历值|周度游历值)[:：]?\s*(\d+)\s*/\s*(\d+)", compact)
    if not count:
        return None
    points, cap = map(int, count.groups())
    if points != cap or cap == 0:
        return None
    return dict(screen="weekly", action="inspect", risk=False, rewards="all_claimed",
                points=points, cap=cap, evidence="OCR：周度奖励全部已领取", x=0, y=0, end_x=0, end_y=0)
