"""computer-use - 让模型截屏看画面、动鼠标键盘、管窗口和剪贴板，MCP 标准输入输出传输，只用标准库 + Pillow。

    venv-win\\Scripts\\python.exe tools\\computer-mcp.py

跑在 Windows 侧，因为要动的是这台机器的桌面。Strata 作为 MCP 服务拉起它，
工具只在请求带 strata_mcp 时交给模型，实际名字是 computer__*（前缀由引擎加）。

画面：整屏按物理像素截，返回 MCP 的 image content，引擎开着
mcp.image_results 时模型才看得到；region 可以只截一块并放大，点不准时近看用。

动作：控件名字优先（Windows UI Automation，经 powershell.exe 调 .NET 的
UIAutomationClient），找不到就用 x,y 坐标兜底。坐标一律是物理像素。

护栏（这是护栏，不是沙箱）：
  * 每个工具入口先过 plugin_gate.guard("computer")，页面上关掉就拒绝。
  * 危险模式（exec-danger.json）关着时，每个动作类别执行前先在页面上弹确认；
    同一类别被允许一次后 30 秒内的同类动作不再问。
  * 连按两次 F12 急停，之后这一轮的所有动作都拒绝（15 分钟后自动复位）。
  * 每次调用记一行 JSON 到 logs/computer-use.jsonl；截图存 logs/shots/按天/。
"""
from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wt
import hashlib
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageGrab

import plugin_gate          # 同目录的插件开关：页面上关掉这个插件，调用就到这里为止

PROTOCOL = "2025-06-18"
ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
LOG_PATH = ROOT_DIR / "logs" / "computer-use.jsonl"
SHOT_DIR = ROOT_DIR / "logs" / "shots"
DANGER_FILE = pathlib.Path(os.environ.get("STRATA_DANGER_FILE") or (ROOT_DIR / "exec-danger.json"))
ASK_DIR = pathlib.Path(os.environ.get("STRATA_ASK_DIR") or (ROOT_DIR / "ask"))
TMP_DIR = pathlib.Path(os.environ.get("TEMP") or os.environ.get("LOCALAPPDATA") or ".") / "strata-computer"
UIA_PS1 = TMP_DIR / "uia.ps1"

MAX_OUT = 6000
SHOT_KEEP_DAYS = 7
SHOT_DAY_MAX = 400
DANGER_WAIT_S = float(os.environ.get("STRATA_DANGER_WAIT_S", "300"))
GRANT_S = 30.0                 # 同一类别被允许一次之后，多久内的同类动作不再问
STOP_TTL_S = float(os.environ.get("STRATA_STOP_TTL_S", "900"))
# 页面上那个确认表单：label 是中文（人看的），label_en 是英文镜像；答案按 label 原样回传
PERMIT, REFUSE = "允许这一次", "不要执行"
PERMIT_EN, REFUSE_EN = "Allow once", "Don't run"

# 动作类别：前半是人看的（表单 header），后半是拼英文那句话用的
CATEGORY = {"click": "鼠标点击", "type": "输入文字", "hotkey": "按快捷键", "scroll": "滚轮",
            "window": "动窗口", "clipboard": "写剪贴板", "launch": "启动程序"}
CATEGORY_EN = {"click": "mouse click", "type": "typing", "hotkey": "key combo", "scroll": "scrolling",
               "window": "window change", "clipboard": "clipboard write", "launch": "launching a program"}


def log(msg: str) -> None:
    print(f"[computer] {msg}", file=sys.stderr, flush=True)


DENIED = "computer-use plugin is off (switched off in this machine's settings); nothing ran. Tell the user, or use another route."


class Refused(RuntimeError):
    """没做成，消息直接给模型看。"""


# ---------------------------------------------------------------- 进程级的事情
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
gdi32 = ctypes.windll.gdi32


