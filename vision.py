"""Read the game client through a local Ollama vision model."""
import base64
import io
import json
from urllib import request

from weekly import ACTIONS, REWARDS, SCREENS, Pause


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
按当周环境优先满足当前阶段乐园券目标。优先招募能提高每日收入、可与现有声骸配合的声骸。
有空位就部署，合理用局内技能和道具，完成准备后推进天数，完成阶段时继续经营。
result 仅指整局已结束的最终结算（含失败），back_to_weekly 选择返回，勿直接开新局。
若上下文标明正在返回，park 选界面里的返回按钮。等加载用 loading/wait。
任何购买、星声、结晶波片、账号材料消耗、陌生弹窗或非目标玩法，risk=true 或 unknown/pause。
evidence 用简短中文给出屏幕上支持判断的文字和按钮。禁止用历史读数替代当前画面。"""


def observe(image, model, context):
    frame = image.convert("RGB")
    frame.thumbnail((1440, 900))
    buf = io.BytesIO()
    frame.save(buf, format="JPEG", quality=90)
    prompt = f"{PROMPT}\n截图尺寸 {frame.width}×{frame.height}。{context}"
    body = {"model": model, "stream": False, "format": SCHEMA,
            "options": {"temperature": 0},
            "messages": [{"role": "user", "content": prompt,
                          "images": [base64.b64encode(buf.getvalue()).decode("ascii")]}]}
    req = request.Request("http://127.0.0.1:11434/api/chat", data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"})
    with request.build_opener(request.ProxyHandler({})).open(req, timeout=180) as response:
        view = json.loads(json.load(response)["message"]["content"])
    if not isinstance(view, dict) or not fields.keys() <= view.keys():
        raise Pause("模型返回的数据不完整。")
    if type(view["risk"]) is not bool or view["rewards"] not in REWARDS or view["action"] not in ACTIONS or view["screen"] not in SCREENS:
        raise Pause("模型返回了未知状态。")
    for x, y in (("x", "y"), ("end_x", "end_y")):
        if type(view[x]) is not int or type(view[y]) is not int:
            raise Pause("坐标无效。")
        view[x] = round(view[x] * image.width / frame.width)
        view[y] = round(view[y] * image.height / frame.height)
    return view
