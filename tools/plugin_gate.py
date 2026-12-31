"""插件开关：页面设置抽屉里关掉一个插件之后，它自己的每个工具调用都先经过这里。

状态文件在模型目录根下的 plugins.json，跟 exec-danger.json 同一个写法：

    {"off": ["web"], "told": ["web"]}

`off` 是关着的插件（不在里面就是开着），`told` 是上一次已经告诉过模型的开关状态，
只供旧客户端兼容。网页用每条回答自己的开关记录，插件自己不看它。

这个模块被 tools/ 下每个 MCP 服务导入，只用标准库：Windows 的 Python 和 WSL 里的
python3 都能直接用，路径靠 __file__ 自己算，不写死。
"""
from __future__ import annotations

import json
import os
import pathlib

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
STATE_FILE = pathlib.Path(os.environ.get("STRATA_PLUGIN_FILE") or (ROOT_DIR / "plugins.json"))

# 给模型与页面看的中文名；配置里新加的插件没写在这里就用 id 顶上，不影响开关
NAMES = {"web": "联网检索", "local": "本机执行器", "ask": "反问", "computer": "电脑操作",
         "browser": "浏览器操作"}
# 页面切成英文时用的名字；缺了就让插件页面回落到 id
NAMES_EN = {"web": "Web search", "local": "Local executor", "ask": "Questions",
            "computer": "Computer use", "browser": "Browser control"}
# 页面那块开关里，名字下面那行小字；没写就不显示
DESCS = {"web": "搜索和抓网页", "local": "读写文件、跑命令", "ask": "停下来向你提问",
         "computer": "截屏、动鼠标键盘", "browser": "读页面、点按钮、填表单"}
DESCS_EN = {"web": "search and fetch pages", "local": "read and write files, run commands",
            "ask": "stop and ask you", "computer": "screenshots, mouse and keyboard",
            "browser": "read the page, click, fill forms"}


def name_of(pid: str, lang: str = "zh") -> str:
    """给模型看一律中文；页面按 lang 取，英文缺了就回落到中文名再回落到 id。"""
    if lang == "en":
        return NAMES_EN.get(pid) or NAMES.get(pid) or pid
    return NAMES.get(pid) or pid


def desc_of(pid: str, lang: str = "zh") -> str:
    return (DESCS_EN.get(pid) if lang == "en" else DESCS.get(pid)) or ""


def load() -> dict:
    """开关损坏或读取失败时不允许执行，不能把读取失败当成用户开启了插件。"""
    closed = {"off": [], "told": [], "all_off": True, "prev_off": []}
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return closed
    if not isinstance(data, dict) or not isinstance(data.get("all_off", False), bool):
        return closed
    off = data.get("off")
    if not isinstance(off, list) or not all(isinstance(x, str) for x in off):
        return closed
    told = data.get("told")
    prev = data.get("prev_off")
    return {"off": off,
            "told": [str(x) for x in told] if isinstance(told, list) else [],
            "all_off": data.get("all_off") is True,
            "prev_off": [str(x) for x in prev] if isinstance(prev, list) else []}


def is_on(pid: str) -> bool:
    state = load()
    return state.get("all_off") is not True and pid not in state["off"]


def save(state: dict) -> None:
    """整份写回去：先写临时文件再换名，读的人不会读到一半。"""
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    clean = {"off": [str(x) for x in state.get("off") or []],
             "told": [str(x) for x in state.get("told") or []],
             "all_off": state.get("all_off") is True,
             "prev_off": [str(x) for x in state.get("prev_off") or []]}
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE_FILE)


def guard(pid: str) -> None:
    """关着就抛 Closed；开着什么也不做。工具函数第一行调它。"""
    if not is_on(pid):
        raise Closed(pid)


class Closed(RuntimeError):
    """插件关着时抛这个，消息直接就是给模型看的那一句。"""

    def __init__(self, pid: str):
        super().__init__(f"插件「{name_of(pid)}」现在关着（用户在这台机器的设置里关的），这次没有执行。"
                         f"换一个不需要它的办法，或者直接告诉用户他把它关了。")