def make_dpi_aware() -> None:
    """先声明 DPI 感知，坐标就都是物理像素，跟截图对得上。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))   # PER_MONITOR_AWARE_V2
        return
    except (AttributeError, OSError):
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)                            # PROCESS_PER_MONITOR_DPI_AWARE
    except (AttributeError, OSError):
        try:
            user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


make_dpi_aware()


# ---------------------------------------------------------------- 急停
STOP_AT = 0.0
STOP_LOCK = threading.Lock()


def stopped_left() -> float:
    with STOP_LOCK:
        if not STOP_AT:
            return 0.0
        left = STOP_TTL_S - (time.time() - STOP_AT)
    return left if left > 0 else 0.0


def trigger_stop(why: str) -> None:
    global STOP_AT
    with STOP_LOCK:
        STOP_AT = time.time()
    log(f"急停：{why}")
    audit("emergency_stop", {"why": why}, True, "本轮动作全部拒绝")


def watch_f12() -> None:
    """后台线程盯 F12：连按两次（1.2 秒内）就当急停。锁屏时按键进的是安全桌面，这里看不到。"""
    prev = False
    stamps: list[float] = []
    while True:
        try:
            down = bool(user32.GetAsyncKeyState(0x7B) & 0x8000)      # VK_F12
            if down and not prev:
                now = time.time()
                stamps = [t for t in stamps if now - t < 1.2] + [now]
                if len(stamps) >= 2:
                    stamps = []
                    trigger_stop("用户连按两次 F12")
            prev = down
        except Exception as e:                                        # 线程不能死
            log(f"F12 轮询出错：{e}")
        time.sleep(0.03)


def ensure_alive() -> None:
    left = stopped_left()
    if left > 0:
        raise Refused(f"emergency stop active (user double-tapped F12): no actions for ~{int(left // 60) + 1} more min. "
                      f"Report the screen state and how far you got; don't try more actions.")


# ---------------------------------------------------------------- 危险模式与页面确认
def danger_on() -> bool:
    try:
        return json.loads(DANGER_FILE.read_text(encoding="utf-8")).get("on") is True
    except (OSError, ValueError):
        return False


GRANTED: dict[str, float] = {}
GRANT_LOCK = threading.Lock()


def read_json(path: pathlib.Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(path: pathlib.Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def ask_pending_fresh() -> bool:
    """页面上是不是正等着人回答某个确认/提问（不是本工具自己的那次）。"""
    try:
        return time.time() - (ASK_DIR / "pending.json").stat().st_mtime <= 600
    except OSError:
        return False


def ask_permission(cat: str, what: str, what_en: str) -> bool | None:
    """把这次动作摆到页面上让人拍板：允许 True，拒绝 False，没人答 None。"""
    token = uuid.uuid4().hex[:12]
    body = {"id": token, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "questions": [{"header": f"电脑操作（{CATEGORY.get(cat, cat)}）",
                           "header_en": f"Computer use ({CATEGORY_EN.get(cat, cat)})",
                           "question": f"模型想在你的电脑上做一件事，{what}",
                           "question_en": f"The model wants to {what_en} on your computer.",
                           "multi": False,
                           "options": [{"label": PERMIT, "label_en": PERMIT_EN,
                                        "description": "只允许这一次，同一类动作 30 秒内不再问",
                                        "description_en": "Allow this once; same kind of action won't ask again for 30s"},
                                       {"label": REFUSE, "label_en": REFUSE_EN,
                                        "description": "这次不动",
                                        "description_en": "Do nothing this time"}]}]}
    try:
        ASK_DIR.mkdir(parents=True, exist_ok=True)
        (ASK_DIR / "answer.json").unlink(missing_ok=True)
        write_json(ASK_DIR / "pending.json", body)
    except OSError as e:
        log(f"没法把确认写到页面：{e}")
        return None
    log(f"等确认 {token}（{cat}）")
    deadline = time.time() + DANGER_WAIT_S
    next_note = 0.0
    try:
        while time.time() < deadline:
            if time.time() >= next_note:
                INDICATOR.note("等你确认", 8.0)     # 表单在页面上等人点，牌子上写明原因
                next_note = time.time() + 5.0
            if stopped_left() > 0:
                return False
            ans = read_json(ASK_DIR / "answer.json")
            if isinstance(ans, dict) and ans.get("id") == token:
                if ans.get("skip") is True:
                    return False
                picked = (ans.get("answers") or {}).get("0") or []
                if isinstance(picked, str):
                    picked = [picked]
                # 页面按当前语言显示 label 或 label_en，两种都算「允许」
                return bool({PERMIT, PERMIT_EN} & {str(x).strip() for x in picked})
            time.sleep(0.25)
    finally:
        (ASK_DIR / "pending.json").unlink(missing_ok=True)
        (ASK_DIR / "answer.json").unlink(missing_ok=True)
    return None


def require(cat: str, what: str, what_en: str) -> None:
    """危险模式关着就请示页面；拒绝或没人答都直接抛，动作不执行。"""
    if danger_on():
        return
    now = time.time()
    with GRANT_LOCK:
        if now - GRANTED.get(cat, 0.0) <= GRANT_S:
            log(f"{cat} 刚被允许过，同类不再问")
            return
    verdict = ask_permission(cat, what, what_en)
    if verdict is None:
        raise Refused("no answer from the user in time (page closed or timed out); nothing ran. Ask the user first.")
    if not verdict:
        raise Refused("the user picked \"Don't run\"; nothing happened. Ask them what to do, or find another way.")
    with GRANT_LOCK:
        GRANTED[cat] = time.time()


# ---------------------------------------------------------------- 审计日志与截图存档
AUDIT_LOCK = threading.Lock()


def audit(tool: str, args, ok: bool, detail: str = "", ms: int = 0) -> None:
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        shown = json.dumps(args, ensure_ascii=False, default=str)
        if len(shown) > 800:
            shown = shown[:800] + " …"
        line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "tool": tool, "args": shown,
                "ok": bool(ok), "ms": int(ms), "detail": str(detail)[:400]}
        with AUDIT_LOCK:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
    except OSError as e:
        log(f"审计日志写不进去：{e}")


_LAST_CLEAN = [0.0]


def clean_shots() -> None:
    """按天的目录，超过 SHOT_KEEP_DAYS 天的整份删掉；一天里超过 SHOT_DAY_MAX 张的，删最旧的。"""
    now = time.time()
    if now - _LAST_CLEAN[0] < 3600:
        return
    _LAST_CLEAN[0] = now
    if not SHOT_DIR.is_dir():
        return
    cutoff = time.strftime("%Y%m%d", time.localtime(now - SHOT_KEEP_DAYS * 86400))
    for day in SHOT_DIR.iterdir():
        try:
            if not day.is_dir() or not re.fullmatch(r"\d{8}", day.name):
                continue
            if day.name < cutoff:
                shutil.rmtree(day, ignore_errors=True)
                log(f"清掉旧截图目录 {day.name}")
                continue
            shots = sorted(day.glob("*.png"))
            for old in shots[:max(0, len(shots) - SHOT_DAY_MAX)]:
                old.unlink(missing_ok=True)
        except OSError as e:
            log(f"清截图出错 {day}：{e}")


# ---------------------------------------------------------------- 截屏
# ---------------------------------------------------------------- 屏幕四边的蓝框：正在看屏幕、正在动手
# 一个逐像素透明的分层窗口，四边一圈蓝色光晕，平时全透明，插件截屏或动手时亮起来、呼吸几下。
# 它永远不接收鼠标、不抢焦点；截屏那一瞬间先藏掉，别把自己拍进模型看的画面里。
class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


def _frame_image(w: int, h: int) -> Image.Image:
    """四边一圈蓝色光晕：越靠屏幕边缘越亮，中间全透明。"""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    layers = 44
    for i in range(layers):
        t = i / (layers - 1)
        a = int(14 + 118 * t * t)
        d.rectangle([i, i, w - 1 - i, h - 1 - i], outline=(72, 168, 255, a), width=1)
    d.rectangle([layers, layers, w - 1 - layers, h - 1 - layers], outline=(126, 202, 255, 150), width=2)
    return img


def _label_image(text: str, w: int, h: int, active: bool, gain: float = 1.0) -> Image.Image:
    """右下角那块小牌子：深底、蓝边、一句中文。待命时字暗一点，动起来字亮一点。"""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=h // 2,
                        fill=(10, 20, 34, 150 if active else 112),
                        outline=(70, 140, 210, 200 if active else 120), width=2)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 25)
    except OSError:
        font = ImageFont.load_default()
    box = d.textbbox((0, 0), text, font=font)
    tw = box[2] - box[0]
    cy = h // 2
    d.ellipse([20, cy - 6, 32, cy + 6], fill=(120, 200, 255, 235) if active else (110, 140, 165, 150))
    d.text(((w - tw) // 2 + 8, cy - (box[3] + box[1]) // 2), text, font=font,
           fill=(222, 240, 255, 250) if active else (188, 205, 222, 190))
    if gain < 0.999:                                   # 渐显/渐隐：整体透明度乘一个系数
        img.putalpha(img.getchannel("A").point(lambda v: int(v * gain)))
    return img


def _edge_image(w: int, h: int, vertical: bool, low_side: str, active: bool, phase: float,
                gain: float = 1.0) -> Image.Image:
    """一条边的光晕：越靠屏幕外侧越亮，沿边一道流动的细高光（动起来才有，待命时是静的）。

    vertical=True 是左右两条（w 是厚度），否则是上下两条（h 是厚度）。
    low_side 指这条边贴着屏幕外沿的那一侧：left / right / top / bottom。
    全程只用 numpy 算一张小图，一条边几万个像素，几十帧每秒也不心疼。
    """
    depth = w if vertical else h
    length = h if vertical else w
    ramp = np.linspace(1.0, 0.0, depth) ** 1.35                   # 1 贴着屏幕外沿，往里缓一点降，光带铺得开
    alpha = (18.0 + 186.0 * ramp) * gain
    if active:
        x = np.linspace(0.0, 1.0, length)
        shimmer = 0.62 + 0.38 * np.abs(np.sin(2.2 * np.pi * (x * 2.0 + phase))) ** 5
    else:
        shimmer = np.ones(length)
    a = alpha[:, None] * shimmer[None, :]                          # (深度, 长度)
    a = np.clip(a, 0, 255)
    if not vertical:
        if low_side == "bottom":
            a = a[::-1, :]
        out = a                                                        # (高, 宽)
    else:
        if low_side == "right":
            a = a[::-1, :]
        out = a.T                                                      # 转成 (高, 宽)
    arr = np.empty((out.shape[0], out.shape[1], 4), dtype=np.uint8)
    arr[..., 0] = 74
    arr[..., 1] = 170
    arr[..., 2] = 255
    arr[..., 3] = out.astype(np.uint8)
    return Image.fromarray(arr, "RGBA")


class _Layer:
    """一个逐像素透明的贴图窗口。它的位图建成一次就一直复用，每帧只换内容，不用反复建 GDI 对象。"""

    def __init__(self, name: str, x: int, y: int, w: int, h: int, capturable: bool):
        self.name, self.w, self.h = name, w, h
        ex = 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000 | 0x00000008   # 分层·透明·工具窗·不激活·置顶
        self.hwnd = user32.CreateWindowExW(ex, "STATIC", name, 0x80000000, x, y, w, h,
                                           None, None, None, None)
        if not self.hwnd:
            raise OSError(f"CreateWindowExW 失败：{name}")
        if not capturable:
            try:
                user32.SetWindowDisplayAffinity(self.hwnd, 0x00000011)      # WDA_EXCLUDEFROMCAPTURE
            except Exception:
                pass
        self.hdc_mem = None
        self.hbmp = None
        self.bits = None

    def blit(self, img: Image.Image) -> None:
        if img.size != (self.w, self.h):
            raise ValueError(f"{self.name} 的图尺寸不对：{img.size}")
        if self.hdc_mem is None:
            bi = _BITMAPINFOHEADER()
            bi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bi.biWidth, bi.biHeight = self.w, -self.h
            bi.biPlanes, bi.biBitCount, bi.biCompression = 1, 32, 0
            bits = ctypes.c_void_p()
            screen = user32.GetDC(None)
            self.hdc_mem = gdi32.CreateCompatibleDC(screen)
            self.hbmp = gdi32.CreateDIBSection(self.hdc_mem, ctypes.byref(bi), 0,
                                               ctypes.byref(bits), None, 0)
            user32.ReleaseDC(None, screen)
            if not self.hbmp or not bits:
                raise OSError("CreateDIBSection 失败")
            gdi32.SelectObject(self.hdc_mem, self.hbmp)
            self.bits = bits
        arr = np.array(img, dtype=np.uint16)
        arr[..., :3] = (arr[..., :3] * arr[..., 3:4]) // 255            # 分层窗口要预乘 alpha
        bgra = np.ascontiguousarray(arr.astype(np.uint8)[..., [2, 1, 0, 3]])
        ctypes.memmove(self.bits, bgra.ctypes.data, bgra.nbytes)
        blend = _BLENDFUNCTION(0, 0, 255, 1)                            # AC_SRC_ALPHA
        size = wt.SIZE(self.w, self.h)
        src = wt.POINT(0, 0)
        screen = user32.GetDC(None)
        ok = user32.UpdateLayeredWindow(self.hwnd, screen, None, ctypes.byref(size),
                                        self.hdc_mem, ctypes.byref(src), 0,
                                        ctypes.byref(blend), 0x00000002)
        user32.ReleaseDC(None, screen)
        if not ok:
            raise OSError("UpdateLayeredWindow 失败")

    def show(self, yes: bool = True) -> None:
        user32.ShowWindow(self.hwnd, 5 if yes else 0)

    def hung(self) -> bool:
        return bool(user32.IsHungAppWindow(self.hwnd))

    def close(self) -> None:
        try:
            if self.hwnd:
                user32.DestroyWindow(self.hwnd)
        except Exception:
            pass
        try:
            if self.hbmp:
                gdi32.DeleteObject(self.hbmp)
            if self.hdc_mem:
                gdi32.DeleteDC(self.hdc_mem)
        except Exception:
            pass


class Indicator:
    """屏幕四边一圈蓝框，右下角一块小牌子：正在看屏幕、正在动手的时候让人一眼看得出来。

    动起来的样子：框从「半亮、不动」变成「全亮、沿边流动的一道细高光」，牌子上的字换成正在做的那件事；
    没有动作几秒后回到半亮待命。不做闪烁、不做呼吸，因为它挂在人眼前。

    窗口只负责好看，出任何问题都安静地让开：起不来就不显示，被 Windows 判成未响应就立刻销毁自己
    （这正是上一次整屏发黑的原因，见下面 INDICATOR_ENABLED 那几行）。

    规矩：不接收鼠标、不抢焦点、不被抓屏拍进去（所以模型看到的截图里没有它们，只有人看得见）。
    """

    LABEL_W, LABEL_H = 268, 62
    EDGE = 120                      # 光晕的厚度（物理像素）：光带铺得宽一点，人一眼就看见

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.label = "待命"
        self.active = False
        self.reset_at = 0.0
        self.ok = False
        self.started = False
        self.layers: list[_Layer] = []
        self.label_layer = None
        self.fps = 25
        self.gain = 0.0                        # 0 = 完全不在屏幕上，1 = 完全亮着
        self.fade_in = 0.15                    # 秒：出来的时候利落一点
        self.fade_out = 1.2                    # 秒：退场慢一点，不显得突兀

    def start(self) -> None:
        """第一次真有事才把线程和窗口建起来：刚启动、还没人动电脑的时候屏幕上什么都不该有。"""
        if not INDICATOR_ENABLED:
            return
        with self.lock:
            if self.started:
                return
            self.started = True
        threading.Thread(target=self._run, daemon=True, name="indicator").start()

    def note(self, label: str = "正在操作", seconds: float = 1.6) -> None:
        """有事发生：牌子换成这一句、四边亮起来，seconds 秒没有新动作就开始渐隐。"""
        self.start()
        with self.lock:
            self.label = label
            self.active = True
            self.reset_at = time.time() + seconds

    # ------------------------------------------------------------ 窗口
    def _create(self) -> None:
        w, h = screen_size()
        e = self.EDGE
        capturable = os.environ.get("STRATA_INDICATOR_CAPTURABLE") == "1"   # 自测：让自己也被拍进去
        specs = [("top", 0, 0, w, e, False, "top"),
                 ("bottom", 0, h - e, w, e, False, "bottom"),
                 ("left", 0, 0, e, h, True, "left"),
                 ("right", w - e, 0, e, h, True, "right")]
        self.layers = [_Layer(f"strata-cu-{n}", x, y, ww, hh, capturable) for n, x, y, ww, hh, _, _ in specs]
        self.specs = specs
        lw, lh = self.LABEL_W, self.LABEL_H
        self.label_layer = _Layer("strata-cu-label", w - lw - 26, h - lh - 86 - e, lw, lh, capturable)
        self._paint(False, 0.0, 0.0)
        self.label_layer.blit(_label_image(label_text("待命"), lw, lh, False, 0.0))
        self.ok = True                  # 窗口建了但藏着，等第一次工具调用才显示
        log("屏幕提示备好（第一次动手才显示）")

    def _paint(self, active: bool, phase: float, gain: float = 1.0) -> None:
        """把四条边重画一遍（带当前透明度）。"""
        for layer, (_, _, _, ww, hh, vertical, side) in zip(self.layers, self.specs):
            layer.blit(_edge_image(ww, hh, vertical, side, active, phase, gain))

    def _pump(self) -> None:
        """真消息泵：分层窗口也要处理消息，否则五秒后系统判它未响应，屏幕就被一张黑底盖住。"""
        msg = wt.MSG()
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):     # PM_REMOVE
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _destroy(self, why: str) -> None:
        log(f"屏幕提示自己关掉了：{why}")
        for layer in self.layers + ([self.label_layer] if self.label_layer else []):
            if layer:
                layer.close()
        self.layers, self.label_layer, self.ok, self.started = [], None, False, False

    # ------------------------------------------------------------ 主循环
    def _run(self) -> None:
        try:
            self._create()
        except Exception as e:                        # 起不来就安静放弃，功能一点不受影响
            log(f"屏幕提示没起来（不影响功能）：{type(e).__name__}: {e}")
            return
        phase = 0.0
        drawn = None                    # 上次画的牌子：(字, 动不动, 透明度)
        shown = False                   # 窗口现在在屏幕上吗
        next_frame = 0.0
        watchdog = 0.0
        gate_at = 0.0
        gate_on = True
        last = time.time()
        while True:
            try:
                self._pump()
                now = time.time()
                dt = min(0.1, max(0.0, now - last))
                last = now
                with self.lock:
                    if self.active and now >= self.reset_at:
                        self.active, self.label = False, "待命"
                    label, active = self.label, self.active

                if now >= gate_at:                     # 页面上把「电脑操作」关掉，框立刻撤掉
                    gate_at = now + 0.5
                    try:
                        gate_on = plugin_gate.is_on("computer")
                    except Exception:
                        gate_on = True

                if now >= watchdog and shown:          # 每秒盯一次：被判未响应就立刻收摊，绝不留给屏幕一块黑底
                    watchdog = now + 1.0
                    if any(x.hung() for x in self.layers + [self.label_layer]):
                        self._destroy("窗口被判未响应，先撤掉，免得挡住屏幕")
                        return

                # 该不该在屏幕上：正在动手 → 亮；停了 → 渐隐到 0；插件关了 → 立刻收
                if not gate_on:
                    self.gain = 0.0
                elif active:
                    self.gain = min(1.0, self.gain + dt / self.fade_in)
                else:
                    self.gain = max(0.0, self.gain - dt / self.fade_out)
                gain = self.gain

                if gain > 0.001:
                    if not shown:
                        shown = True
                        for layer in self.layers + [self.label_layer]:
                            layer.show(True)
                    if now >= next_frame:
                        next_frame = now + 1.0 / self.fps
                        if active:
                            phase = (phase + 0.012) % 1.0
                        self._paint(active, phase, gain)
                    key = (label_text(label), active, round(gain, 2))
                    if key != drawn:
                        drawn = key
                        self.label_layer.blit(_label_image(key[0], self.LABEL_W, self.LABEL_H, active, gain))
                elif shown:
                    shown = False
                    for layer in self.layers + [self.label_layer]:
                        layer.show(False)
                    drawn = None
                # 亮着的时候跟手一点，彻底藏好以后别空转
                time.sleep(0.004 if (gain > 0.001 or active) else 0.02)
            except Exception as e:
                self._destroy(f"{type(e).__name__}: {e}")
                return


INDICATOR = Indicator()

# 屏幕上的指示灯（四边蓝框 + 右下角牌子）开着。
# 上一次为什么关：窗口建在一个只睡觉的线程里，没有消息泵，五秒后 Windows 判它「未响应」，
# 整屏被一张黑底盖住（人看到全黑 + 四边蓝光，点一下弹「Python 未响应」）。现在那个线程自己泵消息，
# 每秒用 IsHungAppWindow 盯一次，一旦被判未响应就当场销毁窗口退出，宁可没有提示也不挡屏幕。
INDICATOR_ENABLED = True

# 屏幕上那块小牌子写什么：看屏幕的几件事说「正在看屏幕」，动手的说「正在操作」
TOOL_LABEL = {"screenshot": "正在看屏幕", "list_windows": "正在看屏幕", "read_clipboard": "正在看屏幕",
              "wait_for_change": "正在看屏幕"}

# 牌子是人看的，汉字和英文两套；页面把当前语言写进 ui-lang.json（转发层负责），这里读它。
# 读不到、文件坏了都当中文：宁可牌子还是老样子，也不能因为一个文件把指示灯搞挂。
LANG_FILE = ROOT_DIR / "ui-lang.json"
LABEL_EN = {"待命": "Idle", "正在操作": "Working", "正在看屏幕": "Looking at screen",
            "等你确认": "Waiting for you"}
_LANG = {"v": "zh", "at": 0.0}


def ui_lang() -> str:
    """当前页面语言，两秒看一眼文件就够（牌子只在换字时才重画）。"""
    now = time.time()
    if now - _LANG["at"] > 2.0:
        _LANG["at"] = now
        try:
            _LANG["v"] = "en" if json.loads(LANG_FILE.read_text(encoding="utf-8")).get("lang") == "en" else "zh"
        except (OSError, ValueError):
            _LANG["v"] = "zh"
    return _LANG["v"]


def label_text(zh: str) -> str:
    """牌子上的字：页面是英文就换成英文那句，没准备英文就照旧写中文。"""
    return LABEL_EN.get(zh, zh) if ui_lang() == "en" else zh


def screen_size() -> tuple[int, int]:
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def capture() -> Image.Image:
    """整屏物理像素。Pillow 的抓屏在锁屏/安全桌面上会失败，退到 .NET 的 CopyFromScreen。

    include_layered_windows=True：别的程序的分层窗口（浮层、提示条、某些播放器）也是屏幕的一部分，
    模型该看得见。我们自己那圈蓝框另有办法避开——四个窗口都声明了不参与抓屏（WDA_EXCLUDEFROMCAPTURE）。"""
    try:
        return ImageGrab.grab(all_screens=True, include_layered_windows=True)
    except OSError as e:
        log(f"Pillow 抓屏失败（{e}），改用 CopyFromScreen")
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    raw = TMP_DIR / "fallback-shot.png"
    w, h = screen_size()
    script = (
        "Add-Type -AssemblyName System.Drawing; "
        f"$b=New-Object Drawing.Bitmap {w},{h}; "
        "$g=[Drawing.Graphics]::FromImage($b); "
        f"$g.CopyFromScreen(0,0,0,0,$b.Size); $b.Save('{raw}'); $b.Dispose()"
    )
    subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                    "-Command", script], capture_output=True, timeout=30)
    return Image.open(raw).convert("RGB")


def save_shot(img: Image.Image) -> pathlib.Path:
    day = time.strftime("%Y%m%d")
    folder = SHOT_DIR / day
    folder.mkdir(parents=True, exist_ok=True)
    name = time.strftime("shot-%H%M%S-") + f"{int(time.time() * 1000) % 1000:03d}.png"
    path = folder / name
    img.save(path, "PNG")
    clean_shots()
    return path


def window_title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buf, 512)
    return buf.value


def process_name(pid: int) -> str:
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return os.path.basename(buf.value)
    finally:
        kernel32.CloseHandle(h)
    return ""


def foreground() -> tuple[str, str]:
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "", ""
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return window_title(hwnd), process_name(pid.value)


def visual_sig() -> tuple[str, str]:
    """很小的一份画面指纹 + 前台窗口，用来判断动作后画面有没有变（不存图、不写日志）。"""
    try:
        thumb = capture().convert("L").resize((64, 36), Image.BILINEAR)
        screen = hashlib.sha1(thumb.tobytes()).hexdigest()[:12]
    except Exception as e:
        log(f"画面指纹失败：{e}")
        screen = ""
    title, proc = foreground()
    return screen, f"{title}|{proc}"


def verify_seconds(a: dict) -> float:
    v = a.get("verify_wait")
    if v is None:
        return 1.0
    try:
        return max(0.0, min(5.0, float(v)))
    except (TypeError, ValueError):
        return 1.0


def verify_change(before, timeout: float) -> str:
    """动作后等一小会看画面/前台窗口变没变；给模型一句回执，别让它以为工具成功就是动作生效。"""
    if not before or timeout <= 0:
        return ""
    started = time.time()
    end = started + timeout
    cur = visual_sig()
    while cur == before and time.time() < end:
        time.sleep(0.12)
        cur = visual_sig()
    title, proc = foreground()
    who = title or "none"
    if cur != before:
        return f"; screen/window changed after {time.time() - started:.1f}s (foreground: {who})"
    return (f"; no visible change in {timeout:.1f}s yet (foreground: {who}); "
            f"screenshot or wait_for_change to check")


def grid_overlay(img: Image.Image, step: int, label_step: int, offset: tuple[int, int] = (0, 0)) -> Image.Image:
    """在截图上叠一层坐标网格：细蓝线 + 边上标数字，模型直接读坐标，不用凭感觉估像素。
    offset 是这块图在屏幕上的左上角，标出来的数字一律是屏幕坐标。"""
    base = img.convert("RGBA")
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    w, h = base.size
    ox, oy = offset
    for x in range(step - ox % step, w, step):
        d.line([(x, 0), (x, h)], fill=(90, 185, 255, 60), width=1)
    for y in range(step - oy % step, h, step):
        d.line([(0, y), (w, y)], fill=(90, 185, 255, 60), width=1)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", max(15, min(26, step // 8)))
    except OSError:
        font = ImageFont.load_default()
    for x in range(label_step - ox % label_step, w, label_step):
        d.text((x + 3, 3), str(x + ox), font=font, fill=(150, 220, 255, 240))
    for y in range(label_step - oy % label_step, h, label_step):
        d.text((3, y + 2), str(y + oy), font=font, fill=(150, 220, 255, 240))
    return Image.alpha_composite(base, layer).convert("RGB")


def t_screenshot(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    img = capture()
    full_w, full_h = img.size
    note = []
    region = None
    if isinstance(a.get("region"), dict):
        region = a["region"]
    if region:
        try:
            x, y = int(region.get("x", 0)), int(region.get("y", 0))
            w, h = int(region.get("w")), int(region.get("h"))
        except (TypeError, ValueError):
            raise Refused("region must be {x,y,w,h}, four ints.")
        if w <= 0 or h <= 0:
            raise Refused("region w and h must be > 0.")
        x, y = max(0, min(full_w - 1, x)), max(0, min(full_h - 1, y))
        w, h = min(w, full_w - x), min(h, full_h - y)
        img = img.crop((x, y, x + w, y + h))
        img = grid_overlay(img, 50, 100, (x, y))
        zoom = max(1, min(4, int(a.get("zoom") or 2)))
        if zoom > 1:
            img = img.resize((img.width * zoom, img.height * zoom), Image.LANCZOS)
        note.append(f"region {x},{y} {w}x{h} @{zoom}x; grid 50px/100 labels, screen px")
    if not region:
        img = grid_overlay(img, 200, 400)
        note.append("full screen; grid 200px/400 labels, screen px")
    path = save_shot(img)
    title, proc = foreground()
    head = (f"screen {full_w}x{full_h} physical px, foreground: {title or 'none'}"
            + (f" ({proc})" if proc else ""))
    text = head + ". " + "; ".join(note) + f"\nshot: {path}"
    rgb = img.convert("RGB")
    png = io.BytesIO()
    rgb.save(png, "PNG")
    jpg = io.BytesIO()
    rgb.save(jpg, "JPEG", quality=88, optimize=True)
    raw_png, raw_jpg = png.getvalue(), jpg.getvalue()
    # 哪个小发哪个：整屏 PNG 动辄几 MB，JPEG 一般小一个数量级，本地模型传图、解码都轻很多
    if len(raw_jpg) < len(raw_png):
        mime, data = "image/jpeg", base64.b64encode(raw_jpg).decode("ascii")
    else:
        mime, data = "image/png", base64.b64encode(raw_png).decode("ascii")
    return [{"type": "text", "text": text},
            {"type": "image", "data": data, "mimeType": mime}]


# ---------------------------------------------------------------- 鼠标
MOUSEEVENTF = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}


def move_to(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.02)


def mouse_click(x: int, y: int, button: str = "left", double: bool = False) -> None:
    down, up = MOUSEEVENTF.get(button, MOUSEEVENTF["left"])
    move_to(x, y)
    times = 2 if double else 1
    for _ in range(times):
        user32.mouse_event(down, 0, 0, 0, 0)
        time.sleep(0.02)
        user32.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.06)


def mouse_drag(x1: int, y1: int, x2: int, y2: int, button: str = "left") -> None:
    down, up = MOUSEEVENTF.get(button, MOUSEEVENTF["left"])
    move_to(x1, y1)
    user32.mouse_event(down, 0, 0, 0, 0)
    steps = 12
    for i in range(1, steps + 1):
        move_to(round(x1 + (x2 - x1) * i / steps), round(y1 + (y2 - y1) * i / steps))
        time.sleep(0.012)
    user32.mouse_event(up, 0, 0, 0, 0)


# ---------------------------------------------------------------- 键盘
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK = {"enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
      "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
      "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
      "ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "meta": 0x5B,
      "capslock": 0x14, "printscreen": 0x2C, "pause": 0x13,
      **{f"f{i}": 0x6F + i for i in range(1, 13)}}


def _send(inputs: list) -> None:
    if not inputs:
        return
    arr = (INPUT * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def _key(vk: int, scan: int = 0, flags: int = 0) -> INPUT:
    item = INPUT()
    item.type = 1                                   # INPUT_KEYBOARD
    item.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0)
    return item


def tap_key(vk: int) -> None:
    _send([_key(vk), _key(vk, 0, KEYEVENTF_KEYUP)])


def type_text(text: str) -> None:
    """直接按字符发（unicode），中文、符号都能进去；换行和 Tab 走真正的按键。"""
    for ch in str(text):
        if ch == "\n":
            tap_key(VK["enter"])
            time.sleep(0.05)
            continue
        if ch == "\t":
            tap_key(VK["tab"])
            time.sleep(0.03)
            continue
        if ch == "\r":
            continue
        wide = ch.encode("utf-16-le")
        for j in range(0, len(wide), 2):
            code = int.from_bytes(wide[j:j + 2], "little")
            _send([_key(0, code, KEYEVENTF_UNICODE), _key(0, code, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)])
            time.sleep(0.006)


def parse_hotkey(spec: str) -> list[int]:
    parts = [p.strip().lower() for p in re.split(r"[+]", str(spec)) if p.strip()]
    if not parts:
        raise Refused("hotkey is empty; write it like ctrl+s.")
    vks = []
    for p in parts:
        if p in VK:
            vks.append(VK[p])
        elif len(p) == 1:
            vks.append(ord(p.upper()))
        else:
            raise Refused(f"unknown key: {p}. Use ctrl/alt/shift/win, a-z, 0-9, enter/tab/esc/"
                          f"backspace/delete/home/end/pageup/pagedown/arrows/f1-f12.")
    return vks


def press_combo(vks: list[int]) -> None:
    seq = [_key(v) for v in vks]
    for v in reversed(vks):
        seq.append(_key(v, 0, KEYEVENTF_KEYUP))
    _send(seq)


# ---------------------------------------------------------------- UI Automation（经 PowerShell）
UIA_SCRIPT = r"""$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
$AE = [System.Windows.Automation.AutomationElement]
$TS = [System.Windows.Automation.TreeScope]
$name = $env:CU_NAME
$wantType = $env:CU_TYPE
$action = $env:CU_ACTION
$wantWindow = $env:CU_WINDOW

