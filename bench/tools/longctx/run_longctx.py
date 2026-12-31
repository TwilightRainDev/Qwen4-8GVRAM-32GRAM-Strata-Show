#!/usr/bin/env python3
"""向正在运行的本机 Strata 服务发一条长上下文请求，并记录引擎日志里的预填充/解码数字。

用法（在模型目录下，服务已按 target config 启动并 loaded=true）：
  python bench/tools/longctx/run_longctx.py --label current \
      --prompt bench/tmp/genji-100k/prompt.txt --out bench/tmp/longctx/current.json
可用 STRATA_URL / STRATA_LOG 覆盖默认地址和日志路径。
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[3]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--label", default="run")
    ap.add_argument("--prompt", default=str(ROOT / "bench/tmp/genji-100k/prompt.txt"))
    ap.add_argument("--out", default="")
    ap.add_argument("--max-tokens", type=int, default=64)
    args = ap.parse_args()

    url = os.environ.get("STRATA_URL", "http://127.0.0.1:18210/v1/chat/completions")
    log = pathlib.Path(os.environ.get("STRATA_LOG", str(ROOT / "logs/engine.log")))
    prompt = pathlib.Path(args.prompt).read_text(encoding="utf-8")
    body = {
        "model": "strata",
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": args.max_tokens,
        "temperature": 0,
        "enable_thinking": False,
        "chat_template_kwargs": {"enable_thinking": False},
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    sz = log.stat().st_size
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    ttft = None
    chunks: list[str] = []
    usage = None
    finish = None
    with opener.open(req, timeout=1800) as r:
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
            if j.get("usage"):
                usage = j["usage"]
            for ch in j.get("choices") or []:
                if ch.get("finish_reason"):
                    finish = ch["finish_reason"]
                c = (ch.get("delta") or {}).get("content")
                if c:
                    if ttft is None:
                        ttft = time.perf_counter() - t0
                    chunks.append(c)
    wall = time.perf_counter() - t0
    time.sleep(0.7)
    with log.open("rb") as f:
        f.seek(sz)
        block = f.read().decode("utf-8", "replace")
    keys = ("prompt ", "generated in", "decode expert cache", "KV streaming", "suffix drafts",
            "conversation cache", "expert profile saved", "engine started:")
    interesting = [l for l in block.splitlines() if any(k in l for k in keys)]
    result = {
        "label": args.label,
        "wall_s": round(wall, 3),
        "ttft_s": round(ttft, 3) if ttft is not None else None,
        "answer": "".join(chunks),
        "finish_reason": finish,
        "usage": usage,
        "log_block_interesting": interesting,
    }
    out = pathlib.Path(args.out or (ROOT / f"bench/tmp/longctx/result-{args.label}.json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in ("label", "wall_s", "ttft_s", "answer", "finish_reason", "usage")}, ensure_ascii=False, indent=2))
    for l in interesting:
        print(l)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
