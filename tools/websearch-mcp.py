"""websearch-mcp - 给 Strata 聊天用的联网检索，MCP 标准输入输出传输，只用标准库。

    python websearch-mcp.py          （由 Strata 按 strata-serve.json 里的 mcp_servers 启动）

两个工具：
  web_search  给一个检索词，返回标题 / 网址 / 摘要。依次试 Bing、DuckDuckGo 的免脚本页、中文维基，
              哪个先凑够条数就用哪个，单个源出错就跳过。
  fetch_page  给一个网址，抓回来去掉标签，返回正文前若干字符。检索摘要不够用时再用它。

协议是 JSON-RPC 2.0，一行一条消息，写在标准输入输出上。日志一律走标准错误，标准输出只放协议消息。
"""
from __future__ import annotations

import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

import plugin_gate          # 同目录的插件开关：页面上关掉这个插件，调用就到这里为止

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
PROTOCOL = "2025-06-18"
MAX_PAGE_CHARS = 6000


def log(msg: str) -> None:
    print(f"[websearch] {msg}", file=sys.stderr, flush=True)


def _get(url, timeout=10, data=None) -> str:
    req = urllib.request.Request(
        url, data=data,
        headers={
            "User-Agent": UA,
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,ja;q=0.7",
        },
        method="POST" if data is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", " ", s or "")
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"\s+", " ", s).strip()


def _dedupe(hits):
    seen, out = set(), []
    for h in hits:
        title = (h.get("title") or "").strip()
        url = (h.get("url") or "").strip()
        if not title:
            continue
        key = url or title
        if key in seen:
            continue
        seen.add(key)
        out.append({"title": title[:160], "url": url[:400], "snippet": (h.get("snippet") or "")[:300]})
    return out


def _bing(q, limit):
    raw = _get("https://www.bing.com/search?" + urllib.parse.urlencode({"q": q, "setlang": "zh-CN"}))
    hits = []
    for block in re.findall(r'(?is)<li class="b_algo".*?</li>', raw)[:limit]:
        m = re.search(r'(?is)<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block)
        if not m:
            continue
        snip = re.search(r"(?is)<p[^>]*>(.*?)</p>", block)
        hits.append({"title": _text(m.group(2)), "url": html.unescape(m.group(1)),
                     "snippet": _text(snip.group(1)) if snip else ""})
    return hits


def _ddg(q, limit):
    body = urllib.parse.urlencode({"q": q}).encode()
    raw = _get("https://html.duckduckgo.com/html/", data=body)
    blocks = re.findall(r'(?is)class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?'
                        r'class="result__snippet"[^>]*>(.*?)</(?:a|td)', raw)
    if not blocks:
        links = re.findall(r'(?is)class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', raw)
        snips = re.findall(r'(?is)class="result__snippet"[^>]*>(.*?)</(?:a|td|div)', raw)
        blocks = [(h, t, snips[i] if i < len(snips) else "") for i, (h, t) in enumerate(links)]
    hits = []
    for href, title, snip in blocks[:limit]:
        url = html.unescape(href)
        qs = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if "uddg" in qs:
            url = qs["uddg"][0]
        hits.append({"title": _text(title), "url": url, "snippet": _text(snip)})
    return hits


def _wiki(q, limit):
    raw = _get("https://zh.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "opensearch", "search": q, "limit": limit, "namespace": 0, "format": "json"}))
    data = json.loads(raw)
    return [{"title": t, "url": u, "snippet": " ".join(d for d in (ds,) if d)}
            for t, ds, u in zip(data[1], data[2], data[3])]


def search(query: str, limit: int = 5) -> list:
    q = (query or "").strip()
    if not q:
        return []
    limit = max(1, min(10, int(limit or 5)))
    hits = []
    for fn, cap in ((_bing, limit), (_ddg, limit), (_wiki, min(3, limit))):
        try:
            hits.extend(fn(q, cap))
        except Exception as e:                      # 单个源失败不影响其它源
            log(f"{fn.__name__} failed: {type(e).__name__}: {e}")
        if len(_dedupe(hits)) >= limit:
            break
    return _dedupe(hits)[:limit]


def fetch(url: str, chars: int = 4000) -> str:
    u = (url or "").strip()
    if not re.match(r"(?i)^https?://", u):
        raise ValueError("url must start with http:// or https://")
    chars = max(500, min(MAX_PAGE_CHARS, int(chars or 4000)))
    raw = _get(u, timeout=15)
    body = _text(raw)
    if not body:
        return "page returned no text (may need a login or JS rendering)"
    total = len(body)
    if total > chars:
        return f"page text {chars} of {total} chars:\n" + body[:chars]
    return f"page text {total} chars:\n" + body


TOOLS = [
    {
        "name": "web_search",
        "description": "Search the web and return titles, URLs, and snippets. Use for current events, live data, "
                       "or facts you are unsure about.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords, not a sentence."},
                "count": {"type": "integer", "description": "How many results, 1 to 10, default 5."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "fetch_page",
        "description": "Fetch a page and return its plain text. Use when search snippets are not enough.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Full http:// or https:// URL."},
                "chars": {"type": "integer", "description": "Max characters to return, default 4000, max 6000."},
            },
            "required": ["url"],
        },
    },
]


def call_tool(name: str, args: dict) -> str:
    plugin_gate.guard("web")
    if name == "web_search":
        hits = search(args.get("query", ""), args.get("count", 5))
        if not hits:
            return "no results; try different keywords"
        lines = [f'{len(hits)} results for "{args.get("query", "").strip()}":']
        for i, h in enumerate(hits, 1):
            lines.append(f"{i}. {h['title']}")
            if h["url"]:
                lines.append(f"   {h['url']}")
            if h["snippet"]:
                lines.append(f"   {h['snippet']}")
        return "\n".join(lines)
    if name == "fetch_page":
        return fetch(args.get("url", ""), args.get("chars", 4000))
    raise ValueError(f"unknown tool: {name}")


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
            "serverInfo": {"name": "websearch", "version": "1.0.0"},
        })
    elif method == "tools/list":
        reply(msg_id, {"tools": TOOLS})
    elif method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name", "")
        args = params.get("arguments") or {}
        try:
            text = call_tool(name, args if isinstance(args, dict) else {})
            reply(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
        except Exception as e:
            log(f"{name} failed: {type(e).__name__}: {e}")
            reply(msg_id, {"content": [{"type": "text", "text": f"error: {type(e).__name__}: {e}"}],
                           "isError": True})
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
    log("ready")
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
