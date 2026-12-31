"""browser-mcp - 把浏览器里的页面通过 DevTools 协议露成工具，MCP 标准输入输出传输，只用标准库。

    python browser-mcp.py          （由 Strata 按 strata-serve.json 里的 mcp_servers 启动）

为什么有这个：网页上很多控件是脚本自绘的（canvas、div 叠出来的虚拟键盘、自定义下拉），
截屏 + 盲点坐标不好使。这个服务直接问页面的 DOM / 可访问树：有哪些能点的元素、在哪、
点了以后焦点在谁身上；点击和填字走 CDP 的 Input 域，发的是真鼠标真键盘事件，站点认。

前置条件只有一个：浏览器要带 --remote-debugging-port=9222 启动。没带的话所有工具都会
告诉模型「需要带这个参数重启浏览器」，不会去猜。

工具（引擎会把名字拼成 browser__xxx）：
  status    端口通不通、连到哪个标签页
  tabs      列标签页，可按 id / 网址 / 标题关键字挑
  elements  可交互元素清单：role/tag、可见文本、能不能编辑、屏幕上（物理像素）的位置
  click     在元素中心发一次真鼠标左键（不是 el.click()）
  fill      聚焦、写值、补发 input/change 事件
  focus     现在键盘焦点在谁身上（就当点击之后的效果确认）
  text      整页可见文本，模型能直接读题

坐标说明：元素的 getBoundingClientRect() 是视口内的 CSS 像素，乘 devicePixelRatio 才是
屏幕物理像素；再加上浏览器窗口客户区左上角在屏幕上的位置，就是这个元素在屏幕上真正的
左/上。宽高同样乘 dpr。dpr 从页面里读（浏览器缩放 100% 时它等于系统缩放比，缩放了就是
缩放倍数），所以窗口缩放、页面缩放都不用改代码。给模型看的坐标和 CDP 点击用的坐标是两套：
前者给「对着屏幕点」用，后者点的是视口坐标。

坐标怎么验的：拿 PrintWindow 把浏览器窗口按物理像素截下来，页面上放一块纯色方块，
工具报的屏幕坐标和方块实际落到的像素位置对齐。机器换了分辨率或缩放找不到东西时，先核对 status 报的视口左上角是不是真的。

日志一律走标准错误，标准输出只放协议消息。
"""
from __future__ import annotations

import base64
import json
import os
import pathlib
import socket
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import plugin_gate          # 同目录的插件开关：页面上关掉这个插件，调用就到这里为止

PROTOCOL = "2025-06-18"
HOST = "127.0.0.1"
PORT = int(os.environ.get("STRATA_CDP_PORT") or 9222)
PROBE_TIMEOUT_S = 1.5
CALL_TIMEOUT_S = float(os.environ.get("STRATA_CDP_TIMEOUT_S") or "20")
MAX_ELEMENTS = 200
MAX_TEXT_CHARS = 20000

LAUNCH_HINT = ("cdp {port} closed: restart the browser with --remote-debugging-port={port} "
               "(close every window first).")

ASK_PENDING = pathlib.Path(os.environ.get("STRATA_ASK_DIR")
                           or (pathlib.Path(__file__).resolve().parent.parent / "ask")) / "pending.json"


def ask_pending_fresh() -> bool:
    """页面上正等着人回答确认/提问时，模型不能自己点页面上的按钮。"""
    try:
        return time.time() - ASK_PENDING.stat().st_mtime <= 600
    except OSError:
        return False


def log(msg: str) -> None:
    print(f"[browser] {msg}", file=sys.stderr, flush=True)


class Refused(RuntimeError):
    """没做成，消息直接给模型看。"""


class PortClosed(Refused):
    """9222 上没有调试接口。"""


# ---------------------------------------------------------------- HTTP 侧：调试端口
# 本机调试端口不该走代理：环境里配了 http_proxy 的机器上，urllib 默认会把 127.0.0.1 也
# 塞给代理，那个请求必然失败，报出来却是「端口没开」。这里显式不要代理。
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http(path: str, timeout: float = PROBE_TIMEOUT_S):
    url = f"http://{HOST}:{PORT}{path}"
    req = urllib.request.Request(url, headers={"Host": f"{HOST}:{PORT}"})
    try:
        with _OPENER.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        raise Refused(f"cdp {PORT} answered {path} with {e.code}.")
    except (urllib.error.URLError, OSError) as e:
        raise PortClosed(LAUNCH_HINT.format(port=PORT)) from e
    except ValueError as e:
        raise Refused(f"cdp {PORT} returned non-JSON for {path}: {e}")


