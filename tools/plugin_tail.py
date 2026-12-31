"""按网页会话里的回答位置重建插件说明。历史编号只控制提示文字，不授予调用权限。"""
import hashlib
import json
from collections import defaultdict

import plugin_gate


def plan(hub, template, req, messages, own, opt_in):
    tail = req.get('strata_plugin_tail') is True
    raw = req.get('messages')
    if not isinstance(raw, list) or len(raw) != len(messages):
        raw = [{}] * len(messages)
    # 没有待还原的说明且未请求工具时，不等插件启动，也不读工具清单。
    if not opt_in and not (tail and any(m.get('strata_plugins') for m in raw)):
        return messages, [], [] if tail else None
    hub.wait(10)
    routes = hub.routes()
    catalog = defaultdict(list)
    for tool in hub.template_tools(exclude=own):
        route = routes.get(tool['name'])
        if route:
            catalog[route[0].name].append(tool)
    state = plugin_gate.load()
    active = [k for k in catalog if k not in state['off']] if opt_in and not state['all_off'] else []
    allowed = [t for k in active for t in catalog[k]]
    if not tail:
        return messages, allowed, None

    # 旧记录不带说明正文。签名不同就跳过旧位置，在下次启用时补发新说明。
    stamps = {k: k + ':' + hashlib.sha256(json.dumps(v, ensure_ascii=False).encode()).hexdigest()[:16]
              for k, v in catalog.items()}
    by_stamp = {stamp: k for k, stamp in stamps.items()}
    out = []
    seen = set()
    previous = set()
    render = None

    def transition(ids):
        nonlocal render, previous
        current = set(ids)
        if current == previous:
            return
        notes, fresh = [], []
        removed, added = previous - current, current - previous
        for k in catalog:
            name = f'{plugin_gate.name_of(k)}（{k}）'
            if k in removed:
                notes.append(f'用户已禁用插件「{name}」，禁止调用它的工具，直到用户重新开启。')
            elif k in added:
                if k in seen:
                    notes.append(f'用户已重新开启插件「{name}」，可按前文的工具说明调用。')
                else:
                    notes.append(f'用户已开启插件「{plugin_gate.name_of(k)}」。')
                    fresh.extend(catalog[k])
        if fresh:
            if render is None:
                render = template.template.make_module(dict(messages=[], tools=None, enable_thinking=False,
                                                            add_generation_prompt=False)).render_tools
            notes.append(render(fresh))
        # 保持已完成的轮次不动；让模型最后看到本轮问题，而不是工具清单。
        at = len(out) - 1 if out and out[-1]['role'] == 'user' else len(out)
        out.insert(at, {'role': 'system', 'content': '\n'.join(notes)})
        seen.update(current)
        previous = current

    # 同一轮可能有多次工具调用。页面只给这一轮的第一条 assistant 附带编号。
    for msg, source in zip(messages, raw):
        ids = source.get('strata_plugins')
        if msg['role'] == 'assistant' and isinstance(ids, list):
            transition(by_stamp[t] for t in ids if isinstance(t, str) and t in by_stamp)
        out.append(msg)
    transition(active)
    return out, allowed, [stamps[k] for k in active]


def call(hub, name, arguments, cancel):
    """生成期间开关可能改变。仅在分发时复核；各插件自己的 guard 仍保留。"""
    route = hub.routes().get(name)
    if route and plugin_gate.is_on(route[0].name):
        return hub.call(name, arguments, cancel)
    text = '插件已禁用或不可用，本次未执行。不要重试。'
    return dict(ok=False, blocked=True, text=text, chars=len(text), truncated=False, ms=0)
