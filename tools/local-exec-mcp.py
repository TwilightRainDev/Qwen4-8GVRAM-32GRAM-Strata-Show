"""local-exec-mcp - 让模型在本机上读、写、改文件并跑命令，MCP 标准输入输出传输，只用标准库。

    wsl.exe -e python3 tools/local-exec-mcp.py   （在模型目录里执行）

跑在 WSL 里，因为要动的代码和工具链都在 Linux 侧。Strata 作为 MCP 服务拉起它，工具只在请求带
strata_mcp 时交给模型。

边界（这是护栏，不是沙箱）：
  * 路径必须落在允许的根目录里，默认只有一个：环境变量 STRATA_EXEC_ROOTS 用冒号分隔，不设就是
    当前用户家目录下的 workspace。软链接解析后仍要落在里面。
  * 会删或覆盖数据的那几类命令（rm、dd、mkfs 之类）拒绝，拦下时把理由回给模型，让它去问用户；
    包一层的写法、跑脚本文件都放行，模型想用 bash 或 python3 跑自己写的脚本是正常用法。
  * 每次调用都记一行 JSON 到审计日志，路径见 LOG_PATH。
"""
from __future__ import annotations

import fnmatch
import json
import os
import pathlib
import re
import shlex
import subprocess
import signal
import threading
import sys
import time
import uuid

import plugin_gate          # 同目录的插件开关：页面上关掉这个插件，调用就到这里为止

PROTOCOL = "2025-06-18"
DEFAULT_ROOT = os.path.join(os.path.expanduser("~"), "workspace")
LOG_PATH = str(pathlib.Path(__file__).resolve().parent.parent / "logs" / "local-exec.jsonl")
MAX_OUT = 6000
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 110                        # 得比服务端 mcp.timeout_s（120 秒）小，否则是外面先把请求掐断

DESTRUCTIVE = {
    "rm", "rmdir", "unlink", "shred", "truncate", "wipefs", "dd", "mkfs", "mke2fs",
    "fdisk", "sfdisk", "parted", "blkdiscard", "mkswap", "shutdown", "reboot",
}
# 只拦会真的动到数据的那几类；包一层、再开一层解释器都放行，模型想跑脚本是正常用法


def log(msg: str) -> None:
    print(f"[local-exec] {msg}", file=sys.stderr, flush=True)


DENY_ROOTS = ["/mnt/c", "/mnt/C"]        # C 盘不开放，其余挂载盘都跟工作区一样可用


def denied(path: pathlib.Path) -> bool:
    return any(inside_str(str(path), pathlib.Path(x)) for x in DENY_ROOTS)


def inside_str(path: str, base: pathlib.Path) -> bool:
    try:
        pathlib.Path(path).resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False


def roots() -> list[pathlib.Path]:
    raw = os.environ.get("STRATA_EXEC_ROOTS") or DEFAULT_ROOT
    out = []
    for part in raw.split(":"):
        part = part.strip()
        if part:
            out.append(pathlib.Path(part).expanduser().resolve())
    return out or [pathlib.Path(DEFAULT_ROOT).resolve()]


def inside(path: str, base: pathlib.Path) -> bool:
    p = pathlib.Path(path).expanduser()
    p = (base / p).resolve() if not p.is_absolute() else p.resolve()
    try:
        p.relative_to(base)
        return True
    except ValueError:
        return False


def looks_like_flag(token: str) -> bool:
    """命令开关长得也像绝对路径（cmd.exe /c），只有再带一段或确实存在时才当路径。"""
    if not token.startswith("/") or token.startswith("//"):
        return False
    if token.count("/") > 1:
        return False
    return not os.path.exists(token)


def deny_drive(token: str) -> str | None:
    """Windows 写法（C:\、D:/）直接判盘符：C 盘不开放。"""
    if len(token) > 2 and token[1] == ":" and token[2] in "\\/":
        letter = token[0].lower()
        if letter == "c":
            return f"C: drive is off limits: {token}"
    return None


