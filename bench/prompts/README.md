# 公开测试题与复测参数

找短题可直接打开[中文武侠](speed/wuxia.txt)或[俄语散文](speed/moscow.txt)。这两道题用来观察同一台机器的速度波动。要和社区方案同题对照，请看[上游题面](#上游题面)。各组单独统计，不把不同任务合成一个分数。

题面为 UTF-8，无 BOM。这里的单题 `.txt` 最后有一个排版用的换行，发送时去掉这一个换行，保留中间的换行、空格和标点。目录文件每行是一轮的输入，不整份发送。`{{...}}` 是待替换的位置。示例命令在仓库根目录执行，使用 Python 3.9 或更新版本。

## 短题与速度波动

| 输入 | 题面出处 |
| --- | --- |
| [中文武侠](speed/wuxia.txt) | [性能开关脚本](../tools/perf-ab/ab.py)与[线程池脚本](../tools/thread-ab/run.py)中的 `PROMPT` 相同。 |
| [俄语散文](speed/moscow.txt) | [社区调参报告](../../measurements/2026-12-31-社区调参与显存槽位验证.md)记载的中文指令，书名是《莫斯科郊外的夜晚》。不要先翻译成俄语。 |

当时测波动的临时脚本已清理，无法再用它逐字核对请求。下面按报告和保留脚本给出复测方式。每次独立发一条 `user` 消息，不拼接上一轮回答。示例只生成请求体，不访问服务：

```python
import json
from pathlib import Path

prompt = Path('bench/prompts/speed/moscow.txt').read_text(encoding='utf-8').removesuffix('\n')
body = {
    'model': 'strata', 'messages': [{'role': 'user', 'content': prompt}],
    'max_tokens': 500, 'temperature': 0, 'stream': True,
    'enable_thinking': False, 'chat_template_kwargs': {'enable_thinking': False},
}
print(json.dumps(body, ensure_ascii=False))
```

将 JSON 发给兼容 OpenAI 的 `POST /v1/chat/completions`。未列出的采样参数不额外指定。先确认内存够用、专家整块加载、引擎预热完成、已接电且功耗上限不低于 100 W。每题取 `engine.log` 中 `generated in … (… tok/s)` 的解码速度，不拿首字等待或整次请求耗时换算。冷启动和题面热身分开记录。

- **抖动复测**：保持在线学习，独立启动三次。每次两题各热身一次，不计分；随后交替发题，各测五次。每题单独汇总 15 次，报告中位数、范围和草稿接受率。
- **调参对照**：通常每个变体重启一次，固定同一份专家表并禁止写回。两题各热身一次，再交替各测五次。例外见[社区调参报告](../../measurements/2026-12-31-社区调参与显存槽位验证.md)。
- **同题不同跑法**：[性能开关](../../measurements/2026-12-22-性能开关对比.md)和[线程池](../../measurements/2026-12-22-线程池与大页.md)也用了武侠题，但上限分别是 500 和 800 token。两者按照各自的实验顺序跑，不套用上面的热身与轮数。

## 上游题面

上游原文不随仓库分发。下载下列两个固定版本的**原始文件**，不要用编辑器另存为其他编码或换行格式。文件放在本地 `bench/tmp/` 下，不需要运行上游代码。

1. Six-Modes 的 [bench_runner.py](https://raw.githubusercontent.com/913688905/Qwen4-8G-32G-Six-Modes/735aba5ca8ec0810f2236a852cad261bee74c686/bench_suite/bench_runner.py)（[查看热身与两道正式题](https://github.com/913688905/Qwen4-8G-32G-Six-Modes/blob/735aba5ca8ec0810f2236a852cad261bee74c686/bench_suite/bench_runner.py#L816-L860)）。
2. OpenAI 的 [HumanEval.jsonl.gz](https://raw.githubusercontent.com/openai/human-eval/b9453e8f1865df0a0057a1383767caa400acfbcf/data/HumanEval.jsonl.gz)，保留压缩格式。

```sh
python bench/tools/extract_prompts.py bench/tmp/bench_runner.py bench/tmp/HumanEval.jsonl.gz
```

[提取脚本](../tools/extract_prompts.py)只用 Python 标准库，先校验来源文件，再写入 `bench/tmp/upstream/`。这些文件按上游字符串原样保存，**不要再删末尾换行**。各发一条独立的用户消息，开启流式，按表传 `reasoning_effort`，不套用短题示例的关闭思考开关。

| 文件 | 用途 | temperature | max_tokens | reasoning_effort |
| --- | --- | ---: | ---: | --- |
| `warmup.txt` | Six-Modes 热身一次，不计分 | 0.1 | 128 | low |
| `code.txt` | Python 异步工具类，一次 | 0.2 | 1600 | low |
| `prose.txt` | 繁体中文奇幻散文，一次 | 0.6 | 1400 | low |
| `humaneval-0.txt` | `HumanEval/0` 的 `prompt` 字段，各档一次 | 0.2 | 2048 | high、xhigh |

这些版本用于定位公开原文，不是当时请求的抓包记录。HumanEval/0 是本机选取的代表题，不能确认 wushi 也用了它；当时没有拿到对方的「新 prompt」或完整请求。详见[上游对照](../../measurements/2026-12-31-社区调参与显存槽位验证.md)。

## 写作与 HTML 生成

以下独立请求都关闭思考，流式输出，`temperature=0.8`、`top_p=0.9`、`repetition_penalty=1.0`。每次启动先发一次[短热身](warmup.txt)，上限 8 token，不计分。写作、前两道动画题、后两道动画题的热身种子分别为 8350、9100、9102。

| 用户消息 | max_tokens | seed | 正式次数（每组） |
| --- | ---: | --- | --- |
| [福贵遇见“我”](writing/fugui.txt) | 1536 | 8351–8365 | 每个种子一次 |
| [鹈鹕骑自行车](html/pelican.txt) | 8192 | 9101 | 一次 |
| [滚筒弹珠](html/marbles.txt) | 8192 | 9102 | 一次 |
| [事件视界](html/horizon.txt) | 12288 | 9103 | 一次 |
| [体素维港](html/harbour.txt) | 12288 | 9104 | 一次 |

[写作盲测](../../measurements/2027-01-01-PLE大表与中文写作盲测.md)比较了两套推理配置，也在另一批请求中只换了 PLE 文件。两批的组别和盲评办法不同。种子相同不保证输出逐字一致。

[浏览器自纠错](../../measurements/2027-01-01-四题HTML生成与工具自纠错.md)是另一阶段。用自己的首轮输出和浏览器实测填入[消息及工具模板](html/review.json)，不要把模板本身当单条提示词。仍用对应题目的种子和采样参数，改为非流式；视觉预热使用纯绿图（224 × 224，`#11c711`）和「图片是什么颜色？只答颜色。」，上限 20 token，种子 9100。

1. `inspect`：`task` 不含末尾换行，`viewport` 为 `[900, 600]` 或 `[960, 540]`，`html` 是只剥除 Markdown 围栏的首轮代码。强制调用 `inspect_browser`，上限 420 token。
2. 保留模型的工具调用，追加 `tool` 消息返回本题检测数据。`rewrite.user` 依次为文字、两张浏览器截图和末尾文字；图片用 `image_url` 消息块传入。整体改稿一次，上限 12,288 token。
3. 仅对报告所述的失败稿另开 `patch` 请求。`html` 为当前稿，`report` 为实测 JSON，`feedback` 首次为空，补丁匹配失败时填入反馈，`image2` 为末帧。强制调用 `patch_and_test`，每次上限 1,600 token，最多三次。模板提供工具定义，不含工具实现、生成代码或截图。

## 长上下文

- [100K 问答模板](genji/template.txt)：用自备原文的前 851 个完整行替换 `{{source}}`，保留原换行。推荐用[切片脚本](../tools/longctx/build_genji_100k.py)核对[源文件和题面哈希](../../measurements/2026-12-31-源氏物语100K复测.md)。生成的文件保留原书的 CRLF，[发送脚本](../tools/longctx/run_longctx.py)的 `read_text()` 会把它们读成 LF。文件哈希不等于请求正文哈希。两种配置各一次，温度 0，关闭思考，流式，上限 64 token，单独统计预填时间；没有另列题面热身次数。
- [五档同题解码](../../measurements/2026-12-31-8K到131K同题解码对照.md)：每次独立发[三条消息](depth/messages.json)。`{{source}}` 分别使用原书开头 11,022、27,943、92,723、140,421、182,047 个 Unicode 字符，按 `read_bytes().decode('utf-8-sig')` 读取，**不转换换行**。`{{task}}` 使用下列完整第三条消息，不再加题号或前缀。

[01](depth/01.txt) · [02](depth/02.txt) · [03](depth/03.txt) · [04](depth/04.txt) · [05](depth/05.txt) · [06](depth/06.txt) · [07](depth/07.txt) · [08](depth/08.txt) · [09](depth/09.txt) · [10](depth/10.txt)

前五题按上下文从短到长，每档按题号顺序跑完再换档；后五题从长到短。共 50 次，不追加每档热身题。用写作组的采样参数，流式，上限 256 token，种子 `7300 + 题号`。取引擎解码速度，另核对流式计时。

## 连载

每轮保留本组完整对话历史。关闭思考、流式，`temperature=0.8`、`top_p=0.9`。这些实验没有单列额外热身题，首章是实际生成的历史，不是热身。各组按轮看解码速度，重复率的分母见各自报告。

- [原始长篇连载](../../measurements/2026-12-31-只发续写的131K连载实测.md)：先发[首轮要求](serial/first.txt)，以后每次只发[续写](serial/continue.txt)。未显式设种子和重复惩罚。每轮上限取 `min(2048, 131072 - 上轮总 token - 64)`，上轮总量达到 130,400 或剩余预算不足 256 时停止，最多 200 轮。
- [《水浒传》对照](../../measurements/2026-12-31-只发续写的131K连载实测.md)：[首轮](serial/shuihu-first.txt)已含第一回标题。第二轮起，一组只发「续写」，另一组逐行取[古典小说回目](serial/shuihu-titles.txt)的第 2–120 行，不含原著正文。
- [原创目录对照](../../measurements/2026-12-31-原创仙侠目录导演法对照.md)：[首轮](serial/xiuren-first.txt)已含第一章标题。第二轮起，三组分别发「续写」、[目录](serial/xiuren-titles.txt)当行第一个空格前的章号、当行全文。

后两项各自共用一次首章输出，再分组独立续写至第 120 轮。每轮上限 1,536 token，`repetition_penalty=1.0`，种子 `5000 + 轮次`，从 1 开始计数。统计重复时首章只作为比对历史。