def page_targets() -> list:
    raw = _http("/json/list")
    if isinstance(raw, dict):
        raw = raw.get("targets") or []
    return [t for t in raw if isinstance(t, dict) and t.get("type") == "page"
            and t.get("webSocketDebuggerUrl")]


_STATE = {"target": ""}


def current_target() -> dict:
    pages = page_targets()
    if not pages:
        raise Refused(f"cdp {PORT} ok; no page tabs.")
    tid = _STATE.get("target")
    for p in pages:
        if p.get("id") == tid:
            return p
    return pages[0]


def select_target(which: str) -> dict:
    """按 id / 网址 / 标题关键字挑一个标签页，挑不到就说清楚。"""
    which = (which or "").strip()
    pages = page_targets()
    if not pages:
        raise Refused(f"cdp {PORT} ok; no page tabs.")
    if not which:
        tgt = current_target()
        _STATE["target"] = tgt.get("id", "")
        return tgt
    low = which.lower()
    exact = [p for p in pages if str(p.get("id", "")).lower() == low]
    if exact:
        _STATE["target"] = exact[0]["id"]
        return exact[0]
    hits = [p for p in pages if low in str(p.get("url", "")).lower()
            or low in str(p.get("title", "")).lower()]
    if not hits:
        names = "; ".join(f'"{p.get("title") or "(untitled)"}" {p.get("url")}' for p in pages[:8])
        raise Refused(f'no tab id/url/title contains "{which}"; tabs: {names}')
    _STATE["target"] = hits[0]["id"]
    return hits[0]