def resolve(path: str) -> pathlib.Path:
    """把相对路径按第一个允许的根目录展开，并检查没有跑到外面去。"""
    base = roots()[0]
    p = pathlib.Path(path or ".").expanduser()
    p = (base / p).resolve() if not p.is_absolute() else p.resolve()
    if denied(p):
        raise ValueError("C: drive is off limits; ask the user to do it themselves")
    allowed = [b for b in roots() if inside(str(p), b)]
    if not allowed:
        raise ValueError(f"path outside allowed roots: {p} (roots: {', '.join(str(b) for b in roots())})")
    return p


def audit(tool: str, args: dict, ok: bool, detail: str = "") -> None:
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "tool": tool,
                                "args": args, "ok": ok, "detail": detail[:400]}, ensure_ascii=False) + "\n")
    except OSError as e:
        log(f"audit log failed: {e}")


def clip(text: str) -> str:
    if len(text) <= MAX_OUT:
        return text
    return text[:MAX_OUT] + f"\n... [truncated, {len(text)} chars total]"


def do_list(path: str) -> str:
    p = resolve(path)
    if not p.is_dir():
        raise ValueError(f"not a directory: {p}")
    lines = []
    for entry in sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name)):
        if entry.is_dir():
            lines.append(f"{entry.name}/")
        else:
            lines.append(f"{entry.name}  {entry.stat().st_size} bytes")
    return "\n".join(lines) or "(empty directory)"


def do_read(path: str, start: int, lines: int) -> str:
    p = resolve(path)
    if not p.is_file():
        raise ValueError(f"not a file: {p}")
    if p.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("file over 20 MB; pass start/lines to read a range")
    data = p.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, int(start or 1))
    lines = max(1, min(2000, int(lines or 200)))
    chunk = data[start - 1:start - 1 + lines]
    head = f"{p} ({len(data)} lines, showing {start}-{start + len(chunk) - 1})\n"
    return head + "\n".join(chunk)


