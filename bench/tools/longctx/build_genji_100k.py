#!/usr/bin/env python3
"""从本地《源氏物语》文本确定性构造约 98.6K token 的长上下文题面。

只输出本地临时文件（默认 bench/tmp/genji-100k/），不把原文或 token 序列写进仓库。
复现口径：从正文开头（BOM 之后，字符偏移 0）起，按原文件完整行顺序截取；
加入固定说明与问题后不超过 --limit 个 token，取满足条件的最大完整行数。

运行示例（模型目录下）：
  bench/venv-win/Scripts/python.exe -B -X utf8 bench/tools/longctx/build_genji_100k.py \
      --source <本地文本路径>/源氏物语.txt --out bench/tmp/genji-100k
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import sys

DEFAULT_HEADER = "以下是中国古典小说《源氏物语》的节选。请通读后回答最后的问题。\n\n"
DEFAULT_QUESTION = (
    "\n\n以上是节选。问题：在节选中，源氏公子命惟光制作、于第三日深夜送到西殿的饼叫什么名字？"
    "只回答答案本身，不要解释，不要重复问题。"
)


def load_tokenizer(model_root: pathlib.Path):
    tools = model_root / "bench/strata-terminal/tools"
    if not (tools / "strata_tokenizer.py").is_file():
        raise SystemExit(f"找不到分词器参考实现：{tools / 'strata_tokenizer.py'}；请先把上游终端包放到 bench/strata-terminal/")
    sys.path.insert(0, str(tools))
    import strata_tokenizer as ST  # type: ignore

    base = model_root / "pack/tokenizer"
    vocab = json.loads((base / "vocab.json").read_text(encoding="utf-8"))
    inv = [None] * len(vocab)
    for tok, i in vocab.items():
        inv[i] = tok
    merges = (base / "merges.txt").read_text(encoding="utf-8").splitlines()
    types = json.loads((base / "token_type.json").read_text(encoding="utf-8"))
    cfg = json.loads((base / "tokenizer.json").read_text(encoding="utf-8"))
    return ST.Tokenizer(inv, merges, types, cfg.get("pre", "qwen35"), cfg.get("special_ids") or {})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", required=True, help="本地 UTF-8 文本路径（本仓库不提供该文本）")
    ap.add_argument("--out", default="bench/tmp/genji-100k", help="输出目录（本地临时目录）")
    ap.add_argument("--model-root", default=str(pathlib.Path(__file__).resolve().parents[3]), help="模型目录（含 pack/tokenizer 与 bench/strata-terminal）")
    ap.add_argument("--limit", type=int, default=98650, help="题面总 token 上限")
    ap.add_argument("--header", default=DEFAULT_HEADER)
    ap.add_argument("--question", default=DEFAULT_QUESTION)
    args = ap.parse_args()

    tk = load_tokenizer(pathlib.Path(args.model_root))
    raw = pathlib.Path(args.source).read_bytes()
    has_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    lines = text.splitlines(keepends=True)
    head, q = args.header, args.question

    lo, hi = 1, len(lines)
    best, bestn, bestprompt = 0, 0, ""
    while lo <= hi:
        mid = (lo + hi) // 2
        prefix = "".join(lines[:mid])
        prompt = head + prefix + q
        n = len(tk.encode(prompt))
        if n <= args.limit:
            best, bestn, bestprompt = mid, n, prompt
            lo = mid + 1
        else:
            hi = mid - 1
    if best == 0:
        raise SystemExit("--limit 太小，连一行正文都放不下")

    prefix = "".join(lines[:best])
    source_slice = bestprompt[len(head):-len(q)]
    assert source_slice == prefix
    raw_prefix_bytes = len(prefix.encode("utf-8"))
    start_byte = 3 if has_bom else 0
    out = pathlib.Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "prompt.txt").write_text(bestprompt, encoding="utf-8", newline="")
    meta = {
        "title": "源氏物语（节选）",
        "source_file_bytes": len(raw),
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_encoding": "UTF-8 with BOM" if has_bom else "UTF-8",
        "source_chars_bom_stripped": len(text),
        "source_lines": len(lines),
        "slice_rule": f"从正文开头（BOM 之后，字符偏移 0）起，按原文件完整行顺序截取；加入说明与问题后不超过 {args.limit} 个 token，取满足条件的最大完整行数",
        "slice_start_char_bom_stripped": 0,
        "slice_start_byte_raw": start_byte,
        "slice_end_char_bom_stripped": len(prefix),
        "slice_end_byte_raw": start_byte + raw_prefix_bytes,
        "slice_chars": len(prefix),
        "slice_utf8_bytes": raw_prefix_bytes,
        "slice_sha256": hashlib.sha256(prefix.encode("utf-8")).hexdigest(),
        "line_start": 1,
        "line_end": best,
        "source_slice_tokens": len(tk.encode(prefix)),
        "header_tokens": len(tk.encode(head)),
        "question_tokens": len(tk.encode(q)),
        "prompt_tokens_tokenizer": bestn,
        "tokenizer": "pack/tokenizer (Qwen4 qwen35/qwen4 BPE): tokenizer.json/vocab.json/merges.txt/token_type.json",
        "prompt_header": head,
        "question": q.strip(),
        "first_excerpt": prefix[:80],
        "last_excerpt": prefix[-120:],
    }
    (out / "prompt-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: meta[k] for k in (
        "source_sha256", "slice_sha256", "line_start", "line_end", "slice_end_char_bom_stripped",
        "slice_end_byte_raw", "source_slice_tokens", "prompt_tokens_tokenizer")}, ensure_ascii=False, indent=2))
    print(f"wrote {out / 'prompt.txt'} ({meta['prompt_tokens_tokenizer']} tokens)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
