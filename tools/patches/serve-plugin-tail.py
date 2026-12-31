"""升级后重跑：网页随回答记录插件编号，服务端只在开关变化处追加说明。"""
import argparse
from pathlib import Path

SERVE = Path(__file__).resolve().parents[2] / 'bench/strata-terminal/serve'
EDITS = {
    'server.py': [
        ('from serve import appendlog  # noqa: E402', '''from serve import appendlog  # noqa: E402
sys.path.append(str(ROOT.parents[1] / "tools"))
import plugin_tail'''),
        ('        parser = self.parser_cls(thinking=thinking, tools=with_history_tools(tools, sampling), stream_tools=True,',
         '        parser_tools = tools if (sampling or {}).get("strata_plugin_tail") is True else with_history_tools(tools, sampling)\n'
         '        parser = self.parser_cls(thinking=thinking, tools=parser_tools, stream_tools=True,'),
        ('        declared = [t.get("name") for t in with_history_tools(tools, sampling) or []',
         '        declared = [t.get("name") for t in parser_tools or []'),
        ('parser = self.parser_cls(thinking=False, tools=with_history_tools(tools, sampling),',
         'parser = self.parser_cls(thinking=False, tools=parser_tools,'),
        ('''            if use_mcp:
                if not self._own_page("MCP tools can be used"):   # tools run with the user's rights on this PC
                    return
                svc.mcp.wait(10)                                  # servers still starting (only right after start)
                extra = svc.mcp.template_tools(exclude=own)       # the request's own tools win a name clash
                use_mcp = bool(extra)
                tools = (tools or []) + extra or None''',
         '''            snapshot = None
            client_tools = tools
            if use_mcp or (req.get("strata_plugin_tail") is True and svc.mcp is not None):
                if not self._own_page("MCP tools can be used"):
                    return
                messages, extra, snapshot = plugin_tail.plan(
                    svc.mcp, svc.template, req, messages, own,
                    use_mcp and tool_choice_of(req.get("tool_choice"))[0] != "none")
                use_mcp = bool(extra)
                tools = (tools or []) + extra or None'''),
        ('''            ids, thinking, max_new = svc.prepare(messages, tools, kw, max_new, force=force, req=req, cancel=cancel)
            _debug_req("openai", req, messages, tools, max_new, thinking, len(ids))''',
         '''            # Tool parsing needs the active schemas; the template header only needs client tools.
            header = client_tools if snapshot is not None else tools
            ids, thinking, max_new = svc.prepare(messages, header, kw, max_new, force=force, req=req, cancel=cancel)
            _debug_req("openai", req, messages, tools, max_new, thinking, len(ids))'''),
        ('''            split_usage = isinstance(stream_options, dict) and bool(stream_options.get("include_usage"))
            try:
                for c in chunks:''',
         '''            split_usage = isinstance(stream_options, dict) and bool(stream_options.get("include_usage"))
            try:
                if snapshot is not None:
                    self.wfile.write(b"data: " + json.dumps({"strata_plugins": snapshot}).encode() + b"\\n\\n")
                    self.wfile.flush()
                for c in chunks:'''),
        ('                    box["r"] = hub.call(c.name, c.arguments, cancel)',
         '                    box["r"] = plugin_tail.call(hub, c.name, c.arguments, cancel)'),
        ('        results = []\n        for c in calls:', '        blocked = False\n        results = []\n        for c in calls:'),
        ('            r = box["r"]\n            print(f"[strata] tool ',
         '            r = box["r"]\n            blocked = blocked or r.get("blocked", False)\n            print(f"[strata] tool '),
        ('        if rounds >= max_rounds:\n            finalizing = True',
         '''        if blocked:
            finalizing = True
            tools = None
            messages.append({"role": "system", "content": "插件已禁用或不可用。停止调用，根据已有结果回答。"})
        elif rounds >= max_rounds:
            finalizing = True'''),
        ('            ids, thinking, max_new = svc.prepare(messages, tools, kw, max_req, cancel=cancel)',
         '''            header = tools
            if sampling.get("strata_plugin_tail") is True:
                header = [t for t in tools or [] if t["name"] not in mcp_names] or None
            ids, thinking, max_new = svc.prepare(messages, header, kw, max_req, cancel=cancel)'''),
    ],
    'web/app.js': [
        ('      out.push(...assistantMessages(m));', '''      const turn = assistantMessages(m);
      if (turn.length && Array.isArray(m.pluginIds)) turn[0].strata_plugins = m.pluginIds;
      out.push(...turn);'''),
        ('  if (settings.mcp !== false && mcpInfo.tools > 0) body.strata_mcp = true;',
         '''  body.strata_plugin_tail = true;
  if (settings.mcp !== false && mcpInfo.tools > 0) body.strata_mcp = true;'''),
        ('        if (j.usage) usage = j.usage;\n        if (j.strata_mcp) {',
         '''        if (j.usage) usage = j.usage;
        if (Array.isArray(j.strata_plugins)) m.pluginIds = j.strata_plugins;
        if (j.strata_mcp) {'''),
    ],
    'web/chats-ui.js': [
        ('  const plan = H.editAnswer(messages, i, text);\n  if (!plan) return false;',
         '''  const plan = H.editAnswer(messages, i, text);
  if (!plan) return false;
  if (Array.isArray(messages[i].pluginIds)) plan.keep[i].pluginIds = messages[i].pluginIds;'''),
    ],
}


def transform(data, edits, undo=False):
    nl = b'\r\n' if b'\r\n' in data else b'\n'
    for before, after in edits:
        old, new = (s.encode().replace(b'\n', nl) for s in (before, after))
        if data.count(new) == 1:
            if undo:
                data = data.replace(new, old, 1)
        elif data.count(old) == 1:
            if not undo:
                data = data.replace(old, new, 1)
        else:
            raise ValueError(f'终端包版本不匹配：{before[:70]}')
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--undo', action='store_true')
    args = parser.parse_args()
    pending = {}
    for name, edits in EDITS.items():
        path = SERVE / name
        raw = path.read_bytes()
        output = transform(raw, edits, args.undo)
        if path.suffix == '.py':
            compile(output, str(path), 'exec')
        if output != raw:
            pending[path] = (raw, output)
    for path, (raw, output) in pending.items():
        if path.read_bytes() != raw:
            raise RuntimeError(f'{path} 已变动，停止写入')
        path.write_bytes(output)
        print(path)


if __name__ == '__main__':
    main()