def do_write(path: str, content: str, mode: str) -> str:
    p = resolve(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if mode == "append":
        with open(p, "a", encoding="utf-8") as f:
            f.write(content)
    else:
        p.write_text(content, encoding="utf-8")
    verb = "appended" if mode == "append" else "wrote"
    return f"{verb} {len(content.encode('utf-8'))} bytes to {p}"


def do_patch(path: str, old: str, new: str, all_: bool) -> str:
    p = resolve(path)
    if not p.is_file():
        raise ValueError(f"not a file: {p}")
    text = p.read_text(encoding="utf-8")
    count = text.count(old)
    if count == 0:
        raise ValueError("old text not found; file unchanged")
    if count > 1 and not all_:
        raise ValueError(f"old text matches {count} times; pass all=true to replace all")
    text = text.replace(old, new) if all_ else text.replace(old, new, 1)
    p.write_text(text, encoding="utf-8")
    n = count if all_ else 1
    return f"patched {n} {'match' if n == 1 else 'matches'} in {p} ({len(text.splitlines())} lines now)"


def do_find(pattern: str, path: str) -> str:
    base = resolve(path)
    hits = []
    for cur, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv")]
        for name in files:
            full = os.path.join(cur, name)
            if fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(full, pattern):
                hits.append(full)
                if len(hits) >= 200:
                    break
        if len(hits) >= 200:
            break
    return "\n".join(hits) if hits else f"no files matching {pattern}"


def do_grep(pattern: str, path: str, glob: str, max_hits: int) -> str:
    import re
    base = resolve(path)
    try:
        rx = re.compile(pattern)
    except re.error as e:
        raise ValueError(f"bad regex: {e}")
    hits = []
    for cur, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv")]
        for name in files:
            if glob and not fnmatch.fnmatch(name, glob):
                continue
            full = os.path.join(cur, name)
            try:
                if os.path.getsize(full) > 5 * 1024 * 1024:
                    continue
                with open(full, encoding="utf-8", errors="replace") as f:
                    for i, line in enumerate(f, 1):
                        if rx.search(line):
                            hits.append(f"{full}:{i}: {line.rstrip()[:200]}")
                            if len(hits) >= max_hits:
                                break
            except OSError:
                continue
            if len(hits) >= max_hits:
                break
        if len(hits) >= max_hits:
            break
    return "\n".join(hits) if hits else "no matching lines"


def check_command(command: str, workdir: pathlib.Path | None = None) -> str | None:
    """拦下伸到允许目录之外的路径；会毁数据的命令不直接拒，交回去让调用者请示用户。"""
    base = workdir or roots()[0]
    risky = None
    for chunk in command.replace("&&", ";").replace("||", ";").replace("|", ";").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            words = shlex.split(chunk)
        except ValueError:
            words = chunk.split()
        for w in words:
            name = os.path.basename(w)
            if name in DESTRUCTIVE and risky is None:
                risky = name
            drive = deny_drive(w)
            if drive:
                raise ValueError(drive + "; ask the user to run it")
            if looks_like_flag(w):
                continue
            if w in (">", ">>") or w.startswith(("/", "~", "..")):
                # 绝对路径、家目录写法、向上跳一级的写法，都得落在允许的目录里
                target = w if w not in (">", ">>") else ""
                if not target:
                    continue
                try:
                    resolve(str((base / target).expanduser()) if not target.startswith(("/", "~")) else str(pathlib.Path(target).expanduser()))
                except ValueError as e:
                    raise ValueError(f"blocked path {w}: {e}") from None
    return risky


PROCS: dict = {}          # 正在跑的命令，按请求编号存，方便被取消时掐掉
CANCELLED: dict = {}
PROC_LOCK = threading.Lock()
RECENT: dict = {}         # 归一化后的命令 -> 出现时间与上一条原文，用来报重复
RECENT_WINDOW_S = 900
RECENT_LOCK = threading.Lock()


def normalize_command(command: str) -> str:
    """把命令压成可比较的形状：数字、空白都不算差别。"""
    return " ".join(re.sub(r"\d+", "#", command).split())


def kill_proc(proc) -> None:
    """连同它起的子进程一起杀掉。"""
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass


def cancel(slot) -> None:
    """服务端说这条请求不用等了：把正在跑的命令掐掉。"""
    if slot is None:
        return
    with PROC_LOCK:
        CANCELLED[slot] = True
        proc = PROCS.get(slot)
    if proc is not None:
        kill_proc(proc)
        log(f"请求 {slot} 被取消，命令已终止")


def repeat_note(command: str) -> str:
    """同一条命令第几次出现，并引出上一次那条长什么样。第一次返回空串。"""
    key = normalize_command(command)
    now = time.time()
    with RECENT_LOCK:
        entry = RECENT.get(key) or {"stamps": [], "last": ""}
        stamps = [t for t in entry["stamps"] if now - t < RECENT_WINDOW_S]
        previous = entry.get("last") or ""
        stamps.append(now)
        RECENT[key] = {"stamps": stamps, "last": command}
        count = len(stamps)
    if count <= 1:
        return ""
    shown = " ".join(previous.split())[:120]
    return f'note: command repeated {count}x; previous: "{shown}"'


ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
ASK_DIR = pathlib.Path(os.environ.get("STRATA_ASK_DIR") or (ROOT_DIR / "ask"))
DANGER_FILE = pathlib.Path(os.environ.get("STRATA_DANGER_FILE") or (ROOT_DIR / "exec-danger.json"))
DANGER_WAIT_S = float(os.environ.get("STRATA_DANGER_WAIT_S", "300"))
# 页面上那个确认表单：label 是中文（人看的），label_en 是英文镜像；答案按 label 原样回传
PERMIT, REFUSE = "允许这一次", "不要执行"
PERMIT_EN, REFUSE_EN = "Allow once", "Don't run"


def danger_on() -> bool:
    """设置抽屉里那个危险模式的开关，默认关。"""
    try:
        return json.loads(DANGER_FILE.read_text(encoding="utf-8")).get("on") is True
    except (OSError, ValueError):
        return False


def read_json(path: pathlib.Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def ask_permission(what: str, what_en: str, command: str) -> bool | None:
    """把危险命令摆到页面上让人拍板。允许返回 True，拒绝返回 False，没人答返回 None。"""
    token = uuid.uuid4().hex[:12]
    shown = " ".join(command.split())[:280]
    body = {"id": token, "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "questions": [{"header": "危险命令", "header_en": "Dangerous command",
                           "question": f"模型想执行一条命令，{what}：{shown}",
                           "question_en": f"The model wants to run a command; {what_en}: {shown}",
                           "multi": False,
                           "options": [{"label": PERMIT, "label_en": PERMIT_EN,
                                        "description": "只执行这一次，之后照旧拦",
                                        "description_en": "Run it this once; blocked as usual afterwards"},
                                       {"label": REFUSE, "label_en": REFUSE_EN,
                                        "description": "这条不执行",
                                        "description_en": "Don't run this one"}]}]}
    try:
        ASK_DIR.mkdir(parents=True, exist_ok=True)
        (ASK_DIR / "answer.json").unlink(missing_ok=True)
        tmp = ASK_DIR / "pending.tmp"
        tmp.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(ASK_DIR / "pending.json")
    except OSError as e:
        log(f"没法把确认写到页面：{e}")
        return None
    log(f"危险命令等确认 {token}")
    deadline = time.time() + DANGER_WAIT_S
    try:
        while time.time() < deadline:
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


