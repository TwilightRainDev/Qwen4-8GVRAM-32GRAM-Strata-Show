"""让「工具调用被写进正文」这一种失败能被引擎自己兜住，终端包升级后重跑一次。

    python tools/patches/serve-tool-markup-qwen4.py

引擎本来就有这个功能：一轮回答结束时如果结尾是一段读不成调用的工具调用标记（名字没声明、写法不对、
被截断），它会把这段收起来、补一句提示、让模型再写一次，只在极少情况下才把这堆字直接丢给用户。
判断那段代码在 serve/server.py 里，条件是：

    self.family is None and issubclass(self.parser_cls, OutputParser)

Qwen4-35B-A3B 报的 family 是 "qwen4"，于是这段逻辑整个没挂上，模型一旦把调用写进正文，
那一轮就静默地结束了。

这个补丁只把 family 的判断放宽成 (None, "qwen4")。Qwen4 用的就是 OutputParser，重试时补的那句提示
本来就是 Qwen 的对话格式（<|im_start|>user ...），所以这段代码对它本来是通的，只是被这个条件挡住。

改的是 bench/strata-terminal/serve/server.py，属于引擎自带的文件，**每次升级终端包之后要重新跑一遍这个脚本**。
验过：跑完重启，正常工具调用不受影响；故意让模型把调用写进正文，引擎会重写一次并回一句正常的话。
"""
import pathlib

TARGET = pathlib.Path(__file__).resolve().parents[2] / "bench/strata-terminal/serve/server.py"
STOCK = '''        hold = ToolMarkupHold(bool(self.tool_markup_retry and declared and self.family is None
                                   and issubclass(self.parser_cls, OutputParser)))'''
OURS = '''        hold = ToolMarkupHold(bool(self.tool_markup_retry and declared and self.family in (None, "qwen4")
                                   and issubclass(self.parser_cls, OutputParser)))'''


def main() -> int:
    text = TARGET.read_text(encoding="utf-8")
    if OURS in text:
        print("已经是改过的版本，不用动")
        return 0
    if STOCK not in text:
        print("没找到原文，终端包可能换过写法，先看一眼 serve/server.py 里 ToolMarkupHold 那一段")
        return 1
    TARGET.write_text(text.replace(STOCK, OURS), encoding="utf-8")
    print("已改：qwen4 也走「工具调用写进正文就重写一次」这条兜底")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
