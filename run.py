"""Windows foreground client capture and mouse interaction."""
import argparse
from concurrent.futures import Future
import ctypes as ct
from ctypes import wintypes as wt
from pathlib import Path
import sys
import threading
import time

from PIL import Image, ImageChops, ImageGrab, ImageStat
from vision import observe
from weekly import Pause, Session


class StopKey:
    """Reserve F8 on this thread so short taps remain queued while other work runs."""

    def __enter__(self):
        self.user = ct.windll.user32
        if not self.user.RegisterHotKey(None, 1, 0x4000, 0x77):
            raise Pause("无法注册全局 F8。请先关闭其他助手或占用 F8 的程序，再启动。")
        return self

    def __exit__(self, *_):
        self.user.UnregisterHotKey(None, 1)

    def check(self):
        msg = wt.MSG()
        while self.user.PeekMessageW(ct.byref(msg), None, 0x0312, 0x0312, 1):
            if msg.wParam == 1:
                raise Pause("F8 已停止操作。")
        if self.user.GetAsyncKeyState(0x77) & 0x8000:
            raise Pause("F8 已停止操作。")

    def wait(self, seconds):
        until = time.monotonic() + seconds
        while True:
            self.check()
            left = until - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, .025))


def read_while_running(reader, check_stop, *, timeout=180):
    # Only the main thread can perform input. Late results never dispatch an action.
    result = Future()

    def read():
        try:
            result.set_result(reader())
        except BaseException as exc:
            result.set_exception(exc)

    check_stop()
    worker = threading.Thread(target=read, daemon=True)
    worker.start()
    start = time.monotonic()
    next_notice = 6
    while worker.is_alive():
        check_stop()
        elapsed = time.monotonic() - start
        if elapsed >= timeout:
            raise Pause("本步画面识别超时，已停止操作。")
        if elapsed >= next_notice:
            print(f"正在识别游戏画面，已等待 {int(elapsed)} 秒。按 F8 可立即停止。", flush=True)
            next_notice += 15
        worker.join(.025)
    check_stop()
    return result.result()


def game_window():
    user = ct.windll.user32
    kernel = ct.windll.kernel32
    user.GetForegroundWindow.restype = wt.HWND
    hwnd = user.GetForegroundWindow()
    title = ct.create_unicode_buffer(512)
    user.GetWindowTextW(wt.HWND(hwnd), title, len(title))
    if not any(s in title.value.lower() for s in ("鸣潮", "鳴潮", "wuthering waves")):
        raise Pause("请将鸣潮游戏窗口切到前台。")
    pid = wt.DWORD()
    user.GetWindowThreadProcessId(wt.HWND(hwnd), ct.byref(pid))
    kernel.OpenProcess.restype = wt.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid.value)
    name = ct.create_unicode_buffer(1024)
    size = wt.DWORD(len(name))
    if not handle:
        raise Pause("无法确认游戏进程。")
    try:
        if not kernel.QueryFullProcessImageNameW(wt.HANDLE(handle), 0, name, ct.byref(size)):
            raise Pause("无法读取游戏进程名称。")
    finally:
        kernel.CloseHandle(wt.HANDLE(handle))
    if Path(name.value).name.lower() not in (
            "client-win64-shipping.exe", "wuthering waves.exe", "wutheringwaves.exe"):
        raise Pause("当前窗口不是受支持的鸣潮游戏进程。")
    rect, origin = wt.RECT(), wt.POINT()
    if not user.GetClientRect(wt.HWND(hwnd), ct.byref(rect)) or not user.ClientToScreen(wt.HWND(hwnd), ct.byref(origin)):
        raise Pause("无法定位游戏画面。")
    if rect.right < 640 or rect.bottom < 360:
        raise Pause("游戏窗口过小或已最小化。")
    return hwnd, (origin.x, origin.y, origin.x + rect.right, origin.y + rect.bottom)


def capture(bounds):
    return ImageGrab.grab(bbox=bounds, all_screens=True).convert("RGB")


def changed(before, after, box=None):
    if box:
        before, after = before.crop(box), after.crop(box)
    diff = ImageChops.difference(before.resize((64, 36)), after.resize((64, 36)))
    return sum(ImageStat.Stat(diff).mean) / 3 > 15