def decode_out(raw) -> str:
    """Windows 那边（cmd、powershell）回的是 GBK，先按 UTF-8 试，不行再按 GBK。"""
    if isinstance(raw, str) or raw is None:
        return raw or ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("gbk", "replace")


def do_run(command: str, cwd: str, timeout_s: int, slot=None) -> str:
    workdir = resolve(cwd or ".")
    if not workdir.is_dir():
        raise ValueError(f"no such working directory: {workdir}")
    risky = check_command(command, workdir)
    if risky:
        if danger_on():
            log(f"危险模式开着，直接执行：{command[:80]}")
        else:
            verdict = ask_permission(f"命令里有 {risky}，会删掉或覆盖已有数据",
                                     f"it contains {risky}, which deletes or overwrites data", command)
            if verdict is None:
                return f"refused: destructive command ({risky}); no answer from the user (timed out or page closed)"
            if not verdict:
                return f"refused: destructive command ({risky}); user declined"
    timeout_s = max(1, min(MAX_TIMEOUT, int(timeout_s or DEFAULT_TIMEOUT)))
    proc = subprocess.Popen(command, shell=True, executable="/bin/bash", cwd=str(workdir),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True,
                            env={**os.environ, "GIT_PAGER": "cat", "PAGER": "cat"})
    if slot is not None:
        with PROC_LOCK:
            PROCS[slot] = proc
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            kill_proc(proc)
            proc.communicate()
            raise RuntimeError(f"timed out after {timeout_s}s; command killed") from None
    finally:
        if slot is not None:
            with PROC_LOCK:
                PROCS.pop(slot, None)
    stdout, stderr = decode_out(stdout), decode_out(stderr)
    if slot is not None and CANCELLED.pop(slot, None):
        return "cancelled: command killed on stop request"
    head = f"exit {proc.returncode}, {len(stdout.encode('utf-8'))} bytes stdout"
    if stderr.strip():
        head += f", {len(stderr.encode('utf-8'))} bytes stderr"
    out = [head]
    if stdout.strip():
        out.append(stdout.rstrip())
    if stderr.strip():
        out.append("stderr:\n" + stderr.rstrip())
    note = repeat_note(command)
    if note:
        out.append(note)
    return clip("\n".join(out))