$root = $AE::RootElement
$scopeOk = $true
$wantHwnd = $env:CU_HWND
if ($wantHwnd) {
    # 按窗口句柄精确限定，不靠标题去猜；句柄失效就什么也不找，绝不退回整屏
    $scopeOk = $false
    try {
        $el = $AE::FromHandle([IntPtr][int64]$wantHwnd)
        if ($el) { $root = $el; $scopeOk = $true }
    } catch { }
}
elseif ($wantWindow) {
    # 按标题限定；找不到这个窗口就空手回去，否则会在整个桌面上找到别处同名控件
    $scopeOk = $false
    foreach ($k in $root.FindAll($TS::Children, [System.Windows.Automation.Condition]::TrueCondition)) {
        if ($k.Current.Name -and $k.Current.Name -like "*$wantWindow*") { $root = $k; $scopeOk = $true; break }
    }
}

function Get-Info($el) {
    $r = $el.Current.BoundingRectangle
    $inv = $false
    try { $null = $el.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern); $inv = $true } catch { }
    @{
        name   = [string]$el.Current.Name
        type   = [string]$el.Current.ControlType.ProgrammaticName
        x      = [int]$r.X
        y      = [int]$r.Y
        w      = [int]$r.Width
        h      = [int]$r.Height
        off    = [bool]$el.Current.IsOffscreen
        invoke = $inv
    }
}

