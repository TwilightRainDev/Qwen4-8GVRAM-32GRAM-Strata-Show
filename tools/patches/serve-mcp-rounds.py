"""让请求自己带一个「工具轮数上限」，终端包升级后重跑一次。

    python tools/patches/serve-mcp-rounds.py

引擎原来只认配置里的 mcp.max_rounds，到点就给模型塞一句「轮数用完了」。
页面这边想要的是：危险模式开着的时候不设上限（它自己一轮轮做下去，人不看着也不该被 20 轮卡住），
关着的时候照旧 20 轮。请求里带 "strata_mcp_rounds": N 就能覆盖，0 表示不设上限。

改的是 bench/strata-terminal/serve/server.py，属于引擎自带的文件，**每次升级终端包之后要重新跑一遍这个脚本**。
"""
import pathlib

TARGET = pathlib.Path(__file__).resolve().parents[2] / "bench/strata-terminal/serve/server.py"
STOCK = '''    max_rounds = int(hub.settings["max_rounds"])
    total, rounds, done = 0, 0, None'''
OURS = '''    max_rounds = int(hub.settings["max_rounds"])
    _asked = sampling.get("strata_mcp_rounds") if isinstance(sampling, dict) else None   # 0 = 不设上限
    if isinstance(_asked, int) and not isinstance(_asked, bool) and _asked >= 0:
        max_rounds = _asked or 10 ** 9
    total, rounds, done = 0, 0, None'''


def main() -> int:
    text = TARGET.read_text(encoding="utf-8")
    if OURS in text:
        print("已经是改过的版本，不用动")
        return 0
    if STOCK not in text:
        print("没找到原文，终端包可能换过写法，先看一眼 serve/server.py 里 run_with_mcp 的开头")
        return 1
    TARGET.write_text(text.replace(STOCK, OURS), encoding="utf-8")
    print("已改：请求可以带 strata_mcp_rounds 覆盖工具轮数上限（0 = 不设上限）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
