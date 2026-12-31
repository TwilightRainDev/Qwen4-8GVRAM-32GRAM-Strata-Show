"""ask-user - 让模型停下来问人，纯标准库，走 MCP 的 stdio。

工具 `ask_user` 接受一到四个问题，每题两到四个选项，还可以让用户自己写答案。
问题写进 ask/pending.json，然后等页面上的表单把答案写进 ask/answer.json。
等不到（用户关页面、超时）就返回「用户没有回答」，模型据此自己决定怎么办。

页面那半在 tools/plugin.js，由入口转发层注入。
"""
from __future__ import annotations

import json
import os
import pathlib
import sys
import time
import uuid

import plugin_gate          # 同目录的插件开关：页面上关掉这个插件，调用就到这里为止

PROTOCOL = "2024-11-05"
HERE = pathlib.Path(__file__).resolve().parent
ASK_DIR = pathlib.Path(os.environ.get("STRATA_ASK_DIR") or (HERE.parent / "ask"))
WAIT_S = float(os.environ.get("STRATA_ASK_WAIT_S", "540"))
POLL_S = 0.25
MAX_QUESTIONS, MAX_OPTIONS = 4, 4

TOOL = {
    "name": "ask_user",
    "description": (
        "Ask the user questions and wait for the answers. Use when a decision or information only the user "
        "has blocks progress."),
    "inputSchema": {
        "type": "object",
        "properties": {
            "questions": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_QUESTIONS,
                "items": {
                    "type": "object",
                    "properties": {
                        "header": {"type": "string", "description": "Short group or topic label."},
                        "question": {"type": "string", "description": "The question itself, one sentence."},
                        "multi": {"type": "boolean", "description": "Allow multiple answers; default single."},
                        "options": {
                            "type": "array", "minItems": 2, "maxItems": MAX_OPTIONS,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "label": {"type": "string", "description": "Short option name."},
                                    "description": {"type": "string", "description": "What the option means, one line."},
                                },
                                "required": ["label"],
                            },
                        },
                    },
                    "required": ["question", "options"],
                },
            },
        },
        "required": ["questions"],
    },
}


def log(msg: str) -> None:
    print(f"[ask-user] {msg}", file=sys.stderr, flush=True)


def clean_questions(raw) -> list:
    """把模型给的问题整理成页面能直接用的形状，乱了也不报错。"""
    out = []
    for item in (raw or [])[:MAX_QUESTIONS]:
        if not isinstance(item, dict):
            continue
        question = " ".join(str(item.get("question") or "").split())
        options = []
        for opt in (item.get("options") or [])[:MAX_OPTIONS]:
            if isinstance(opt, dict):
                label = " ".join(str(opt.get("label") or "").split())
                desc = " ".join(str(opt.get("description") or "").split())
            else:
                label, desc = " ".join(str(opt).split()), ""
            if label:
                options.append({"label": label[:60], "description": desc[:160]})
        if question and options:
            out.append({"header": " ".join(str(item.get("header") or "").split())[:24],
                        "question": question[:400], "multi": item.get("multi") is True,
                        "options": options})
    return out


def read_json(path: pathlib.Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_json(path: pathlib.Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def ask(raw) -> str:
    questions = clean_questions(raw)
    if not questions:
        return "error: no usable questions (each needs a question text and 2+ options)"
    token = uuid.uuid4().hex[:12]
    ASK_DIR.mkdir(parents=True, exist_ok=True)
    (ASK_DIR / "answer.json").unlink(missing_ok=True)
    write_json(ASK_DIR / "pending.json",
               {"id": token, "questions": questions, "ts": time.strftime("%Y-%m-%dT%H:%M:%S")})
    log(f"asked {len(questions)} questions, token={token}")
    deadline = time.time() + WAIT_S
    try:
        while time.time() < deadline:
            answer = read_json(ASK_DIR / "answer.json")
            if isinstance(answer, dict) and answer.get("id") == token:
                (ASK_DIR / "pending.json").unlink(missing_ok=True)
                (ASK_DIR / "answer.json").unlink(missing_ok=True)
                if answer.get("skip") is True:
                    return "user skipped the questions; continue with your best judgment and state your assumptions"
                return format_answers(questions, answer.get("answers") or {})
            time.sleep(POLL_S)
    finally:
        (ASK_DIR / "pending.json").unlink(missing_ok=True)
        log(f"ask {token} finished")
    return "no answer from the user (timed out or the page was closed)"


def format_answers(questions: list, answers: dict) -> str:
    lines = []
    for i, q in enumerate(questions):
        picked = answers.get(str(i)) or answers.get(i) or []
        if isinstance(picked, str):
            picked = [picked]
        picked = [str(p).strip() for p in (picked or []) if str(p).strip()]
        lines.append(f"{i + 1}. {q['question']}")
        lines.append("   answer: " + ("; ".join(picked) if picked else "(nothing picked or typed)"))
    return "\n".join(lines)


def reply(msg_id, result) -> None:
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": msg_id, "result": result}, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def handle(msg: dict) -> None:
    method, msg_id = msg.get("method"), msg.get("id")
    if msg_id is None:
        return
    if method == "initialize":
        reply(msg_id, {"protocolVersion": PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                       "serverInfo": {"name": "ask-user", "version": "1.0.0"}})
    elif method == "tools/list":
        reply(msg_id, {"tools": [TOOL]})
    elif method == "tools/call":
        params = msg.get("params") or {}
        args = params.get("arguments") or {}
        try:
            plugin_gate.guard("ask")
            text = ask(args.get("questions") if isinstance(args, dict) else None)
            reply(msg_id, {"content": [{"type": "text", "text": text}], "isError": text.startswith("error:")})
        except Exception as e:
            reply(msg_id, {"content": [{"type": "text", "text": f"error: {e}"}], "isError": True})
    elif method == "ping":
        reply(msg_id, {})
    else:
        reply(msg_id, {"content": [{"type": "text", "text": f"unknown method: {method}"}], "isError": True})


def main() -> int:
    log(f"ready, dir={ASK_DIR}, wait={WAIT_S:.0f}s")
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