# ---------------------------------------------------------------- WebSocket：手写一个够用的客户端
# 只用标准库，不装 websocket-client：CDP 只需要「发一行 JSON、收一行 JSON」。
class WS:
    def __init__(self, url: str, timeout: float = CALL_TIMEOUT_S):
        u = urllib.parse.urlparse(url)
        if u.scheme != "ws":
            raise Refused(f"cdp gave a non-ws debugger url ({url}); tls not supported")
        self.sock = socket.create_connection((u.hostname or HOST, u.port or PORT), timeout=timeout)
        self.sock.settimeout(timeout)
        path = u.path or "/"
        if u.query:
            path += "?" + u.query
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\nHost: {u.hostname or HOST}:{u.port or PORT}\r\n"
               f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise Refused("cdp closed the socket during the websocket handshake; tab may be gone")
            head += chunk
            if len(head) > 65536:
                raise Refused("cdp websocket handshake reply too large")
        status = head.split(b"\r\n", 1)[0].decode("latin-1", "replace")
        if " 101" not in status:
            raise Refused(f"cdp refused the websocket: {status}; tab likely closed")
        self.buf = head.split(b"\r\n\r\n", 1)[1]

    # ---- 帧 ----
    def _recv_exact(self, n: int) -> bytes:
        out = self.buf[:n]
        self.buf = self.buf[n:]
        while len(out) < n:
            chunk = self.sock.recv(min(65536, n - len(out)))
            if not chunk:
                raise Refused("cdp connection closed; browser quit or tab crashed")
            out += chunk
        return out

    def _frame(self, opcode: int, payload: bytes) -> bytes:
        mask = os.urandom(4)
        n = len(payload)
        head = bytes([0x80 | opcode])
        if n < 126:
            head += bytes([0x80 | n])
        elif n < 65536:
            head += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            head += bytes([0x80 | 127]) + struct.pack(">Q", n)
        m = (mask * (n // 4 + 1))[:n]
        masked = (int.from_bytes(payload, "big") ^ int.from_bytes(m, "big")).to_bytes(n, "big") if n else b""
        return head + mask + masked

    def _read_frame(self):
        h = self._recv_exact(2)
        fin = bool(h[0] & 0x80)
        opcode = h[0] & 0x0F
        masked = bool(h[1] & 0x80)
        n = h[1] & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._recv_exact(2))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._recv_exact(8))[0]
        if n > 64 * 1024 * 1024:
            raise Refused("cdp frame over 64 MB; giving up")
        mask = self._recv_exact(4) if masked else b""
        data = self._recv_exact(n) if n else b""
        if masked and n:
            m = (mask * (n // 4 + 1))[:n]
            data = (int.from_bytes(data, "big") ^ int.from_bytes(m, "big")).to_bytes(n, "big")
        return fin, opcode, data

    def send(self, text: str) -> None:
        self.sock.sendall(self._frame(0x1, text.encode("utf-8")))

    def recv(self) -> str:
        pieces, first = [], None
        while True:
            fin, opcode, data = self._read_frame()
            if opcode == 0x8:                       # 对面要关
                raise Refused("cdp closed the connection; tab likely gone, call tabs again")
            if opcode == 0x9:                       # ping -> pong
                self.sock.sendall(self._frame(0xA, data))
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                first = opcode
                pieces = [data]
            elif opcode == 0x0:
                pieces.append(data)
            if fin:
                return b"".join(pieces).decode("utf-8", "replace")

    def close(self) -> None:
        try:
            self.sock.sendall(self._frame(0x8, b""))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------- CDP 会话
class Session:
    def __init__(self, target: dict):
        self.target = target
        self.ws = WS(target["webSocketDebuggerUrl"])
        self.seq = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.ws.close()
        return False

    def send(self, method: str, params: dict | None = None) -> dict:
        self.seq += 1
        msg_id = self.seq
        self.ws.send(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        while True:
            try:
                raw = self.ws.recv()
            except socket.timeout:
                raise Refused(f"no cdp reply in {CALL_TIMEOUT_S:.0f}s; page may be stuck")
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if msg.get("id") != msg_id:
                continue                            # 事件、别的命令的回包，跳过
            if "error" in msg:
                err = msg["error"] or {}
                raise Refused(f"page rejected {method}: {err.get('message') or err}")
            return msg.get("result") or {}

    def eval(self, expr: str):
        """在页面主框架里跑一段表达式，按值取回。"""
        res = self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                             "awaitPromise": True, "userGesture": True})
        if res.get("exceptionDetails"):
            det = res["exceptionDetails"]
            text = (det.get("exception") or {}).get("description") or det.get("text") or "script error"
            raise Refused(f"page script error: {text.splitlines()[0][:300]}")
        return (res.get("result") or {}).get("value")


def open_page(which: str = "") -> Session:
    tgt = select_target(which)
    return Session(tgt)


# ---------------------------------------------------------------- 页面里的那半
ENUM_JS = r"""
(function(limit){
  var SEL = 'a[href],button,input,textarea,select,summary,[role],[contenteditable],[onclick],[tabindex]';
  function txt(el){
    var tag = el.tagName.toLowerCase(), t = '';
    if (tag === 'input' || tag === 'textarea') {
      t = el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.value || el.getAttribute('title') || '';
      if (el.type === 'checkbox' || el.type === 'radio') t = t || el.getAttribute('name') || '';
    } else {
      t = el.innerText || el.textContent || '';
      if (!t.replace(/\s+/g, '')) {
        t = el.getAttribute('aria-label') || el.getAttribute('title') || el.getAttribute('placeholder') || '';
      }
    }
    t = (t || '').replace(/\s+/g, ' ').trim();
    return t.length > 60 ? t.slice(0, 60) + '…' : t;
  }
  function roleOf(el){
    var r = (el.getAttribute('role') || '').trim();
    if (r) return r;
    var t = el.tagName.toLowerCase();
    if (t === 'a') return 'link';
    if (t === 'button') return 'button';
    if (t === 'textarea') return 'textbox';
    if (t === 'select') return 'combobox';
    if (t === 'summary') return 'button';
    if (t === 'label') return 'label';
    if (t === 'input') {
      var ty = (el.type || 'text').toLowerCase();
      var map = {checkbox:'checkbox', radio:'radio', submit:'button', button:'button', reset:'button',
                 range:'slider', file:'file', search:'searchbox', image:'button'};
      return map[ty] || 'textbox';
    }
    return t;
  }
  function editable(el){
    var t = el.tagName.toLowerCase();
    if (t === 'textarea') return true;
    if (t === 'select') return true;
    if (t === 'input') {
      var ty = (el.type || 'text').toLowerCase();
      return ['text','search','email','password','number','tel','url','date','datetime-local',
              'month','time','week',''].indexOf(ty) >= 0;
    }
    if (el.isContentEditable) return true;
    var r = (el.getAttribute('role') || '').toLowerCase();
    return r === 'textbox' || r === 'searchbox' || r === 'combobox';
  }
  var all = Array.prototype.slice.call(document.querySelectorAll(SEL));
  var vw = window.innerWidth, vh = window.innerHeight;
  var out = [], keep = [];
  for (var i = 0; i < all.length; i++) {
    var el = all[i];
    var st = window.getComputedStyle(el);
    var r = el.getBoundingClientRect();
    if (st.display === 'none' || st.visibility === 'hidden') continue;
    if (parseFloat(st.opacity) === 0) continue;
    if (r.width <= 0.5 || r.height <= 0.5) continue;
    var off = (r.bottom <= 0 || r.top >= vh || r.right <= 0 || r.left >= vw);
    out.push({i: keep.length, tag: el.tagName.toLowerCase(), role: roleOf(el),
              roleAttr: (el.getAttribute('role') || '').trim(),
              type: (el.type || ''), text: txt(el), editable: editable(el),
              disabled: !!el.disabled, off: !!off,
              x: r.left, y: r.top, w: r.width, h: r.height});
    keep.push(el);
    if (keep.length >= limit) break;
  }
  window.__strataEls = keep;
  return {meta: {dpr: window.devicePixelRatio || 1,
                 screenX: window.screenX, screenY: window.screenY,
                 outerWidth: window.outerWidth, outerHeight: window.outerHeight,
                 innerWidth: window.innerWidth, innerHeight: window.innerHeight,
                 scrollX: window.scrollX, scrollY: window.scrollY,
                 title: document.title, url: location.href},
          els: out, total: all.length};
})(%d)
"""

PICK_PRELUDE = r"""
function __strataDesc(el){
  var tag = el.tagName.toLowerCase();
  var role = (el.getAttribute('role') || '').trim();
  var t = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') ||
           el.getAttribute('placeholder') || el.value || '').replace(/\s+/g,' ').trim();
  if (t.length > 40) t = t.slice(0, 40) + '…';
  return tag + (role ? '[role=' + role + ']' : '') + (t ? ' "' + t + '"' : '');
}
function __strataPick(a){
  var el = null, why = '';
  if (a.selector) {
    try { el = document.querySelector(a.selector); }
    catch (e) { return {ok: false, why: 'bad selector: ' + e.message}; }
    if (!el) why = 'no element matches "' + a.selector + '"';
  } else if (typeof a.index === 'number') {
    var list = window.__strataEls || [];
    el = list[a.index] || null;
    if (!el) why = 'no element with index ' + a.index + ' (' + list.length + ' listed)';
  } else {
    why = 'need index or selector';
  }
  if (!el && !why) why = 'element not found';
  if (el && !document.contains(el)) {
    return {ok: false, why: 'element no longer in the page; call elements again'};
  }
  return {ok: !why, el: el, why: why};
}
"""


def _js_string(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def ensure_elements(s: Session) -> int:
    """清单没取过就先取一次，让 index 有东西指。"""
    n = s.eval("(function(){return (window.__strataEls && window.__strataEls.length) || 0;})()")
    if not n:
        s.eval(ENUM_JS % MAX_ELEMENTS)
        n = s.eval("(function(){return (window.__strataEls && window.__strataEls.length) || 0;})()")
    return int(n or 0)


def screen_origin(meta: dict):
    """视口左上角在屏幕上的物理像素位置，以及缩放比。

    窗口在屏上的位置（window.screenX/screenY，CSS 像素）+ 左右边框的一半是视口左边，
    上面再压着标签栏和地址栏：外框高 - 视口高 - 一侧边框。整段乘 devicePixelRatio
    换成物理像素。浏览器缩放 100% 时 dpr 就是系统缩放比。
    """
    dpr = float(meta.get("dpr") or 1)
    ow, iw = float(meta.get("outerWidth") or 0), float(meta.get("innerWidth") or 0)
    oh, ih = float(meta.get("outerHeight") or 0), float(meta.get("innerHeight") or 0)
    side = max(0.0, (ow - iw) / 2.0)
    top = max(0.0, oh - ih - side)
    return (float(meta.get("screenX") or 0) + side) * dpr, (float(meta.get("screenY") or 0) + top) * dpr, dpr


def _screen_box(e: dict, ox: float, oy: float, dpr: float) -> str:
    left = round((ox / dpr + e["x"]) * dpr)
    top = round((oy / dpr + e["y"]) * dpr)
    return f"{left},{top} {round(e['w'] * dpr)}x{round(e['h'] * dpr)}"


def _desc(tag: str, role_attr: str | None, text: str | None) -> str:
    """元素的一句话身份：tag[role=x] "文本"，跟页面里 __strataDesc 一个写法。"""
    out = tag or "?"
    role_attr = (role_attr or "").strip()
    if role_attr:
        out += f"[role={role_attr}]"
    text = " ".join((text or "").split())
    if text:
        out += f' "{text}"'
    return out


def _viewport_line(meta: dict, ox: float, oy: float, dpr: float) -> str:
    return (f"viewport {int(meta.get('innerWidth') or 0)}x{int(meta.get('innerHeight') or 0)} css, "
            f"dpr {dpr:g}, origin {ox:.0f},{oy:.0f} (screen px)")


def _tabs_word(n: int) -> str:
    return f"{n} page tab" if n == 1 else f"{n} page tabs"


# ---------------------------------------------------------------- 工具
def t_status(args: dict) -> str:
    try:
        ver = _http("/json/version", timeout=PROBE_TIMEOUT_S)
    except PortClosed:
        return (f"127.0.0.1:{PORT} has no debug endpoint; the page cannot be driven.\n"
                + LAUNCH_HINT.format(port=PORT) + "\n"
                "Until then, fall back to screenshots + clicking coordinates.")
    pages = page_targets()
    browser = str(ver.get("Browser") or "unknown browser")
    if not pages:
        return (f"cdp {PORT} is up ({browser}) but no page tabs; open the page you want to drive first.")
    tgt = current_target()
    lines = [f"cdp 127.0.0.1:{PORT} up: {browser}, {_tabs_word(len(pages))}",
             f"current tab: {tgt.get('title') or '(untitled)'}",
             f"  {tgt.get('url')}",
             f"  id={tgt.get('id')}"]
    try:
        with Session(tgt) as s:
            meta = s.eval("(function(){var m = {dpr: window.devicePixelRatio || 1, "
                          "innerWidth: window.innerWidth, innerHeight: window.innerHeight, "
                          "screenX: window.screenX, screenY: window.screenY, "
                          "outerWidth: window.outerWidth, outerHeight: window.outerHeight};"
                          "m.title = document.title; return m;})()") or {}
            ox, oy, dpr = screen_origin(meta)
            lines.append(_viewport_line(meta, ox, oy, dpr))
    except Refused as e:
        lines.append(f"(this tab did not answer: {e})")
    return "\n".join(lines)


def t_tabs(args: dict) -> str:
    pages = page_targets()
    if not pages:
        return f"cdp {PORT} is up but no page tabs."
    match = str(args.get("match") or "").strip().lower()
    if match:
        pages = [p for p in pages if match in str(p.get("id", "")).lower()
                 or match in str(p.get("url", "")).lower()
                 or match in str(p.get("title", "")).lower()]
        if not pages:
            return f'no tab id/url/title contains "{args.get("match")}"'
    switched = None
    if args.get("use"):
        switched = select_target(str(args["use"]))
        if not match:
            pages = page_targets()
    cur_id = (switched or current_target()).get("id", "")
    lines = [f"{_tabs_word(len(pages))} (* = current):"]
    for p in pages:
        mark = "* " if p.get("id") == cur_id else "  "
        lines.append(f"{mark}{p.get('title') or '(untitled)'}")
        lines.append(f"  {p.get('url')}")
        lines.append(f"  id={p.get('id')}")
    if switched:
        lines.append(f'switched to "{switched.get("title") or "(untitled)"}"; calls without tab= use it now')
    elif not match:
        lines.append("match= filters by id/url/title keyword, use= switches to it.")
    return "\n".join(lines)


def t_elements(args: dict) -> str:
    limit = int(args.get("max") or 120)
    limit = max(1, min(MAX_ELEMENTS, limit))
    with open_page(str(args.get("tab") or "")) as s:
        data = s.eval(ENUM_JS % limit) or {}
    els = data.get("els") or []
    meta = data.get("meta") or {}
    ox, oy, dpr = screen_origin(meta)
    total = int(data.get("total") or 0)
    cut = f"; {total} candidates total, cut by max" if total > len(els) else ""
    head = (f"page {meta.get('title') or '(untitled)'}\n{meta.get('url')}\n"
            f"{len(els)} interactive elements; " + _viewport_line(meta, ox, oy, dpr) + cut)
    if not els:
        return head + "\nnone. the page may still be loading, or the controls are inside a frame (main frame only)."
    lines = [head]
    for e in els:
        flags = []
        if e.get("editable"):
            flags.append("editable")
        if e.get("disabled"):
            flags.append("disabled")
        if e.get("off"):
            flags.append("offscreen")
        parts = [_desc(str(e.get("tag") or ""), e.get("roleAttr"), e.get("text"))] + flags
        parts.append(f"screen {_screen_box(e, ox, oy, dpr)}")
        lines.append(f"[{e.get('i')}] " + " ".join(parts))
    lines.append("canvas- or div-drawn controls are not listed; click/fill take index= or selector=.")
    return "\n".join(lines)


def t_click(args: dict) -> str:
    with open_page(str(args.get("tab") or "")) as s:
        ensure_elements(s)
        payload = {"index": args.get("index"), "selector": args.get("selector")}
        info = s.eval(r"""
(function(a){
%s
  var picked = __strataPick(a);
  if (!picked.ok) return {ok:false, why: picked.why};
  var el = picked.el;
  el.scrollIntoView({block:'center', inline:'center'});
  var r = el.getBoundingClientRect();
  var cx = r.left + r.width / 2, cy = r.top + r.height / 2;
  var top = document.elementFromPoint(cx, cy);
  var covered = '';
  if (!top) covered = 'nothing at that point';
  else if (top !== el && !el.contains(top) && !top.contains(el)) {
    covered = 'topmost there is ' + __strataDesc(top) + ', the click may land on it';
  }
  return {ok:true, x: cx, y: cy, w: r.width, h: r.height, desc: __strataDesc(el),
          covered: covered, editable: !!el.isContentEditable || ['input','textarea','select'].indexOf(el.tagName.toLowerCase()) >= 0};
})(%s)
""" % (PICK_PRELUDE, json.dumps(payload, ensure_ascii=False)))
        if not info or not info.get("ok"):
            return f"not clicked: {(info or {}).get('why') or 'element not found'}"
        if info["w"] <= 0 or info["h"] <= 0:
            return f"not clicked: {info['desc']} has no size (collapsed or not rendered yet)"
        x, y = float(info["x"]), float(info["y"])
        for typ, btn, buttons in (("mouseMoved", "none", 0), ("mousePressed", "left", 1),
                                  ("mouseReleased", "left", 0)):
            s.send("Input.dispatchMouseEvent", {"type": typ, "x": x, "y": y, "button": btn,
                                                "buttons": buttons, "clickCount": 1
                                                if typ != "mouseMoved" else 0})
        time.sleep(0.15)
        after = s.eval("(function(){"
                       "var a = document.activeElement;"
                       "return {tag: a ? a.tagName.toLowerCase() : '',"
                       " role: a ? (a.getAttribute('role') || '').trim() : '',"
                       " text: a ? (a.innerText || a.value || a.getAttribute('aria-label') || '').replace(/\\s+/g,' ').trim().slice(0,40) : '',"
                       " url: location.href, title: document.title};})()")
    line = f"clicked {info['desc']} @{x:.0f},{y:.0f}"
    if after:
        tag = after.get("tag") or ""
        if tag in ("body", "html", ""):
            line += "; focus: none (page body)"
        else:
            line += "; focus: " + _desc(tag, after.get("role"), after.get("text"))
    out = [line]
    if info.get("covered"):
        out.append(f"note: {info['covered']}.")
    if after:
        title = str(after.get("title") or "(untitled)")
        out.append(f'page "{title}" {after.get("url")}')
    return "\n".join(out)


def t_fill(args: dict) -> str:
    text = str(args.get("text") or "")
    with open_page(str(args.get("tab") or "")) as s:
        ensure_elements(s)
        payload = {"index": args.get("index"), "selector": args.get("selector"), "text": text}
        res = s.eval(r"""
(function(a){
%s
  var picked = __strataPick(a);
  if (!picked.ok) return {ok:false, why: picked.why};
  var el = picked.el;
  el.scrollIntoView({block:'center', inline:'center'});
  el.focus();
  var tag = el.tagName.toLowerCase(), ok = false, readback = '';
  if (tag === 'input' || tag === 'textarea') {
    var proto = tag === 'input' ? HTMLInputElement.prototype : HTMLTextAreaElement.prototype;
    var desc = Object.getOwnPropertyDescriptor(proto, 'value');
    if (desc && desc.set) desc.set.call(el, a.text); else el.value = a.text;
    el.dispatchEvent(new Event('input', {bubbles:true, composed:true}));
    el.dispatchEvent(new Event('change', {bubbles:true}));
    readback = el.value;
    ok = el.value === a.text;
  } else if (tag === 'select') {
    el.value = a.text;
    el.dispatchEvent(new Event('input', {bubbles:true, composed:true}));
    el.dispatchEvent(new Event('change', {bubbles:true}));
    readback = el.value;
    ok = el.value === a.text;
  } else if (el.isContentEditable) {
    var sel = window.getSelection();
    sel.removeAllRanges();
    var range = document.createRange();
    range.selectNodeContents(el);
    sel.addRange(range);
    var done = false;
    try { done = document.execCommand('insertText', false, a.text); } catch (e) {}
    if (!done || (el.innerText || '').trim() !== a.text.trim()) el.textContent = a.text;
    try { el.dispatchEvent(new InputEvent('input', {bubbles:true, composed:true, data:a.text, inputType:'insertText'})); } catch (e) {}
    readback = (el.innerText || '').trim();
    ok = readback === a.text.trim();
  } else {
    return {ok:false, why: __strataDesc(el) + ' is not a text field or editable area', desc: __strataDesc(el)};
  }
  return {ok: ok, desc: __strataDesc(el), readback: readback.slice(0,60),
          focused: document.activeElement === el};
})(%s)
""" % (PICK_PRELUDE, json.dumps(payload, ensure_ascii=False)))
        if not res or not res.get("ok"):
            if res and res.get("desc"):
                return f"not filled: {res.get('why') or 'the value did not stick'}"
            return f"not filled: {(res or {}).get('why') or 'element not found'}"
        extra = ""
        if not res.get("focused"):
            extra = "; no keyboard focus (page manages focus)"
    desc = res["desc"]
    readback = res.get("readback")
    return f'filled {desc} = "{readback}"{extra}'


def t_focus(args: dict) -> str:
    with open_page(str(args.get("tab") or "")) as s:
        data = s.eval(r"""
(function(){
  var a = document.activeElement;
  if (!a || a === document.body || a === document.documentElement) {
    return {none: true, url: location.href, title: document.title};
  }
%s
  var r = a.getBoundingClientRect();
  var tag = a.tagName.toLowerCase();
  return {none: false, desc: __strataDesc(a),
          editable: !!a.isContentEditable || ['input','textarea','select'].indexOf(tag) >= 0,
          x: r.left, y: r.top, w: r.width, h: r.height,
          url: location.href, title: document.title};
})()
""" % PICK_PRELUDE)
    if not data or data.get("none"):
        title = str((data or {}).get("title") or "(untitled)")
        return ("focus: none (page body); the click missed anything typeable\n"
                f'page "{title}" {(data or {}).get("url")}')
    line = (f"focus: {data.get('desc')} @{float(data.get('x') or 0):.0f},{float(data.get('y') or 0):.0f} "
            f"{round(float(data.get('w') or 0))}x{round(float(data.get('h') or 0))}")
    if data.get("editable"):
        line += " editable"
    title = str(data.get("title") or "(untitled)")
    return line + f'\npage "{title}" {data.get("url")}'


def t_text(args: dict) -> str:
    chars = int(args.get("chars") or 6000)
    chars = max(500, min(MAX_TEXT_CHARS, chars))
    with open_page(str(args.get("tab") or "")) as s:
        data = s.eval(r"""
(function(){
  var body = document.body;
  var t = body ? (body.innerText || body.textContent || '') : '';
  t = t.replace(/[ \t\u00a0]+/g, ' ').replace(/\n{3,}/g, '\n\n').trim();
  return {title: document.title, url: location.href, text: t,
          focused: document.activeElement ? document.activeElement.tagName.toLowerCase() : ''};
})()
""") or {}
    body = data.get("text") or ""
    title = str(data.get("title") or "(untitled)")
    head = f'page "{title}" {data.get("url")}\n---\n'
    if not body:
        return head + "no visible text; the page may still be loading, or the content is canvas / images."
    if len(body) > chars:
        body = body[:chars] + f"\n... {len(body)} chars total, truncated to {chars}"
    return head + body


def call_tool(name: str, args: dict) -> str:
    plugin_gate.guard("browser")
    fn = {"status": t_status, "tabs": t_tabs, "elements": t_elements, "click": t_click,
          "fill": t_fill, "focus": t_focus, "text": t_text}.get(name)
    if not fn:
        raise ValueError(f"no such tool: {name}")
    if name in ("click", "fill") and ask_pending_fresh():
        raise Refused("a question or confirmation is waiting for the person on the page; "
                      "browser input is paused until they answer (don't click the page yourself).")
    return fn(args if isinstance(args, dict) else {})


TAB_PROP = {"type": "string"}
PICK_PROPS = {
    "index": {"type": "integer",
              "description": "Index from elements list."},
    "selector": {"type": "string",
                 "description": "CSS selector."},
}

TOOLS = [
    {
        "name": "status",
        "description": "Debug port and tab: browser, viewport, dpr, viewport origin on screen. Needs "
                       "--remote-debugging-port=9222; call first if any browser tool fails. "
                       "All tools: tab= is id/url/title keyword, default current tab.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tabs",
        "description": "List page tabs: title, url, id.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "match": {"type": "string", "description": "id/url/title keyword."},
                "use": {"type": "string", "description": "Make current."},
            },
        },
    },
    {
        "name": "elements",
        "description": "Clickable/typeable elements: index [n], role, text, editability, screen coords box, "
                       "viewport origin. Call first if a button is missing; canvas/div unlisted.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tab": TAB_PROP,
                "max": {"type": "integer", "description": "Max elements, default 120, cap 200."},
            },
        },
    },
    {
        "name": "click",
        "description": "Click element centre (real mouse, not el.click()) by index= or selector=. "
                       "Reports focus; read outcome with text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "index": PICK_PROPS["index"],
                "selector": PICK_PROPS["selector"],
                "tab": TAB_PROP,
            },
        },
    },
    {
        "name": "fill",
        "description": "Fill input/textarea/contenteditable/select by index= or selector=: focus, set text=, "
                       "fire input/change (React/Vue ok).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "index": PICK_PROPS["index"],
                "selector": PICK_PROPS["selector"],
                "text": {"type": "string", "description": "Value; select: option value."},
                "tab": TAB_PROP,
            },
            "required": ["text"],
        },
    },
    {
        "name": "focus",
        "description": "Keyboard focus target: label, editability, viewport box. Confirms a click hit.",
        "inputSchema": {"type": "object", "properties": {"tab": TAB_PROP}},
    },
    {
        "name": "text",
        "description": "Visible page text, truncated; use instead of screenshot OCR.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tab": TAB_PROP,
                "chars": {"type": "integer",
                          "description": "Max chars, default 6000, cap 20000."},
            },
        },
    },
]


