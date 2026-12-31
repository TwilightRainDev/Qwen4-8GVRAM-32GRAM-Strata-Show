"""长上下文单题测试：从 STRATA_PROMPT_FILE（默认 bench/tmp/genji-100k/prompt.txt）读入题面。

用法：在模型目录运行，或在环境变量里指定 STRATA_LOG / STRATA_URL / STRATA_PROMPT_FILE。
"""
import json, os, re, sys, time, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
LOG = os.environ.get("STRATA_LOG", str(ROOT / "logs/engine.log"))
PROMPT_FILE = os.environ.get("STRATA_PROMPT_FILE", str(ROOT / "bench/tmp/genji-100k/prompt.txt"))
URL = os.environ.get("STRATA_URL", "http://127.0.0.1:18210/v1/chat/completions")
PROMPT = Path(PROMPT_FILE).read_text(encoding="utf-8").strip()
label = sys.argv[1] if len(sys.argv) > 1 else "run"


def call(messages, max_tokens, tag):
    sz = os.path.getsize(LOG)
    body = json.dumps({"model": "strata", "messages": messages, "max_tokens": max_tokens,
                       "temperature": 0, "enable_thinking": False,
                       "chat_template_kwargs": {"enable_thinking": False}, "stream": True}).encode()
    req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
    t0 = time.perf_counter(); ttft = None; out = []
    with urllib.request.urlopen(req, timeout=1800) as r:
        for raw in r:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                j = json.loads(data)
            except Exception:
                continue
            ch = j.get("choices", [{}])[0].get("delta", {}).get("content")
            if ch:
                if ttft is None:
                    ttft = time.perf_counter() - t0
                out.append(ch)
    dt = time.perf_counter() - t0
    time.sleep(0.4)
    with open(LOG, "rb") as f:
        f.seek(sz); block = f.read().decode("utf-8", "replace")
    lines = block.splitlines()
    gen = next((l for l in lines if "generated in" in l), "")
    hits = [l for l in lines if "expert cache hit rate" in l]
    kvl = [l for l in lines if "KV streaming" in l]
    text = "".join(out)
    print(f"### [{label}] {tag} wall={dt:.2f}s ttft={ttft if ttft is not None else -1:.2f}s max_tokens={max_tokens}")
    print("ANSWER:", repr(text[:400]))
    print("GEN:", gen[-200:])
    if hits: print("HIT:", hits[-1][:220])
    for l in kvl[-2:]: print("KV:", l[:200])
    sys.stdout.flush()
    return text


# 1) 原题：答对细节 + 预填充耗时
a1 = call([{"role": "user", "content": PROMPT}], 64, "original")
# 2) 续问，让它在长上下文下写长一点，测长上下文 decode
call([{"role": "user", "content": PROMPT}, {"role": "assistant", "content": a1},
      {"role": "user", "content": "请用大约200字说明你是怎么从文中找到答案的，并引用原文里的关键句。"}], 300, "followup-1")
call([{"role": "user", "content": PROMPT}, {"role": "assistant", "content": a1},
      {"role": "user", "content": "再详细一点，用大约200字说说相关出处。不要重复上一个回答的原文。"}], 300, "followup-2")