if ($action -eq 'focused') {
    $f = $null
    try { $f = Get-Info ([System.Windows.Automation.AutomationElement]::FocusedElement) } catch { }
    @{ count = 0; invoked = $false; matches = @(); focus = $f; focused = ($null -ne $f) } |
        ConvertTo-Json -Depth 5 -Compress
    exit 0
}
if (-not $scopeOk) {
    @{ count = 0; invoked = $false; matches = @(); scope = $false } | ConvertTo-Json -Depth 5 -Compress
    exit 0
}

$matches = @()
if ($name) {
    $cond = New-Object System.Windows.Automation.PropertyCondition($AE::NameProperty, $name)
    foreach ($el in $root.FindAll($TS::Descendants, $cond)) { $matches += , (Get-Info $el) }
    if ($matches.Count -eq 0) {
        $i = 0
        foreach ($el in $root.FindAll($TS::Descendants, [System.Windows.Automation.Condition]::TrueCondition)) {
            $i++
            if ($i -gt 6000) { break }
            $n = [string]$el.Current.Name
            if ($n -and $n -like "*$name*") { $matches += , (Get-Info $el) }
        }
    }
}
if ($wantType) { $matches = @($matches | Where-Object { $_.type -like "*$wantType" }) }

$invoked = $false
if ($action -eq 'invoke') {
    foreach ($m in $matches) {
        if ($m.off -or -not $m.invoke) { continue }
        $cond = New-Object System.Windows.Automation.PropertyCondition($AE::NameProperty, $m.name)
        foreach ($el in $root.FindAll($TS::Descendants, $cond)) {
            try { ($el.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)).Invoke(); $invoked = $true; break } catch { }
        }
        if ($invoked) { break }
    }
}
if ($action -eq 'focus') {
    foreach ($m in $matches) {
        if ($m.off) { continue }
        $cond = New-Object System.Windows.Automation.PropertyCondition($AE::NameProperty, $m.name)
        foreach ($el in $root.FindAll($TS::Descendants, $cond)) {
            try { $el.SetFocus(); break } catch { }
        }
        break
    }
}