def act(command, view, window, frame, guard):
    guard()
    fresh = capture(window[1])
    coords = []
    if command in ("click", "drag"):
        coords.append((view["x"], view["y"]))
        if command == "drag":
            coords.append((view["end_x"], view["end_y"]))
    for x, y in coords:
        if not 0 < x < frame.width - 1 or not 0 < y < frame.height - 1:
            raise Pause("目标坐标超出游戏画面。")
        if changed(frame, fresh, (max(x-24, 0), max(y-16, 0), min(x+24, frame.width), min(y+16, frame.height))):
            raise Pause("目标按钮在识别期间变化，请重新运行。")
    if changed(frame, fresh):
        raise Pause("识别期间画面变化，请在页面稳定后重新运行。")
    guard()
    user = ct.windll.user32
    if command in ("f2", "esc"):
        vk, scan = (0x71, 0x3c) if command == "f2" else (0x1b, 0x01)
        user.keybd_event(vk, scan, 0, 0)
        try:
            time.sleep(.07)
        finally:
            user.keybd_event(vk, scan, 2, 0)
        return
    left, top = window[1][:2]
    x, y = coords[0]
    if not user.SetCursorPos(left+x, top+y):
        raise Pause("Windows 拒绝定位鼠标。请检查鸣潮与终端的运行权限是否一致，以及游戏是否仍在前台。")
    guard()
    user.mouse_event(2, 0, 0, 0, 0)
    try:
        time.sleep(.08)
        if command == "drag":
            ex, ey = coords[1]
            for step in range(1, 13):
                guard()
                user.SetCursorPos(left+x+round((ex-x)*step/12), top+y+round((ey-y)*step/12))
                time.sleep(.025)
    finally:
        user.mouse_event(4, 0, 0, 0, 0)


def main():
    parser = argparse.ArgumentParser(description="幻梦游园·狂想周度助手")
    parser.add_argument("--run", action="store_true", help="实际执行；默认只预览一步")
    parser.add_argument("--image", type=Path, help="从截图预览一步")
    parser.add_argument("--model", default="qwen2.5vl:3b")
    args = parser.parse_args()
    if args.image and args.run:
        parser.error("--image 只能用于预览")
    if args.image:
        with Image.open(args.image) as frame:
            print(observe(frame, args.model, "单帧预览。"))
        return
    if sys.platform != "win32":
        raise Pause("实时模式需要 Windows。")
    ct.windll.user32.SetProcessDPIAware()
    with StopKey() as stop:
        live(args, stop)


def live(args, stop):
    print("全局 F8 已就绪。请在 5 秒内切换到鸣潮。", flush=True)
    stop.wait(5)
    window = game_window()

    def guard():
        stop.check()
        if game_window() != window:
            raise Pause("游戏已失焦或窗口位置发生变化。")

    state = Session()
    park_memory = {}
    last = None
    repeats = 0
    for _ in range(1500):
        guard()
        frame = capture(window[1])
        context = "结算后正在返回周度总览。" if state.returning else "每局结束先返回周度总览。"
        view = read_while_running(lambda: observe(frame, args.model, context, park_memory,
                                                  returning=state.returning), stop.check)
        guard()
        print(f'{view["screen"]} / {view["action"]}  {view["evidence"]}', flush=True)
        if not args.run:
            print("预览结束。本次没有点击。要连续执行周常，请运行 py run.py --run。")
            return
        command = state.step(view)
        if command == "done":
            if changed(frame, capture(window[1])):
                raise Pause("完成核对期间画面发生变化。")
            print(f"本周游历值 {state.last_points}/{state.last_cap}，全部档位已领取。")
            return
        current = (view["screen"], view["action"], view["points"], view["cap"])
        same_target = (last and current == last[0] and abs(view["x"] - last[1]) < 10
                       and abs(view["y"] - last[2]) < 10 and not changed(last[3], frame))
        repeats = repeats + 1 if same_target else 0
        if repeats >= 5:
            raise Pause("多次识别到同一画面和操作，进度无法确认。")
        last = current, view["x"], view["y"], frame
        if command != "wait":
            act(command, view, window, frame, guard)
            if view["action"] == "enter_park":
                park_memory["lobby_deadline"] = time.monotonic() + 12
            elif view["action"] == "start_park" and command == "click":
                park_memory["stage_deadline"] = time.monotonic() + 12
            elif view["action"] in ("confirm_stage", "board_control"):
                park_memory["control_deadline"] = time.monotonic() + 9
            elif command == "esc" or view["action"] in ("back_to_weekly", "claim", "dismiss_reward"):
                park_memory["transition_from"] = view["screen"]
                park_memory["return_deadline"] = time.monotonic() + 12
        stop.wait(1.25)
    raise Pause("达到单次运行步数上限，尚未确认领奖完成。")


if __name__ == "__main__":
    try:
        main()
    except (Pause, OSError, ValueError, KeyError, KeyboardInterrupt) as error:
        sys.exit(f"已停止：{error}")