TOOLS = [
    {"name": "list_dir", "description": "List files and subdirectories with byte sizes. Relative paths resolve against the workspace root.",
     "inputSchema": {"type": "object", "properties": {"path": {"type": "string", "description": "Directory path."}}, "required": ["path"]}},
    {"name": "read_file", "description": "Read a text file by line range, first 200 lines by default. Lines are returned as-is.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}, "start": {"type": "integer", "description": "First line to read, 1-based. Default 1."},
         "lines": {"type": "integer", "description": "How many lines, default 200, max 2000."}}, "required": ["path"]}},
    {"name": "write_file", "description": "Write a text file, creating parent directories. Overwrites by default; mode=append appends.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}, "content": {"type": "string"},
         "mode": {"type": "string", "enum": ["overwrite", "append"]}}, "required": ["path", "content"]}},
    {"name": "patch_file", "description": "Replace exact text in a file and report the match count. Nothing changes if old text is not found.",
     "inputSchema": {"type": "object", "properties": {
         "path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"},
         "all": {"type": "boolean", "description": "Replace every occurrence; default replaces the first only."}},
      "required": ["path", "old", "new"]}},
    {"name": "find_files", "description": "Find files by name or path glob, e.g. *.md or src/*.py. Skips .git and node_modules.",
     "inputSchema": {"type": "object", "properties": {
         "pattern": {"type": "string"}, "path": {"type": "string", "description": "Directory to start from, default workspace root."}},
      "required": ["pattern"]}},
    {"name": "grep_files", "description": "Search file contents by regex and return path, line number, and line. Skips files over 5 MB.",
     "inputSchema": {"type": "object", "properties": {
         "pattern": {"type": "string"}, "path": {"type": "string"},
         "glob": {"type": "string", "description": "Only files matching this glob, e.g. *.md."},
         "max_hits": {"type": "integer", "description": "Max hits, default 40."}},
      "required": ["pattern"]}},
    {"name": "run_command", "description": "Run a bash command in WSL and return exit code plus output. Destructive commands need user approval.",
     "inputSchema": {"type": "object", "properties": {
         "command": {"type": "string"}, "cwd": {"type": "string", "description": "Working directory, default workspace root."},
         "timeout_s": {"type": "integer", "description": "Timeout in seconds, default 60, max 110."}},
      "required": ["command"]}},
]


def call_tool(name: str, a: dict, slot=None) -> str:
    plugin_gate.guard("local")
    if name == "list_dir":
        return do_list(a.get("path", "."))
    if name == "read_file":
        return do_read(a.get("path"), a.get("start", 1), a.get("lines", 200))
    if name == "write_file":
        return do_write(a.get("path"), a.get("content", ""), a.get("mode", "overwrite"))
    if name == "patch_file":
        return do_patch(a.get("path"), a.get("old", ""), a.get("new", ""), bool(a.get("all")))
    if name == "find_files":
        return do_find(a.get("pattern", "*"), a.get("path", "."))
    if name == "grep_files":
        return do_grep(a.get("pattern", ""), a.get("path", "."), a.get("glob", ""), max(1, min(200, int(a.get("max_hits") or 40))))
    if name == "run_command":
        return do_run(a.get("command", ""), a.get("cwd", "."), a.get("timeout_s", DEFAULT_TIMEOUT), slot)
    raise ValueError(f"unknown tool: {name}")


OUT_LOCK = threading.Lock()


def reply(msg_id, result):
    line = json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}, ensure_ascii=False) + "\n"
    with OUT_LOCK:
        sys.stdout.write(line)
        sys.stdout.flush()


def handle(msg) -> None:
    method, msg_id = msg.get("method"), msg.get("id")
    if msg_id is None:
        if method == "notifications/cancelled":
            rid = (msg.get("params") or {}).get("requestId")
            with PROC_LOCK:
                running = sorted(PROCS)
            log(f"收到取消 requestId={rid}，在跑的工具请求={running}")
            cancel(rid)
        return
    if method == "initialize":
        reply(msg_id, {"protocolVersion": PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": "local-exec", "version": "1.0.0"}})
    elif method == "tools/list":
        reply(msg_id, {"tools": TOOLS})
    elif method == "tools/call":
        p = msg.get("params") or {}
        name, args = p.get("name", ""), p.get("arguments") or {}
        try:
            text = call_tool(name, args if isinstance(args, dict) else {}, msg_id)
            audit(name, args, True, text)
            reply(msg_id, {"content": [{"type": "text", "text": text}], "isError": False})
        except Exception as e:
            audit(name, args, False, f"{type(e).__name__}: {e}")
            reply(msg_id, {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True})
    elif method == "ping":
        reply(msg_id, {})
    else:
        reply(msg_id, {"content": [{"type": "text", "text": f"unknown method: {method}"}], "isError": True})


def main() -> int:
    log(f"ready, roots={[str(r) for r in roots()]}")
    for raw in sys.stdin.buffer:
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        for m in (msg if isinstance(msg, list) else [msg]):
            if not isinstance(m, dict):
                continue
            if m.get("method") == "tools/call":
                threading.Thread(target=handle, args=(m,), daemon=True).start()
            else:
                handle(m)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