# ---------------------------------------------------------------- MCP 协议
def reply(msg_id, result):
    out = {"jsonrpc": "2.0", "id": msg_id, "result": result}
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def error(msg_id, code, message):
    out = {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(msg) -> None:
    method = msg.get("method")
    msg_id = msg.get("id")
    if msg_id is None:                                   # 通知，不回
        return
    if method == "initialize":
        reply(msg_id, {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "browser", "version": "1.0.0"},
        })
    elif method == "tools/list":
        reply(msg_id, {"tools": TOOLS})
    elif method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name", "")
        args = params.get("arguments") or {}
        try:
            text = call_tool(name, args)
            reply(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
        except Exception as e:
            log(f"{name} failed: {type(e).__name__}: {e}")
            reply(msg_id, {"content": [{"type": "text", "text": f"{e}"}], "isError": True})
    elif method == "ping":
        reply(msg_id, {})
    else:
        error(msg_id, -32601, f"unknown method: {method}")


def main() -> int:
    # 协议规定 UTF-8：Windows 控制台默认代码页会把中文变成乱码，这里强制改回来
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stderr.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    log(f"ready, cdp {HOST}:{PORT}")
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            log(f"not JSON: {line[:80]}")
            continue
        if isinstance(msg, list):
            for m in msg:
                handle(m)
        else:
            handle(msg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
