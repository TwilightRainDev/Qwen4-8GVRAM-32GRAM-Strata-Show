"""chat-archive - 给 Strata 的聊天页做两层东西，纯标准库。

    python tools/chat-archive.py            （默认监听 127.0.0.1:18210，转发到 127.0.0.1:18220）

一层是透明反向代理：页面和接口都从这里过，页面拿到的 HTML 会被插一段脚本（tools/plugin.js）。
另一层是盘上的存档：页面自己把会话库镜像过来（POST /__x/mirror），这里落成 chats/<id>.json。
存档就是页面里的那份记录，不转换格式，载入时原样放回去。

页面上的提问表单、截断提示、系统提示词设置，也都走这里的 /__x/ 接口。

转发逐块进行，流式响应不会被攒成一坨；任何转发错误都原样回报，不会静默吞掉。
"""
from __future__ import annotations

import hmac
import http.client
import json
import os
import pathlib
import re
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import plugin_gate          # 同目录的插件开关：状态文件、名字、写回都在那边

BACKEND_HOST = os.environ.get("STRATA_ARCHIVE_BACKEND_HOST", "127.0.0.1")
BACKEND_PORT = int(os.environ.get("STRATA_ARCHIVE_BACKEND_PORT", "18220"))
LISTEN_HOST = os.environ.get("STRATA_ARCHIVE_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("STRATA_ARCHIVE_PORT", "18210"))
WAIT_S = float(os.environ.get("STRATA_ARCHIVE_WAIT_S", "0"))

# 对外那一层用的两件东西：STRATA_LAN_KEY 是这次启动现生成的 key（只活在内存里），
# STRATA_ARCHIVE_API_ONLY=1 表示只开 /v1/* 与 /health，页面和 /__x/* 一律 404。
# 内层不带这两项：它只听回环，靠绑定挡人。
LAN_KEY = os.environ.get("STRATA_LAN_KEY", "").strip()
API_ONLY = os.environ.get("STRATA_ARCHIVE_API_ONLY", "") not in ("", "0", "false", "False")

HERE = pathlib.Path(__file__).resolve().parent
ROOT_DIR = HERE.parent
CHATS_DIR = pathlib.Path(os.environ.get("STRATA_ARCHIVE_DIR") or (ROOT_DIR / "chats"))
PLUGIN = HERE / "plugin.js"
def _appearance_css() -> str:
    """plugin.js 里纸感/紫色的整段样式（标记之间）。首帧就要有它，否则刷新会先闪一下原生配色。
    读不到就返回空串，页面照旧（只是会闪），不影响功能。"""
    try:
        text = PLUGIN.read_text(encoding="utf-8", errors="replace")
        a = text.index("/*SX_APPEARANCE_START*/") + len("/*SX_APPEARANCE_START*/")
        b = text.index("/*SX_APPEARANCE_END*/", a)
        return text[a:b]
    except Exception:
        return ""

DANGER_FILE = ROOT_DIR / "exec-danger.json"
PLUGINS_FILE = ROOT_DIR / "plugins.json"          # 插件开关的状态，格式与读写都在 plugin_gate.py
SERVE_CONFIG = pathlib.Path(os.environ.get("STRATA_SERVE_CONFIG") or (ROOT_DIR / "strata-serve.json"))
PROMPTS_DIR = ROOT_DIR / "prompts"
SYSPROMPT_FILE = ROOT_DIR / "sysprompt.json"
UI_LANG_FILE = ROOT_DIR / "ui-lang.json"              # 页面当前语言，给本机那半（computer-mcp 的屏幕牌子）读
ASK_DIR = pathlib.Path(os.environ.get("STRATA_ASK_DIR") or (ROOT_DIR / "ask"))
def work_root() -> str:
    """WSL 工作区路径：优先 STRATA_SYSPROMPT_ROOT，其次配置里 local 工具的允许根，最后家目录下的 workspace。"""
    env = os.environ.get("STRATA_SYSPROMPT_ROOT")
    if env:
        return env
    try:
        cfg = json.loads(SERVE_CONFIG.read_text(encoding="utf-8"))
        roots = (((cfg.get("mcp_servers") or {}).get("local") or {}).get("env") or {}).get("STRATA_EXEC_ROOTS") or ""
        first = next((p.strip() for p in str(roots).split(":") if p.strip()), "")
        if first:
            return first
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return os.path.join(os.path.expanduser("~"), "workspace")

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
       "trailers", "transfer-encoding", "upgrade", "content-length"}

