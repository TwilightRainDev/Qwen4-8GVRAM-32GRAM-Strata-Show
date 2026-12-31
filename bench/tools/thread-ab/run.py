#!/usr/bin/env python3
"""同一提示词跑 N 轮，从 engine.log 里抓速度、草稿接受和 PCIe 池测量。用法: run.py [N] [标签]"""
import json, os, re, sys, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LOG = os.environ.get("STRATA_LOG", str(ROOT / "logs/engine.log"))
URL = os.environ.get("STRATA_URL", "http://127.0.0.1:18210/v1/chat/completions")
PROMPT = ("写一段武侠小说：深秋雨夜，两位刀客在荒废的山神庙中相遇，三言两语后拔刀对决。"
          "要有环境氛围、人物神态和招式描写，语言凝练、有画面感，约600字。")

n = int(sys.argv[1]) if len(sys.argv) > 1 else 5
label = sys.argv[2] if len(sys.argv) > 2 else ""

speeds = []
for i in range(n):
    sz = os.path.getsize(LOG)
    body = json.dumps({"model": "strata", "messages": [{"role": "user", "content": PROMPT}],
                       "max_tokens": 800, "temperature": 0, "enable_thinking": False,
                       "chat_template_kwargs": {"enable_thinking": False}, "stream": True}).encode()
    req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=900) as r:
        for raw in r:
            if b"[DONE]" in raw:
                break
    dt = time.perf_counter() - t0
    time.sleep(0.3)
    with open(LOG, "rb") as f:
        f.seek(sz)
        block = f.read().decode("utf-8", "replace")
    gen = next((l for l in block.splitlines() if "generated in" in l), "")
    hit = next((l for l in reversed(block.splitlines()) if "expert cache hit rate" in l), "")
    m = re.search(r"(\d+) generated in (\d+) ms \(([\d.]+) tok/s\), drafts accepted (\d+) of (\d+)", gen)
    sp = float(m.group(3)) if m else 0.0
    if m:
        speeds.append(sp)
        print(f"{label} run{i+1}: wall={dt:.2f}s gen={m.group(1)} {sp:.1f} tok/s acc={m.group(4)}/{m.group(5)} "
              f"| {hit.split('more read')[0].split('lookups);')[1].strip() if 'lookups);' in hit else ''}"
              f"miss={hit.split('(')[1].split(' of all')[0] if '(' in hit else ''}%")
    else:
        print(f"{label} run{i+1}: wall={dt:.2f}s NO LOG LINE: {gen[:120]}")
if speeds:
    s = sorted(speeds)
    print(f"{label} median={s[len(s)//2]:.1f} tok/s  min={s[0]:.1f} max={s[-1]:.1f} n={len(s)}")
