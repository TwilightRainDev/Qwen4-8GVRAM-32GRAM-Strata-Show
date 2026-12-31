"""把回答下的 meta 行改成按当前界面语言拼的结构化数据，终端包升级后重跑一次。

    python tools/patches/serve-web-meta.py

原来 app.js 在回答结束时把按当时语言拼好的 token / 速度 / 工具调用文本直接写进消息的 m.meta，
切语言后旧消息不跟着变；history.js / chats-ui.js 编辑回答时也把当前语言的 "Edited" 写进 meta。
这个补丁把消息里的 meta 改成结构化对象，显示时再用 i18n 模板按当前语言拼；旧的字符串型 meta 不再显示。

改的是 bench/strata-terminal/serve/web/{app.js,history.js,chats-ui.js}，属于引擎自带的文件，
**每次升级终端包之后要重新跑一遍这个脚本**。
"""
import pathlib
import sys

WEB = pathlib.Path(__file__).resolve().parents[2] / "bench/strata-terminal/serve/web"

EDITS = [
    ("app.js",
     '''  el.querySelector(".meta-text").textContent = m.meta || (streaming ? "" : m.stopped ? tr("chat.stopped", "Stopped") : "");''',
     '''  el.querySelector(".meta-text").textContent = StrataHistory.metaText(m, tr, fmt);'''),
    ("app.js",
     '''  const n = usage ? usage.completion_tokens : null;
  const ended = cut ? tr("chat.interruptedLower", "interrupted") : tr("chat.stoppedLower", "stopped");
  if (n && firstAt) {
    const secs = (performance.now() - firstAt) / 1000;
    m.meta = tr("chat.tokens", {one: "{n} token", other: "{n} tokens"}, {n: fmt(n), count: n}) + (secs > 0.25 ? ` · ${fmt(n / secs, 1)} tok/s` : "") + (m.stopped ? ` · ${ended}` : "") +
             (projectionLoaded() ? (settings.esp ? ` · ${tr("chat.projectionOn", "projection on")}` : ` · ${tr("chat.projectionOff", "projection off")}`) : "");
  } else if (m.stopped) {
    m.meta = cut ? tr("chat.interrupted", "Interrupted") : tr("chat.stopped", "Stopped");
  }
  for (const t of m.tools || []) if (t.state === "writing" || t.state === "running") { t.state = "skipped"; t.ms = null; }
  const ran = (m.tools || []).filter((t) => t.state === "done" || t.state === "error").length;
  if (ran) m.meta = `${m.meta ? `${m.meta} · ` : ""}${tr("chat.toolCalls", {one: "{n} tool call", other: "{n} tool calls"}, {n: ran})}`;
  if (m.limit) m.meta = `${m.meta || ""} · ${tr("chat.toolLimit", "stopped at the limit of {n} tool rounds (mcp.max_rounds)", {n: m.limit})}`;
  if (m.fromThinking) m.meta = `${m.meta ? `${m.meta} · ` : ""}${tr("chat.fromStoppedThinking", "answer from the stopped thinking")}`;''',
     '''  const n = usage ? usage.completion_tokens : null;
  const meta = {};
  if (n && firstAt) {
    const secs = (performance.now() - firstAt) / 1000;
    Object.assign(meta, {tokens: n, secs});
    if (m.stopped) Object.assign(meta, {stopped: true, interrupted: !!cut});
    if (projectionLoaded()) meta.projection = !!settings.esp;
  } else if (m.stopped) {
    Object.assign(meta, {stopped: true, interrupted: !!cut});
  }
  for (const t of m.tools || []) if (t.state === "writing" || t.state === "running") { t.state = "skipped"; t.ms = null; }
  const ran = (m.tools || []).filter((t) => t.state === "done" || t.state === "error").length;
  if (ran) meta.toolCalls = ran;
  if (m.limit) meta.limit = m.limit;
  if (m.fromThinking) meta.fromThinking = true;
  if (Object.keys(meta).length) m.meta = meta; else delete m.meta;'''),
    ("history.js",
     '''  // Edit the answer at i: its text replaced, its thinking, tool calls, error and stats dropped, everything after it hidden
  function editAnswer(messages, i, text, meta = "Edited") {
    const m = messages[i];
    if (!m || m.role !== "assistant") return null;
    return {keep: [...messages.slice(0, i), {role: "assistant", text, time: m.time, meta}], hidden: messages.length - i - 1};
  }''',
     '''  // Edit the answer at i: its text replaced, its thinking, tool calls, error and stats dropped, the edit kept as a
  // structured mark (the word for it is chosen when the page shows the message), everything after it hidden
  function editAnswer(messages, i, text, meta = {edited: true}) {
    const m = messages[i];
    if (!m || m.role !== "assistant") return null;
    const record = meta && typeof meta === "object" && !Array.isArray(meta) ? {...meta} : {edited: true};
    return {keep: [...messages.slice(0, i), {role: "assistant", text, time: m.time, meta: record}], hidden: messages.length - i - 1};
  }
  // The line under an answer, built from its structured meta record in the page's current language. A string meta from
  // an older version is left alone (not parsed, not shown). `tr` and `fmt` are the page's translation and number helpers.
  function metaText(m, tr, fmt) {
    if (!m || !m.meta || typeof m.meta !== "object" || Array.isArray(m.meta)) return "";
    const meta = m.meta, parts = [];
    if (meta.tokens != null) {
      let s = tr("chat.tokens", {one: "{n} token", other: "{n} tokens"}, {n: fmt(meta.tokens), count: meta.tokens});
      if (meta.secs > 0.25) s += ` · ${fmt(meta.tokens / meta.secs, 1)} tok/s`;
      if (meta.stopped) s += ` · ${meta.interrupted ? tr("chat.interruptedLower", "interrupted") : tr("chat.stoppedLower", "stopped")}`;
      parts.push(s);
    } else if (meta.stopped) {
      parts.push(meta.interrupted ? tr("chat.interrupted", "Interrupted") : tr("chat.stopped", "Stopped"));
    }
    if (meta.projection != null) parts.push(meta.projection ? tr("chat.projectionOn", "projection on") : tr("chat.projectionOff", "projection off"));
    if (meta.toolCalls) parts.push(tr("chat.toolCalls", {one: "{n} tool call", other: "{n} tool calls"}, {n: meta.toolCalls}));
    if (meta.limit) parts.push(tr("chat.toolLimit", "stopped at the limit of {n} tool rounds (mcp.max_rounds)", {n: meta.limit}));
    if (meta.fromThinking) parts.push(tr("chat.fromStoppedThinking", "answer from the stopped thinking"));
    if (meta.edited) parts.push(tr("hist.edited", "Edited"));
    return parts.join(" · ");
  }'''),
    ("history.js",
     '''               regenerate, editAnswer, branch, THUMB_MAX_CHARS, validThumb, makeThumb, parseChatMarkdown, FINISH_CHARS, canFinishFromThinking, finishTurn};''',
     '''               regenerate, editAnswer, metaText, branch, THUMB_MAX_CHARS, validThumb, makeThumb, parseChatMarkdown, FINISH_CHARS, canFinishFromThinking, finishTurn};'''),
    ("chats-ui.js",
     '''  const plan = H.editAnswer(messages, i, text, tr("hist.edited", "Edited"));''',
     '''  const plan = H.editAnswer(messages, i, text);'''),
]


def main() -> int:
    files = {}
    changed = []
    for name, stock, ours in EDITS:
        path = WEB / name
        text = files.get(name)
        if text is None:
            text = path.read_text(encoding="utf-8")
        if ours in text:
            files[name] = text
            continue
        if stock not in text:
            print(f"没找到 {name} 的原文，终端包可能换过写法，先看一眼 {name} 里 meta 那一段")
            return 1
        files[name] = text.replace(stock, ours, 1)
        if name not in changed:
            changed.append(name)
    if not changed:
        print("已经是改过的版本，不用动")
        return 0
    for name in changed:
        (WEB / name).write_text(files[name], encoding="utf-8")
    print("已改：" + "、".join(changed) + "（消息 meta 改为结构化数据，按当前语言显示）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