_lock = threading.Lock()


def danger_on() -> bool:
    try:
        return json.loads(DANGER_FILE.read_text(encoding="utf-8")).get("on") is True
    except (OSError, ValueError):
        return False


def log(msg: str) -> None:
    print(f"[chat-archive] {msg}", file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 插件开关
#
# 页面上那一块的开关写在 plugins.json 里（tools/plugin_gate.py 读写同一份）：关着的插件，
# 它自己的每个工具调用都会先被拒。插件是配置里注册的，所以这里按 strata-serve.json 现读现列，
# 以后新加一个（比如电脑操作）它自己就会出现在那块里，这页不用改。

def plugin_list(state: dict | None = None) -> list:
    """配置里挂了哪些插件，带中文名、一句说明和开关状态。"""
    try:
        cfg = json.loads(SERVE_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    servers = cfg.get("mcp_servers") if isinstance(cfg.get("mcp_servers"), dict) else {}
    if state is None:
        state = plugin_gate.load()
    off = state["off"]
    all_off = state.get("all_off") is True
    out = []
    for pid in servers:
        pid = str(pid)
        out.append({"id": pid, "name": plugin_gate.name_of(pid),
                    "name_en": plugin_gate.name_of(pid, "en"),
                    "desc": plugin_gate.desc_of(pid), "desc_en": plugin_gate.desc_of(pid, "en"),
                    "on": (not all_off) and pid not in off})
    return out


def plugin_note() -> str:
    """开关跟「上次已经告诉过模型的」不一样时，返回一句给模型的话；一样就返回空串。
    会话第一句不会因此多东西：没改过开关，这里就是空的。"""
    with _lock:
        state = plugin_gate.load()
        off_now = sorted(set(state["off"]))
        told = sorted(set(state["told"]))
        if off_now == told:
            return ""
        parts = []
        for pid in sorted(set(off_now) | set(told)):
            name = plugin_gate.name_of(pid)
            parts.append(f"{name}{'已关闭' if pid in off_now else '已开启'}")
        try:
            plugin_gate.save({**state, "told": off_now})
        except OSError as e:
            log(f"插件开关状态记不下来：{e}")
            return ""
    tail = "。已关闭的插件，它的工具现在调用只会被拒绝，不要反复试，直接换别的办法或告诉用户它关着。" if off_now else "。"
    return "（插件开关刚变过：" + "；".join(parts) + tail + "）"


# ---------------------------------------------------------------- 系统提示词

def load_sysprompt() -> dict:
    try:
        cfg = json.loads(SYSPROMPT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"enabled": False, "preset": "none", "text": ""}
    return cfg if isinstance(cfg, dict) else {"enabled": False, "preset": "none", "text": ""}


def sysprompt_text(cfg: dict) -> str:
    """保存的正文优先；旧配置里选了文件预设却没存正文时再读那份文件。"""
    preset = str(cfg.get("preset") or "none")
    text = str(cfg.get("text") or "")
    if not text and preset not in ("none", "custom", "empty"):
        try:
            text = (PROMPTS_DIR / preset).read_text(encoding="utf-8")
        except OSError:
            text = ""
    return text.replace("{{ROOT}}", work_root()).strip()


def with_plugin_hidden(body: bytes, path: str) -> bytes:
    """一键关闭全部插件时，把网页的 MCP 开关摘掉，模型收不到任何插件工具清单。"""
    if plugin_gate.load().get("all_off") is not True:
        return body
    try:
        req = json.loads(body)
    except ValueError:
        return body
    if not isinstance(req, dict):
        return body
    changed = False
    for key in ("strata_mcp", "strata_mcp_rounds"):
        if key in req:
            req.pop(key, None)
            changed = True
    return json.dumps(req, ensure_ascii=False).encode() if changed else body


def with_injections(body: bytes, path: str) -> bytes:
    """往聊天请求里加两样东西，加完原样往下转：
    一是系统提示词（设置抽屉里那份），客户端自己带的系统消息不会被丢掉，我们的排在它前面；
    二是旧客户端的插件开关提醒。新版聊天页由后端按会话重建提醒，不读写全局 told。
    """
    cfg = load_sysprompt()
    sys_text = sysprompt_text(cfg) if cfg.get("enabled") is True else ""
    try:
        req = json.loads(body)
    except ValueError:
        return body
    if not isinstance(req, dict):
        return body
    anthropic = path.rstrip("/").endswith("/messages")
    state = plugin_gate.load()
    note = "" if state.get("all_off") is True or req.get("strata_plugin_tail") is True else plugin_note()
    if not sys_text and not note:
        return body
    changed = False
    if anthropic:
        current = req.get("system")
        if isinstance(current, list):
            head = [{"type": "text", "text": sys_text}] if sys_text else []
            tail = [{"type": "text", "text": note}] if note else []
            req["system"] = head + current + tail
            changed = True
        elif isinstance(current, str) and current.strip():
            req["system"] = "\n\n".join([t for t in (sys_text, current, note) if t])
            changed = True
        elif sys_text or note:
            req["system"] = "\n\n".join([t for t in (sys_text, note) if t])
            changed = True
    elif isinstance(req.get("messages"), list) and req["messages"]:
        if sys_text:
            for msg in req["messages"]:
                if isinstance(msg, dict) and msg.get("role") == "system":
                    content = msg.get("content")
                    if isinstance(content, list):
                        msg["content"] = [{"type": "text", "text": sys_text}] + content
                    else:
                        msg["content"] = sys_text + "\n\n" + str(content or "")
                    changed = True
                    break
            if not changed:
                req["messages"].insert(0, {"role": "system", "content": sys_text})
                changed = True
        if note:
            # 追加到最后：插在前面会让整段对话的提示词前缀作废（引擎得把整段重读一遍），
            # 放末尾只多读这一句，前面的缓存还接得上。
            req["messages"].append({"role": "system", "content": note})
            changed = True
    return json.dumps(req, ensure_ascii=False).encode() if changed else body


def with_mcp_rounds(body: bytes) -> bytes:
    """危险模式开着时，让引擎不设工具轮数上限：那会儿它一轮轮自己往下做，不该被 20 轮卡住。
    关着时一个字节都不动，照旧按配置里的 20 轮。"""
    if not danger_on():
        return body
    try:
        req = json.loads(body)
    except ValueError:
        return body
    if not isinstance(req, dict) or req.get("strata_mcp") is not True:
        return body
    if req.get("strata_mcp_rounds") == 0:
        return body
    req["strata_mcp_rounds"] = 0
    return json.dumps(req, ensure_ascii=False).encode()


# ---------------------------------------------------------------- 存档

def chat_path(cid: str) -> pathlib.Path:
    return CHATS_DIR / f"{cid}.json"


def incomplete(record: dict) -> bool:
    """工具调用没等到结果就被打断的那些，标出来。"""
    for m in record.get("messages") or []:
        if not isinstance(m, dict):
            continue
        for t in m.get("tools") or []:
            if isinstance(t, dict) and t.get("state") in ("writing", "running"):
                return True
    return False


def mirror(records: list) -> int:
    """页面推来的会话记录原样落盘，一个会话一个文件。"""
    written = 0
    with _lock:
        try:
            CHATS_DIR.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log(f"存档目录建不出来：{e}")
            return 0
        for rec in records:
            if not isinstance(rec, dict):
                continue
            cid = str(rec.get("id") or "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cid):
                continue
            if not isinstance(rec.get("messages"), list) or not rec["messages"]:
                continue
            data = {"id": cid, "title": str(rec.get("title") or ""), "time": rec.get("time"),
                    "messages": rec["messages"], "mirrored": time.strftime("%Y-%m-%dT%H:%M:%S")}
            try:
                tmp = chat_path(cid).with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                tmp.replace(chat_path(cid))
                written += 1
            except OSError as e:
                log(f"写 {cid} 失败：{e}")
    return written


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    # ------------------------------------------------------------ 小工具

    def _json_out(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def _text_out(self, status: int, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    # ------------------------------------------------------------ 门

    def _gate(self) -> bool:
        """对外那一层的门。配了 key 就一律要 key（连 /health 也要）；API_ONLY 时只放 API。"""
        if LAN_KEY:
            given = (self.headers.get("x-api-key") or "").strip()
            if not given:
                auth = self.headers.get("Authorization", "")
                if auth.lower().startswith("bearer "):
                    given = auth[7:].strip()
            if not (given and hmac.compare_digest(given, LAN_KEY)):
                self._json_out(401, json.dumps(
                    {"error": {"type": "authentication_error", "message": "missing or wrong API key"}},
                    ensure_ascii=False).encode())
                return False
        if API_ONLY:
            path = urllib.parse.urlparse(self.path).path
            if not (path == "/health" or path.startswith("/v1/")):
                self._json_out(404, json.dumps(
                    {"error": {"type": "not_found", "message": "this port serves the API only"}},
                    ensure_ascii=False).encode())
                return False
        return True

    # ------------------------------------------------------------ 转发

    def _proxy(self, body: bytes | None = None) -> None:
        conn = http.client.HTTPConnection(BACKEND_HOST, BACKEND_PORT, timeout=900)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
        except OSError as e:
            self.send_error(502, f"backend unreachable: {e}")
            return

        ctype = resp.getheader("Content-Type") or ""
        if "text/html" in ctype and resp.status == 200:
            self._page_with_plugin(resp, conn)
            return

        self.send_response(resp.status)
        for key, value in resp.getheaders():
            if key.lower() not in HOP:
                self.send_header(key, value)
        # 后端是 HTTP/1.0 且逐块发送，客户端要知道体到哪儿结束：用关闭连接来收尾
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()

        try:
            while True:
                chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except OSError:
            pass                       # 客户端半路走了（Windows 上报 10053），到此为止
        finally:
            conn.close()

    def _page_with_plugin(self, resp, conn) -> None:
        """把页面整份读下来，在 </body> 前挂一个脚本，再按原样发出去。"""
        try:
            html = resp.read().decode("utf-8", "replace")
        except OSError:
            conn.close()
            self.send_error(502, "backend body read failed")
            return
        finally:
            conn.close()
        # 首帧之前就把选好的风格套上，否则刷新时会先闪一下原生配色
        head = ('<script>try{var q=new URLSearchParams(location.search);'
                'var s=q.get("sxstyle");if(s==="paper"||s==="purple"||s==="native"){'
                'sessionStorage.setItem("sx.style.tmp",s);}'
                'else{s=sessionStorage.getItem("sx.style.tmp")||localStorage.getItem("sx.style");}'
                'if(s==="paper"||s==="purple")document.documentElement.dataset.style=s;'
                'var m=q.get("sxtheme");if(m==="dark"||m==="light"){'
                'sessionStorage.setItem("sx.theme.tmp",m);}else{m=sessionStorage.getItem("sx.theme.tmp");}'
                'if(m==="dark"||m==="light")document.documentElement.dataset.theme=m;'
                '}catch(e){}'
                # 页面把侧栏当“先隐藏、随后打开”，输入框会在加载中被挤右 194px。首帧就让它到位，
                # 直接摘属性（绕开插件的滑入动画），宽屏才做；窄屏页面本来就要收起侧栏。
                'try{if(!matchMedia("(max-width:760px)").matches){'
                'var sb=document.getElementById("sidebar");if(sb&&sb.hasAttribute("hidden"))sb.removeAttribute("hidden");'
                '}}catch(e){}'
                '</script>'
                # 插件在 body 末尾才执行，原生页头会先被画出来一帧（Ctrl+F5 时能看见）。
                # 这条规则在首帧前就把页头藏掉；插件自己后来也会写同一句，两处不冲突。
                '<style id="sx-early">header.st-header{display:none!important}</style>')
        if "sx.style" not in html:
            at = html.lower().rfind("</head>")
            if at >= 0:
                css = _appearance_css()
                # 空状态（Ask anything）在会话读完前会先画出来（页面要等 IndexedDB 才知道有没有消息）。
                # 首帧先藏起来，插件确认“确实是空会话”后再显示；万一插件没跑，1.2 秒后自己露出来。
                empty_css = ("@keyframes sx-empty-show{to{visibility:visible}}"
                             "#chat-empty{visibility:hidden;animation:sx-empty-show 0s linear 1.2s forwards}"
                             # 会话区在首帧先遮住（底色是页面自己的，所以只是“暂时没有文字”），
                             # 插件在内容就绪后淡入；万一插件没跑，1.5 秒后自己露出来。
                             "#chat{visibility:hidden;opacity:0}"
                             "@keyframes sx-chat-show{to{visibility:visible;opacity:1}}"
                             "#chat{animation:sx-chat-show 400ms ease-out 1.5s forwards}")
                early = ('<style id="sx-appearance-early">' + css + '</style>') if css.strip() else ""
                early += '<style id="sx-empty-early">' + empty_css + '</style>'
                html = html[:at] + head + early + html[at:]
        tag = '<script src="/__x/plugin.js"></script>'
        if "/__x/plugin.js" not in html:
            at = html.lower().rfind("</body>")
            html = html[:at] + tag + html[at:] if at >= 0 else html + tag
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    # ------------------------------------------------------------ 页面插件用的接口

    def _serve_plugin(self) -> None:
        try:
            body = PLUGIN.read_bytes()
        except OSError:
            self.send_error(404, "plugin.js missing")
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/javascript; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.close_connection = True
        self.end_headers()
        self.wfile.write(body)

    def _ask_pending(self) -> None:
        try:
            data = json.loads((ASK_DIR / "pending.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self._json_out(200, json.dumps(data, ensure_ascii=False).encode())

    # 页面语言：插件启动或切语言时 POST 一次，落成 ui-lang.json，供 Windows 侧的屏幕牌子读
    def _lang_get(self) -> None:
        try:
            data = json.loads(UI_LANG_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {"lang": "zh"}
        self._json_out(200, json.dumps(data, ensure_ascii=False).encode())

    def _lang_post(self, body: bytes) -> None:
        try:
            data = json.loads(body.decode("utf-8") or "{}")
        except ValueError:
            self._json_out(400, b'{"ok": false}')
            return
        lang = "en" if data.get("lang") == "en" else "zh"
        try:
            tmp = UI_LANG_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"lang": lang}), encoding="utf-8")
            tmp.replace(UI_LANG_FILE)
        except OSError as e:
            log(f"写 ui-lang.json 失败：{e}")
            self._json_out(500, b'{"ok": false}')
            return
        self._json_out(200, json.dumps({"ok": True, "lang": lang}).encode())

    def _ask_answer(self, body: bytes) -> None:
        ok = False
        try:
            data = json.loads(body or b"{}")
            if isinstance(data, dict) and data.get("id"):
                ASK_DIR.mkdir(parents=True, exist_ok=True)
                tmp = ASK_DIR / "answer.tmp"
                tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                tmp.replace(ASK_DIR / "answer.json")
                ok = True
        except (OSError, ValueError) as e:
            log(f"写答案失败：{e}")
        self._json_out(200 if ok else 400, json.dumps({"ok": ok}).encode())


    # 危险模式的开关：执行器每次碰到会毁数据的命令都读这个文件
    def _danger_get(self) -> None:
        self._json_out(200, json.dumps({"on": danger_on()}, ensure_ascii=False).encode("utf-8"))

    def _danger_post(self, body: bytes) -> None:
        try:
            data = json.loads(body.decode("utf-8") or "{}")
        except ValueError:
            self._json_out(400, b'{"ok": false}')
            return
        on = data.get("on") is True
        try:
            tmp = DANGER_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"on": on}, ensure_ascii=False), encoding="utf-8")
            tmp.replace(DANGER_FILE)
        except OSError as e:
            log(f"危险模式写不进去：{e}")
            self._json_out(500, b'{"ok": false}')
            return
        log(f"危险模式：{'开' if on else '关'}")
        self._json_out(200, json.dumps({"ok": True, "on": on}, ensure_ascii=False).encode("utf-8"))

    # 插件开关：页面那块面板读写这里，关着的插件自己拒绝调用（plugin_gate.py）
    def _plugins_get(self) -> None:
        state = plugin_gate.load()
        payload = {"plugins": plugin_list(state), "all_off": state.get("all_off") is True}
        self._json_out(200, json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def _plugins_post(self, body: bytes) -> None:
        try:
            data = json.loads(body.decode("utf-8") or "{}")
            if not isinstance(data, dict):
                raise ValueError("not an object")
            if "all_off" in data:
                all_off = data.get("all_off") is True
                with _lock:
                    state = plugin_gate.load()
                    ids = [p["id"] for p in plugin_list(state)]
                    if all_off:
                        prev = state["off"] if state.get("all_off") is not True else state.get("prev_off") or []
                        next_state = {"off": sorted(set(ids)), "told": state.get("told") or [],
                                      "all_off": True, "prev_off": sorted(set(prev))}
                    else:
                        prev = state.get("prev_off") if state.get("all_off") is True else state["off"]
                        next_state = {"off": sorted(set(prev or [])), "told": state.get("told") or [],
                                      "all_off": False, "prev_off": []}
                    plugin_gate.save(next_state)
                log(f"插件一键关闭：{'开' if all_off else '关'}")
                self._json_out(200, json.dumps({"ok": True, "all_off": all_off, "plugins": plugin_list()},
                                               ensure_ascii=False).encode("utf-8"))
                return
            pid = str(data.get("id") or "")
            on = data.get("on") is True
            if pid not in [p["id"] for p in plugin_list()]:
                raise ValueError(f"没有这个插件：{pid}")
        except (ValueError, AttributeError) as e:
            self._json_out(400, json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False).encode())
            return
        with _lock:
            state = plugin_gate.load()
            if state.get("all_off") is True:
                self._json_out(400, json.dumps({"ok": False, "error": "全部关闭中，先关掉一键关闭"},
                                               ensure_ascii=False).encode())
                return
            off = [x for x in state["off"] if x != pid]
            if not on:
                off.append(pid)
            try:
                plugin_gate.save({**state, "off": sorted(set(off))})
            except OSError as e:
                log(f"插件开关写不进去：{e}")
                self._json_out(500, b'{"ok": false}')
                return
        log(f"插件 {plugin_gate.name_of(pid)}：{'开' if on else '关'}")
        self._json_out(200, json.dumps({"ok": True, "all_off": False, "plugins": plugin_list()},
                                       ensure_ascii=False).encode("utf-8"))

    def _sysprompt_get(self) -> None:
        cfg = load_sysprompt()
        presets = [{"id": "none", "title": "默认"}]
        try:
            for f in sorted(PROMPTS_DIR.glob("*.txt")):
                presets.append({"id": f.name, "title": f.stem})
        except OSError:
            pass
        preset = str(cfg.get("preset") or "none")
        if preset != "none" and (preset in ("empty", "custom") or not (PROMPTS_DIR / preset).is_file()):
            preset = "none"
        payload = {"enabled": cfg.get("enabled") is True, "preset": preset,
                   "text": str(cfg.get("text") or ""), "presets": presets, "workRoot": work_root()}
        self._json_out(200, json.dumps(payload, ensure_ascii=False).encode())

    def _sysprompt_post(self, body: bytes) -> None:
        try:
            data = json.loads(body or b"{}")
            if not isinstance(data, dict):
                raise ValueError("not an object")
            preset = str(data.get("preset") or "none")
            if preset != "none" and not (PROMPTS_DIR / preset).is_file():
                preset = "none"
            cfg = {"enabled": data.get("enabled") is True, "preset": preset,
                   "text": str(data.get("text") or "")[:20000]}
            ROOT_DIR.mkdir(parents=True, exist_ok=True)
            tmp = SYSPROMPT_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(SYSPROMPT_FILE)
            log(f"系统提示词：{'开' if cfg['enabled'] else '关'}，预设 {preset}")
            self._json_out(200, json.dumps({"ok": True, "enabled": cfg["enabled"], "preset": preset},
                                           ensure_ascii=False).encode())
        except (OSError, ValueError) as e:
            log(f"写系统提示词失败：{e}")
            self._json_out(400, json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False).encode())

    def _preset_get(self, name: str) -> None:
        file = PROMPTS_DIR / name
        try:
            text = file.read_text(encoding="utf-8") if file.is_file() and file.parent == PROMPTS_DIR else ""
        except OSError:
            text = ""
        self._text_out(200 if text else 404, text.replace("{{ROOT}}", work_root()).encode())

    def _chats_list(self) -> None:
        items = []
        try:
            files = sorted(CHATS_DIR.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[:200]
        except OSError:
            files = []
        for f in files:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            messages = d.get("messages") or []
            items.append({"id": d.get("id") or f.stem,
                          "title": d.get("title") or "（无标题）",
                          "time": d.get("time") or 0,
                          "turns": len([m for m in messages if isinstance(m, dict) and m.get("role") == "user"]),
                          "incomplete": incomplete(d)})
        self._json_out(200, json.dumps({"chats": items}, ensure_ascii=False).encode())

    def _chat_get(self, cid: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cid or ""):
            self._json_out(400, b'{"ok": false, "error": "bad id"}')
            return
        try:
            data = chat_path(cid).read_text(encoding="utf-8")
            json.loads(data)
        except (OSError, ValueError):
            self._json_out(404, b'{"ok": false, "error": "not found"}')
            return
        self._json_out(200, data.encode())

    def _mirror_post(self, body: bytes) -> None:
        try:
            data = json.loads(body or b"{}")
            chats = data.get("chats") if isinstance(data, dict) else None
            if not isinstance(chats, list):
                raise ValueError("chats not a list")
        except ValueError as e:
            self._json_out(400, json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False).encode())
            return
        n = mirror(chats)
        self._json_out(200, json.dumps({"ok": True, "written": n}, ensure_ascii=False).encode())

    def _forget_post(self, body: bytes) -> None:
        """浏览器里删掉的会话，盘上也删，两边保持一致。"""
        try:
            data = json.loads(body or b"{}")
            ids = data.get("ids") if isinstance(data, dict) else None
            if not isinstance(ids, list):
                raise ValueError("ids not a list")
        except ValueError as e:
            self._json_out(400, json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False).encode())
            return
        removed = 0
        with _lock:
            for cid in ids[:200]:
                cid = str(cid)
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", cid):
                    continue
                try:
                    chat_path(cid).unlink()
                    removed += 1
                except FileNotFoundError:
                    pass
                except OSError as e:
                    log(f"删 {cid} 失败：{e}")
        if removed:
            log(f"盘上删掉 {removed} 场会话")
        self._json_out(200, json.dumps({"ok": True, "removed": removed}, ensure_ascii=False).encode())

    # ------------------------------------------------------------ 路由

    def do_GET(self):
        if not self._gate():
            return
        path = urllib.parse.urlparse(self.path).path
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if path == "/__x/plugin.js":
            self._serve_plugin()
        elif path == "/__x/ask/pending":
            self._ask_pending()
        elif path == "/__x/sysprompt":
            self._sysprompt_get()
        elif path == "/__x/danger":
            self._danger_get()
        elif path == "/__x/plugins":
            self._plugins_get()
        elif path == "/__x/lang":
            self._lang_get()
        elif path == "/__x/preset":
            self._preset_get(str((query.get("id") or [""])[0]))
        elif path == "/__x/chats":
            self._chats_list()
        elif path == "/__x/chat":
            self._chat_get(str((query.get("id") or [""])[0]))
        else:
            self._proxy()

    def do_POST(self):
        if not self._gate():
            return
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        path = urllib.parse.urlparse(self.path).path
        if path == "/__x/ask/answer":
            self._ask_answer(body)
        elif path == "/__x/sysprompt":
            self._sysprompt_post(body)
        elif path == "/__x/danger":
            self._danger_post(body)
        elif path == "/__x/plugins":
            self._plugins_post(body)
        elif path == "/__x/lang":
            self._lang_post(body)
        elif path == "/__x/mirror":
            self._mirror_post(body)
        elif path == "/__x/forget":
            self._forget_post(body)
        else:
            if path.rstrip("/").endswith("chat/completions") or path.rstrip("/").endswith("/messages"):
                body = with_mcp_rounds(body)
                body = with_plugin_hidden(body, path)
                body = with_injections(body, path)
            self._proxy(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Allow-Methods", "GET,POST,OPTIONS")
        self.end_headers()


def wait_backend(seconds: float) -> bool:
    """等到引擎把权重读进显存再开门，这样端口能通就代表能用。"""
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            conn = http.client.HTTPConnection(BACKEND_HOST, BACKEND_PORT, timeout=3)
            conn.request("GET", "/health")
            resp = conn.getresponse()
            body = resp.read().decode("utf-8", "replace")
            conn.close()
            if resp.status == 200 and json.loads(body).get("loaded") is True:
                return True
        except (OSError, ValueError):
            pass
        time.sleep(1)
    return False


def main() -> int:
    if WAIT_S > 0:
        log(f"等引擎就绪，最多 {WAIT_S:.0f} 秒")
        if not wait_backend(WAIT_S):
            log("引擎没能就绪，还是把门打开了，方便看错误")
    loopback = LISTEN_HOST in ("127.0.0.1", "localhost", "::1")
    if not loopback and not LAN_KEY:
        log(f"拒绝启动：监听 {LISTEN_HOST} 却没配 STRATA_LAN_KEY。对外必须带 key，"
            f"由启动菜单生成后经环境变量传进来。")
        return 2
    log(f"{LISTEN_HOST}:{LISTEN_PORT} -> {BACKEND_HOST}:{BACKEND_PORT}，"
        f"{'对外，要 key' if LAN_KEY else '仅本机'}，"
        f"{'只开 API' if API_ONLY else '页面与存档都开'}，存档目录 {CHATS_DIR}")
    ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
