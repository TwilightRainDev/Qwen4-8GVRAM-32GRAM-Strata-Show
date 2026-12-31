"""把「工具轮数到上限」时塞给模型的那段话换掉，终端包升级后重跑一次。

    python tools/patches/serve-round-limit.py

原来的话术是“不再给工具，用已有结果回答”。这个版本改成：不许再假装调工具，直接把结论说给用户，
或者问用户要不要继续用工具。改的是 bench/strata-terminal/serve/server.py，属于引擎自带的文件，
所以每次升级终端包之后要重新跑这一下。
"""
import pathlib
import sys

TARGET = pathlib.Path(__file__).resolve().parents[2] / "bench/strata-terminal/serve/server.py"
STOCK = '''f"The tool-use limit of {max_rounds} rounds has been reached. No tools are available for this final "
                "reply. Answer the user's original request in their language using the results already obtained. "
                "Explain any gaps in the available evidence. Do not request or emit further tool calls."'''
OURS = '''f"工具轮数已经用掉 {max_rounds} 轮的上限，这一轮不再提供工具。不要假装还能调用，也不要把工具调用写进正文。"
                "按已经拿到的结果回答；如果确实还要继续动手，就直接问用户要不要继续使用工具。"
                " (No more tools this turn: answer from what you have, or ask the user whether to keep using them.)"'''


def main() -> int:
    text = TARGET.read_text(encoding="utf-8")
    if OURS in text:
        print("已经是改过的版本，不用动")
        return 0
    if STOCK not in text:
        print("没找到原文，终端包可能换过写法，先看一眼 serve/server.py 里 max_rounds 那段")
        return 1
    TARGET.write_text(text.replace(STOCK, OURS), encoding="utf-8")
    print("已改：工具轮数上限时的话术")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