@{ count = [int]$matches.Count; invoked = [bool]$invoked; scope = [bool]$scopeOk;
   matches = @($matches | Select-Object -First 12) } | ConvertTo-Json -Depth 5 -Compress
"""


def ensure_uia_script() -> pathlib.Path:
    try:
        if not UIA_PS1.is_file() or UIA_PS1.read_text(encoding="utf-8") != UIA_SCRIPT:
            TMP_DIR.mkdir(parents=True, exist_ok=True)
            UIA_PS1.write_text(UIA_SCRIPT, encoding="utf-8-sig")
    except OSError as e:
        log(f"写不了 UIA 脚本：{e}")
    return UIA_PS1


def uia(name: str, action: str = "find", type_name: str = "", window: str = "", hwnd=None) -> dict:
    """问 UI Automation：找一个控件，或者看现在焦点在谁身上（action="focused"）。
    window 是窗口标题的一部分；hwnd 给了就精确限定在那一个窗口里（优先于 window）。"""
    ensure_uia_script()
    env = {**os.environ, "CU_NAME": name, "CU_ACTION": action, "CU_TYPE": type_name, "CU_WINDOW": window,
           "CU_HWND": str(int(hwnd)) if hwnd else ""}
    try:
        p = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                            "-ExecutionPolicy", "Bypass", "-File", str(UIA_PS1)],
                           capture_output=True, timeout=40, env=env)
    except subprocess.TimeoutExpired:
        raise Refused("control lookup timed out (40s); screenshot and click x,y instead.")
    out = p.stdout.decode("utf-8", "replace").strip()
    at = out.find("{")
    if at < 0:
        err = p.stderr.decode("utf-8", "replace").strip()[:300]
        raise Refused(f"control lookup returned nothing: {err or out[:200]}")
    try:
        data = json.loads(out[at:])
    except ValueError:
        raise Refused(f"unparsable control lookup output: {out[at:at + 200]}")
    matches = data.get("matches") or []
    if isinstance(matches, dict):
        matches = [matches]
    data["matches"] = matches
    data["invoked"] = bool(data.get("invoked"))
    return data


def foreground_window() -> dict | None:
    """现在最前面那个窗口。标题为空也照给——按句柄限定范围，不能因为没标题就放宽成整屏。

    注意不能只查 enum_windows：前台可能是没标题的壳层窗口（锁屏、任务栏浮层），
    它不在「有标题的可见窗口」里；那样返回 None 会让调用方悄悄在整个桌面上找。"""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    root = user32.GetAncestor(hwnd, 2) or hwnd              # GA_ROOT：浮层挂在谁下面就归谁
    for w in enum_windows():
        if w["hwnd"] == root:
            return w
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(root, ctypes.byref(pid))
    rect = wt.RECT()
    user32.GetWindowRect(root, ctypes.byref(rect))
    return {"hwnd": int(root), "title": window_title(root), "pid": pid.value,
            "process": process_name(pid.value),
            "rect": [rect.left, rect.top, rect.right, rect.bottom],
            "minimized": bool(user32.IsIconic(root)), "foreground": True}


def focus_now() -> dict | None:
    """现在键盘焦点在谁身上：{name, type, x, y, w, h}，拿不到就给 None。"""
    try:
        return uia("", "focused").get("focus")
    except Exception:
        return None


def focus_line() -> str:
    """点完一句交代：点到没点到能接收输入的地方，看得见。"""
    try:
        data = uia("", "focused")
    except Exception as e:
        return f"focus: unknown ({e})"
    if data.get("focused") is False:                # UIA 查通了，但桌面上没有焦点元素
        return "focus: none"
    f = data.get("focus") or {}
    kind = str(f.get("type") or "").split(".")[-1]
    name = str(f.get("name") or "").strip()
    if name or kind:
        where = f" @{f.get('x')},{f.get('y')} {f.get('w')}x{f.get('h')}" if f.get("w") else ""
        return f'focus: {kind or "?"} "{name or "(unnamed)"}"{where}'
    return "focus: none"


def pick_match(matches: list, prefer_invoke: bool = False) -> dict | None:
    """挑一个能点的：先排除看不见、没有尺寸的；要点的时候优先能走控件接口的那个。"""
    usable = [m for m in matches if not m.get("off") and m.get("w", 0) > 0 and m.get("h", 0) > 0]
    if not usable:
        return None
    if prefer_invoke:
        invokable = [m for m in usable if m.get("invoke")]
        if invokable:
            usable = invokable
    usable.sort(key=lambda m: (m.get("w", 0) * m.get("h", 0), str(m.get("type"))))
    return usable[0]


# ---------------------------------------------------------------- 窗口
def enum_windows() -> list[dict]:
    out: list[dict] = []
    ptr = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            title = window_title(hwnd)
            if not title:
                return True
            if title.startswith("strata-cu-"):      # 指示灯自己的五个分层窗，别混进窗口清单里烦模型
                return True
            pid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            rect = wt.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            out.append({"hwnd": int(hwnd), "title": title, "pid": pid.value,
                        "process": process_name(pid.value),
                        "rect": [rect.left, rect.top, rect.right, rect.bottom],
                        "minimized": bool(user32.IsIconic(hwnd))})
        except Exception:
            pass
        return True

    user32.EnumWindows(ptr(cb), 0)
    fg = user32.GetForegroundWindow()
    for w in out:
        w["foreground"] = w["hwnd"] == fg
    return out


def find_window(which: str) -> dict:
    which = str(which or "").strip()
    if not which:
        raise Refused("need a window: part of its title, or a process name (msedge, explorer).")
    wins = enum_windows()
    low = which.lower()
    if which.isdigit():
        for w in wins:
            if w["hwnd"] == int(which):
                return w
    exact = [w for w in wins if w["title"] == which]
    if exact:
        return exact[0]
    # 进程名优先于标题里凑巧带了这几个字（比如标题是 "C:\\Windows\\system32\\cmd.exe" 的终端窗口）
    by_proc = [w for w in wins if (w["process"] or "").lower() in (low, low + ".exe")]
    if by_proc:
        by_proc.sort(key=lambda w: (not w["foreground"], len(w["title"])))
        return by_proc[0]
    hits = [w for w in wins if low in w["title"].lower()]
    if not hits:
        raise Refused(f'no window with "{which}" in its title or process name; see list_windows.')
    if low.endswith(".exe"):
        titles = "; ".join(f"{w['process']} | {w['title'][:40]}" for w in hits[:5])
        raise Refused(f'no window from process "{which}"; these windows only have it in the title: {titles}. '
                      f'Pass a distinctive part of the title.')
    # 标题命中取最短的那个（最具体）
    hits.sort(key=lambda w: (not w["foreground"], len(w["title"])))
    return hits[0]


def t_list_windows(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    wins = enum_windows()
    if not wins:
        return "no visible titled windows."
    lines = [f"{len(wins)} visible windows (physical px):"]
    for w in wins[:40]:
        l, t, r, b = w["rect"]
        mark = " <- foreground" if w["foreground"] else ""
        mini = " (minimized)" if w["minimized"] else ""
        lines.append(f"[{w['hwnd']}] {w['process'] or '?'} | {w['title'][:80]}{mini} | "
                     f"{l},{t} {r - l}x{b - t}{mark}")
    return "\n".join(lines)


def bring_to_front(w: dict) -> bool:
    hwnd = w["hwnd"]
    SW_RESTORE, SW_SHOW = 9, 5
    if w["minimized"]:
        user32.ShowWindow(hwnd, SW_RESTORE)
    user32.ShowWindow(hwnd, SW_SHOW)
    try:
        user32.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(0.35)
    if user32.GetForegroundWindow() == hwnd:
        return True
    # 前台锁的常见绕法：把当前前台线程的输入挂到自己线程上再来一次
    try:
        fg = user32.GetForegroundWindow()
        fg_pid = wt.DWORD(0)
        cur = kernel32.GetCurrentThreadId()
        fg_thread = user32.GetWindowThreadProcessId(fg, ctypes.byref(fg_pid)) if fg else 0
        if fg_thread:
            user32.AttachThreadInput(fg_thread, cur, True)
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        if fg_thread:
            user32.AttachThreadInput(fg_thread, cur, False)
    except Exception:
        pass
    time.sleep(0.3)
    return user32.GetForegroundWindow() == hwnd


def t_activate(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    w = find_window(a.get("window") or a.get("title") or "")
    require("window", f"把窗口「{w['title'][:60]}」切到前台。", f'bring "{w["title"][:60]}" to the foreground')
    ok = bring_to_front(w)
    if ok:
        return f'activated "{w["title"][:80]}"'
    return (f'"{w["title"][:80]}" is shown but could not take the foreground (Windows blocked it); '
            f'screenshot to confirm where it is.')


def t_minimize(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    w = find_window(a.get("window") or a.get("title") or "")
    require("window", f"把窗口「{w['title'][:60]}」最小化。", f'minimize "{w["title"][:60]}"')
    user32.ShowWindow(w["hwnd"], 6)                  # SW_MINIMIZE
    return f'minimized "{w["title"][:80]}"'


def t_close(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    w = find_window(a.get("window") or a.get("title") or "")
    require("window", f"关掉窗口「{w['title'][:60]}」。关窗口可能丢东西，先想清楚。",
            f'close "{w["title"][:60]}" (the app may lose unsaved work)')
    user32.PostMessageW(w["hwnd"], 0x0010, 0, 0)     # WM_CLOSE
    return f'close requested for "{w["title"][:80]}" (the app may still ask to save)'


# ---------------------------------------------------------------- 剪贴板
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def open_clipboard() -> bool:
    for _ in range(20):
        if user32.OpenClipboard(None):
            return True
        time.sleep(0.05)
    return False


def t_read_clipboard(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    if not open_clipboard():
        raise Refused("clipboard is locked by another program; retry in a moment.")
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return "clipboard has no text (empty, or holds an image/files)."
        ptr = kernel32.GlobalLock(handle)
        try:
            text = ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
    if len(text) > MAX_OUT:
        text = text[:MAX_OUT] + f"\n... [truncated, {len(text)} chars in all]"
    return text or "clipboard holds an empty string."


def t_write_clipboard(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    text = str(a.get("text") or "")
    if not text:
        raise Refused("text is empty, nothing to write.")
    require("clipboard", f"把 {len(text)} 个字符写进剪贴板，会盖掉现在的内容。",
            f"overwrite the clipboard with {len(text)} chars")
    if not open_clipboard():
        raise Refused("clipboard is locked by another program; retry in a moment.")
    try:
        user32.EmptyClipboard()
        size = (len(text) + 1) * ctypes.sizeof(ctypes.c_wchar)
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            raise Refused("couldn't allocate clipboard memory.")
        ptr = kernel32.GlobalLock(handle)
        try:
            ctypes.memmove(ptr, ctypes.create_unicode_buffer(text), size)
        finally:
            kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            raise Refused("clipboard write failed.")
    finally:
        user32.CloseClipboard()
    return f"wrote {len(text)} chars to the clipboard; paste with ctrl+v."


# ---------------------------------------------------------------- 各个动作
def _candidate_lines(name: str, scope_title: str, usable: list[dict]) -> str:
    where = f' in "{scope_title}"' if scope_title else ""
    items = []
    for i, m in enumerate(usable[:12]):
        kind = str(m.get("type") or "").split(".")[-1] or "?"
        items.append(f"[{i}] {kind} @{m['x']},{m['y']} {m['w']}x{m['h']}"
                     + (" (invokable)" if m.get("invoke") else ""))
    return f'{len(usable)} matches for "{name}"{where}: ' + "; ".join(items) + ". Pass index."


def t_click(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    name = str(a.get("name") or "").strip()
    button = str(a.get("button") or "left").lower()
    if button not in MOUSEEVENTF:
        raise Refused("button must be left, right or middle.")
    double = a.get("double") is True
    drag_x, drag_y = a.get("drag_to_x"), a.get("drag_to_y")
    x, y = a.get("x"), a.get("y")
    how = ""                      # 页面上那句确认用的话（给人看，中文）
    how_en = ""                   # 同一句的英文镜像（页面语言是英文时用）
    hit = ""                      # 回给模型的那一小段：点到了什么

    # 按名字找的时候默认只看前台窗口：聊天记录里也有这几个字时会点错窗口，这就是那道锁。
    window = str(a.get("window") or "")
    scope_title, scope_hwnd = window, None
    if window:
        try:                                  # 能落到一个具体句柄就按句柄限定，比拿标题去猜准
            w = find_window(window)
            scope_title, scope_hwnd = w["title"], w["hwnd"]
        except Refused:
            pass                              # 落不到就交给 UIA 按标题找；它找不到就空手回
    elif a.get("all_windows") is not True:
        fg = foreground_window()
        if fg:
            scope_title, scope_hwnd = fg["title"], fg["hwnd"]
    scope_name = scope_title or ("(foreground window has no title)" if scope_hwnd else "")
    # 默认范围本来该是前台窗口；连句柄都拿不到时不退回整屏，正是这道锁要防的情形
    scope_lost = not window and a.get("all_windows") is not True and scope_hwnd is None

    # region 里给图内坐标：换算在插件里做，模型不用心算 x + 图内x/zoom
    region = a.get("region") if isinstance(a.get("region"), dict) else None
    if region and a.get("ix") is not None and a.get("iy") is not None:
        try:
            rx, ry = int(region.get("x", 0)), int(region.get("y", 0))
            zoom = max(1, min(4, int(a.get("zoom") or 2)))
            x, y = rx + int(a["ix"]) / zoom, ry + int(a["iy"]) / zoom
        except (TypeError, ValueError):
            raise Refused("region needs {x,y,w,h} ints; ix,iy are px in that crop; zoom = the factor used then.")
        how = f"截图区域 {rx},{ry} 里的图内坐标 {a['ix']},{a['iy']}（放大 {zoom} 倍）"
        how_en = f'click px {a["ix"]},{a["iy"]} of the crop at {rx},{ry} (@{zoom}x)'

    if name and x is None and y is None:
        if scope_lost:
            raise Refused("foreground window handle unavailable (just switched away, or screen locked); "
                          "not falling back to the whole desktop. Retry, or pass window= / all_windows=true.")
        data = uia(name, "find", str(a.get("control_type") or ""), scope_title, hwnd=scope_hwnd)
        if data.get("scope") is False:
            raise Refused(f'window "{scope_name or "given"}" is gone (maybe closed); not searching other windows. '
                          f'See list_windows.')
        usable = [m for m in (data.get("matches") or [])
                  if not m.get("off") and m.get("w", 0) > 0 and m.get("h", 0) > 0]
        dedup, seen = [], set()
        for m in usable:                       # 同一个位置被父子节点重复报上来的，只留一条
            cx, cy = m["x"] + m["w"] // 2, m["y"] + m["h"] // 2
            key = (cx // 4, cy // 4)
            if key in seen:
                continue
            seen.add(key)
            dedup.append(m)
        usable = dedup
        index = a.get("index")
        match = None
        if index is None:
            if len(usable) > 1:
                raise Refused(_candidate_lines(name, scope_name, usable))
            match = usable[0] if usable else None
        else:
            try:
                match = usable[int(index)]
            except (TypeError, ValueError, IndexError):
                match = None
            if match is None:
                raise Refused(f"index={index} out of range; "
                              + (_candidate_lines(name, scope_name, usable) if usable else f'no "{name}" found.'))
        if match is None:
            raw = data.get("matches") or []
            near = "; ".join(f'{m.get("name")} ({str(m.get("type")).split(".")[-1]})' for m in raw[:5])
            where = (f'window "{scope_name}"' if window else f'foreground window "{scope_name}"') \
                if scope_name else "foreground window"
            raise Refused(f'no clickable control "{name}" in {where}'
                          + (f"; {len(raw[:5])} near: {near}" if near else "")
                          + ". Use screenshot + x,y, or window=/all_windows=true.")
        x, y = match["x"] + match["w"] // 2, match["y"] + match["h"] // 2
        kind = str(match.get("type")).split(".")[-1] or "?"
        how = f"控件「{match['name']}」（{kind}）的中心"
        how_en = f'the center of {kind.lower()} "{match["name"]}"'
        hit = f' ({kind.lower()} "{match["name"]}")'
        if button == "left" and not double and drag_x is None and len(usable) == 1 and match.get("invoke"):
            require("click", f"点一下{how}。", how_en)
            wait = verify_seconds(a)
            before = visual_sig() if wait > 0 else None
            done = uia(name, "invoke", str(a.get("control_type") or ""), scope_title, hwnd=scope_hwnd)
            if done.get("invoked"):
                return f'invoked "{match["name"]}" ({kind})' + verify_change(before, wait)
    elif x is None or y is None:
        raise Refused("give name (control text) or x,y (physical px) or region + ix,iy; "
                      "region alone doesn't say where to click.")

    if how == "" and name:
        how = f"控件「{name}」"
        how_en = f'control "{name}"'
    try:
        x, y = int(round(float(x))), int(round(float(y)))
    except (TypeError, ValueError):
        raise Refused("x,y must be ints (physical px).")

    sw, sh = screen_size()
    if not (0 <= x < sw and 0 <= y < sh):
        raise Refused(f"{x},{y} out of screen ({sw}x{sh}).")

    wait = verify_seconds(a)
    if drag_x is not None and drag_y is not None:
        require("click", f"把鼠标从 {x},{y} 拖到 {int(drag_x)},{int(drag_y)}。",
                f"drag the mouse from {x},{y} to {int(drag_x)},{int(drag_y)}")
        before = visual_sig() if wait > 0 else None
        mouse_drag(x, y, int(drag_x), int(drag_y), button)
        return (f"dragged {x},{y} -> {int(drag_x)},{int(drag_y)}; {focus_line()}"
                + verify_change(before, wait))

    action = ("双击" if double else "右键" if button == "right" else "单击")
    action_en = "double-click" if double else "right-click" if button == "right" else "click"
    verb = "double-clicked" if double else "right-clicked" if button == "right" else "clicked"
    require("click", f"在屏幕 {x},{y} 处{action}" + (f"（{how}）" if how else "") + "。",
            f"{action_en} at screen {x},{y}" + (f" ({how_en})" if how_en else ""))
    before = visual_sig() if wait > 0 else None
    mouse_click(x, y, button, double)
    time.sleep(0.18 if not double else 0.28)          # 给页面一点时间把焦点落下去
    return f"{verb} {x},{y}{hit}; {focus_line()}" + verify_change(before, wait)


def t_type(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    text = str(a.get("text") or "")
    if not text:
        raise Refused("text is empty.")
    target = str(a.get("name") or "").strip()
    if target:
        uia(target, "focus", str(a.get("control_type") or ""), str(a.get("window") or ""))
        time.sleep(0.2)
    where_zh = f"控件「{target}」" if target else "当前焦点"
    where_en = f'control "{target}"' if target else "the current focus"
    more = "..." if len(text) > 60 else ""
    require("type", f"往{where_zh}里输入：{text[:60]}" + ("..." if len(text) > 60 else ""),
            f"type {len(text)} chars into {where_en}: {text[:60]}{more}")
    wait = verify_seconds(a)
    before = visual_sig() if wait > 0 else None
    type_text(text)
    return f"typed {len(text)} chars." + verify_change(before, wait)


def t_hotkey(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    spec = str(a.get("keys") or a.get("key") or "")
    vks = parse_hotkey(spec)
    require("hotkey", f"按 {spec}。", f"press {spec}")
    wait = verify_seconds(a)
    before = visual_sig() if wait > 0 else None
    press_combo(vks)
    time.sleep(0.1)
    return f"pressed {spec}" + verify_change(before, wait)


def t_scroll(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    amount = int(a.get("amount") or 3)
    if amount == 0:
        raise Refused("amount must not be 0; positive scrolls up, negative down.")
    if a.get("x") is not None and a.get("y") is not None:
        move_to(int(a["x"]), int(a["y"]))
    require("scroll", f"把滚轮滚 {amount} 格（正数向上）。",
            f"scroll the wheel {amount} notches ({'up' if amount > 0 else 'down'})")
    wait = verify_seconds(a)
    before = visual_sig() if wait > 0 else None
    for _ in range(min(10, abs(amount))):
        user32.mouse_event(0x0800, 0, 0, 120 if amount > 0 else -120, 0)   # MOUSEEVENTF_WHEEL
        time.sleep(0.03)
    return f"scrolled {min(10, abs(amount))} notches" + verify_change(before, wait)


def t_wait(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    seconds = float(a.get("seconds") or 2)
    seconds = max(0.2, min(30.0, seconds))
    end = time.time() + seconds
    while time.time() < end:
        ensure_alive()
        time.sleep(min(0.2, max(0.02, end - time.time())))
    return f"waited {seconds:.1f}s"


def t_launch(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    target = str(a.get("path") or a.get("command") or "").strip()
    if not target:
        raise Refused("give path (program or file) or command (command line).")
    require("launch", f"启动「{target[:120]}」。", f'launch "{target[:120]}"')
    wait = verify_seconds(a)
    before = visual_sig() if wait > 0 else None
    if os.path.exists(target):
        os.startfile(target)                        # noqa: S606 - 这是 Windows 侧的启动入口
        return f'opened "{target}" with its default app.' + verify_change(before, wait)
    flags = 0x00000008 | 0x00000200                 # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen(target, shell=True, creationflags=flags, cwd=str(pathlib.Path.home()))
    return f'started "{target[:120]}".' + verify_change(before, wait)


def t_wait_change(a: dict):
    plugin_gate.guard("computer")
    ensure_alive()
    try:
        timeout = max(0.2, min(30.0, float(a.get("timeout") or 5)))
    except (TypeError, ValueError):
        timeout = 5.0
    base = visual_sig()
    started = time.time()
    end = started + timeout
    while time.time() < end:
        ensure_alive()
        time.sleep(0.15)
        if visual_sig() != base:
            title, proc = foreground()
            return f"changed after {time.time() - started:.1f}s; foreground: {title or 'none'} ({proc})"
    title, proc = foreground()
    return f"no change in {timeout:.1f}s; foreground: {title or 'none'} ({proc})"


TOOLS = [
    {
        "name": "screenshot",
        "description": "Physical-px screen + grid; image, size, foreground title. region={x,y,w,h}; zoom 1-4 (default 2).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "region": {
                    "type": "object",
                    "properties": {
                        "x": {
                            "type": "integer"
                        },
                        "y": {
                            "type": "integer"
                        },
                        "w": {
                            "type": "integer"
                        },
                        "h": {
                            "type": "integer"
                        }
                    },
                    "required": [
                        "x",
                        "y",
                        "w",
                        "h"
                    ]
                },
                "zoom": {
                    "type": "integer"
                }
            }
        }
    },
    {
        "name": "click",
        "description": "Click name (visible text, foreground only; ambiguous -> use match index), region+ix,iy+zoom (crop, zoom default 2), or physical-px x,y; drag_to_x/y drags; all_windows=search all; window=title substring; control_type=Button/Edit; verify_wait=visible-change secs (0 off, default 1, max 5); reports focus.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string"
                },
                "index": {
                    "type": "integer"
                },
                "all_windows": {
                    "type": "boolean"
                },
                "region": {
                    "type": "object"
                },
                "ix": {
                    "type": "integer"
                },
                "iy": {
                    "type": "integer"
                },
                "zoom": {
                    "type": "integer"
                },
                "x": {
                    "type": "integer"
                },
                "y": {
                    "type": "integer"
                },
                "button": {
                    "type": "string",
                    "enum": [
                        "left",
                        "right",
                        "middle"
                    ]
                },
                "double": {
                    "type": "boolean"
                },
                "drag_to_x": {
                    "type": "integer"
                },
                "drag_to_y": {
                    "type": "integer"
                },
                "window": {
                    "type": "string"
                },
                "control_type": {
                    "type": "string"
                },
                "verify_wait": {
                    "type": "number"
                }
            }
        }
    },
    {
        "name": "type",
        "description": "Type text at focus (CJK ok); name focuses first; enter/tab via hotkey.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string"
                },
                "name": {
                    "type": "string"
                },
                "control_type": {
                    "type": "string"
                },
                "window": {
                    "type": "string"
                },
                "verify_wait": {
                    "type": "number"
                }
            },
            "required": [
                "text"
            ]
        }
    },
    {
        "name": "hotkey",
        "description": "Press keys: ctrl+s, alt+f4, enter, win+d.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keys": {
                    "type": "string"
                },
                "verify_wait": {
                    "type": "number"
                }
            },
            "required": [
                "keys"
            ]
        }
    },
    {
        "name": "scroll",
        "description": "Scroll: + up, - down; x,y moves pointer; amount notches, default 3.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "amount": {
                    "type": "integer"
                },
                "x": {
                    "type": "integer"
                },
                "y": {
                    "type": "integer"
                },
                "verify_wait": {
                    "type": "number"
                }
            }
        }
    },
    {
        "name": "wait",
        "description": "Sleep (max 30s, default 2).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "seconds": {
                    "type": "number"
                }
            }
        }
    },
    {
        "name": "wait_for_change",
        "description": "Wait for screen/foreground visible change (max 30s); timeout default 5.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "timeout": {
                    "type": "number"
                }
            }
        }
    },
    {
        "name": "list_windows",
        "description": "Windows: hwnd, process, title, x,y WxH; foreground marked.",
        "inputSchema": {
            "type": "object",
            "properties": {}
        }
    },
    {
        "name": "activate",
        "description": "Bring window forward: title part or process (msedge).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {
                    "type": "string"
                }
            },
            "required": [
                "window"
            ]
        }
    },
    {
        "name": "minimize",
        "description": "Minimize window.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {
                    "type": "string"
                }
            },
            "required": [
                "window"
            ]
        }
    },
    {
        "name": "close",
        "description": "Close window; may lose unsaved data.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "window": {
                    "type": "string"
                }
            },
            "required": [
                "window"
            ]
        }
    },
    {
        "name": "read_clipboard",
        "description": "Read clipboard.",
        "inputSchema": {
            "type": "object",
            "properties": {}
        }
    },
    {
        "name": "write_clipboard",
        "description": "Write clipboard; paste: ctrl+v.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string"
                }
            },
            "required": [
                "text"
            ]
        }
    },
    {
        "name": "launch",
        "description": "Start program/file or command; activate if open.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string"
                },
                "command": {
                    "type": "string"
                },
                "verify_wait": {
                    "type": "number"
                }
            }
        }
    }
]
HANDLERS = {
    "screenshot": t_screenshot, "click": t_click, "type": t_type, "hotkey": t_hotkey,
    "scroll": t_scroll, "wait": t_wait, "wait_for_change": t_wait_change,
    "list_windows": t_list_windows,
    "activate": t_activate, "minimize": t_minimize, "close": t_close,
    "read_clipboard": t_read_clipboard, "write_clipboard": t_write_clipboard, "launch": t_launch,
}


def call_tool(name: str, a: dict):
    handler = HANDLERS.get(name)
    if handler is None:
        raise Refused(f"no such tool: {name}")
    if ask_pending_fresh():
        raise Refused("a question or confirmation is waiting for the person on the page; "
                      "computer actions are paused until they answer.")
    return handler(a)


# ---------------------------------------------------------------- MCP 传输
OUT_LOCK = threading.Lock()


def reply(msg_id, result) -> None:
    line = json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}, ensure_ascii=False) + "\n"
    with OUT_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def handle(msg) -> None:
    method, msg_id = msg.get("method"), msg.get("id")
    if msg_id is None:
        return
    if method == "initialize":
        reply(msg_id, {"protocolVersion": PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": "computer-use", "version": "1.0.0"}})
    elif method == "tools/list":
        reply(msg_id, {"tools": TOOLS})
    elif method == "tools/call":
        p = msg.get("params") or {}
        name, args = p.get("name", ""), p.get("arguments") or {}
        if not isinstance(args, dict):
            args = {}
        started = time.time()
        INDICATOR.note(TOOL_LABEL.get(name, "正在操作"), 1.2)   # 四边亮起来，牌子上写这一句
        try:
            out = call_tool(name, args)
            ms = int((time.time() - started) * 1000)
            if isinstance(out, list):
                content, detail = out, out[0].get("text", "") if out else ""
            else:
                content, detail = [{"type": "text", "text": str(out)}], str(out)
            audit(name, args, True, detail, ms)
            reply(msg_id, {"content": content, "isError": False})
        except plugin_gate.Closed as e:
            audit(name, args, False, str(e), int((time.time() - started) * 1000))
            reply(msg_id, {"content": [{"type": "text", "text": DENIED}], "isError": True})
        except Refused as e:
            audit(name, args, False, str(e), int((time.time() - started) * 1000))
            reply(msg_id, {"content": [{"type": "text", "text": str(e)}], "isError": True})
        except Exception as e:
            audit(name, args, False, f"{type(e).__name__}: {e}", int((time.time() - started) * 1000))
            reply(msg_id, {"content": [{"type": "text", "text": f"error: {type(e).__name__}: {e}"}],
                           "isError": True})
        finally:
            INDICATOR.note(TOOL_LABEL.get(name, "正在操作"), 1.0)   # 做完再多亮一会儿，别一闪就没
    elif method == "ping":
        reply(msg_id, {})
    else:
        reply(msg_id, {"content": [{"type": "text", "text": f"unknown method: {method}"}], "isError": True})


def main() -> int:
    # 协议规定 UTF-8。Windows 控制台默认代码页是 GBK，窗口标题里那些零宽字符之类的东西
    # 会在这层把整次回复撞成 UnicodeEncodeError，所以自己把两个流改成 UTF-8，不指望启动环境。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", newline="\n" if stream is sys.stdout else None)
        except (AttributeError, ValueError):
            pass
    SHOT_DIR.mkdir(parents=True, exist_ok=True)
    clean_shots()
    threading.Thread(target=watch_f12, daemon=True).start()
    log(f"ready, screen={screen_size()}, shots={SHOT_DIR}, danger={'on' if danger_on() else 'off'}")
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        for m in (msg if isinstance(msg, list) else [msg]):
            if isinstance(m, dict):
                handle(m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
