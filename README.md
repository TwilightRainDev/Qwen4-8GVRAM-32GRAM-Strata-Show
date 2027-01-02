# 在 8GB 显存笔记本上跑 Qwen4-35B-A3B：Strata 实测与复现笔记

我在一台 **RTX 5060 Laptop（8GB 显存）+ 32GB 内存** 的 Windows 11 笔记本上，用 Strata 运行 `Qwen4-35B-A3B (UD-IQ4_XS)`。这里收录日常配置、启动脚本、补丁和测量记录，不分发模型权重、引擎、上游终端包或测试用的小说正文。

**[查阅测量报告](#测量报告索引) · [测试题原文与复测参数](bench/prompts/README.md)**

各篇报告回答的问题不同。引用时请附上对应报告和测试条件，不要把某一道题的成绩当成整机的综合表现。

## 日常配置

Strata `0.1.79-cuda13` + `Qwen4-35B-A3B UD-IQ4_XS` + DFlash2 Q4_0 草稿层（`--spec 6 --draft-conf 0.35 --draft-tap block-input`）+ INT8 KV + `--max-context 131072` + `--kv-resident 20480` + `--pool-workers 6` + `--vram-reserve-mib 256` + `--conversation-cache-mib 1536` + 在线专家热度学习。

### 硬件与软件环境

下表是这台笔记本的一份环境记录。不同日期的驱动、引擎和运行配置以各篇报告为准。

| 项目 | 配置详情 |
| --- | --- |
| 硬件平台 | RTX 5060 Laptop 8GB (8151 MiB)、Intel Ultra 9 275HX (24C24T)、32GB 内存、LENOVO 83F4 |
| 系统与驱动 | Windows 11；NVIDIA 驱动 615.56 / CUDA 13.4；WSL2 Ubuntu |
| 显示输出 | 混合模式（Intel 核显输出 2560×1600 240Hz，独显 `display_active=Disabled`） |
| 模型权重 | Unsloth `Qwen4-35B-A3B-abliterated-UD-IQ4_XS`（双分片约 30GB；本地留存第二分片、`trunk40.gguf`、`pack/`、`mmproj-BF16.gguf`） |
| n-gram 表 (PLE) | 第二分片中的 `per_layer_token_embd.weight`（160,003,584 × 128）为 **IQ4_NL (4-bit)**，11.5GB；未下载上游约 21.8GB 的 Q8_0 表 |
| 推理引擎 | Strata `0.1.79-cuda13`（`strata-q4-lite`，build `bda530469671+cuda13.0`） |
| 终端包 | `strata-terminal 0.1.77`（commit `c6957016d3345de2c4e1c8121cbf5f11dc6e0250`） |
| 草稿层 | DFlash2 pack `qwen4-35b-a3b-dflash2.q4_0-selq4.pack` + `draft_vocab.bin`（放在模型同级 `dflash2/`） |

## 仓库目录结构

```text
.
├── README.md
├── LICENSE                     # MIT（仅覆盖本仓库自研代码与文档）
├── .gitignore
├── serve-config.template.json  # 脱敏配置模板（使用 ${ROOT}/${STRATA_HOME}/${WSL_*} 占位）
├── launcher/                   # Windows 启停脚本、隐藏窗口与 venv 安装脚本
├── tools/                      # 转发层、五个 MCP 服务、网页插件、配置渲染及补丁
│   └── patches/                # 终端包升级后可能需要重跑的幂等补丁
├── bench/tools/
│   ├── json-bench/             # JSON 结构与工具调用基准
│   ├── kv-ab/                  # 长上下文 KV 测试脚本（从环境变量读取题面）
│   ├── perf-ab/                # 性能开关对比脚本
│   ├── thread-ab/              # 线程池/大页反复测速脚本
│   ├── longctx/                # 长上下文测试脚本
│   ├── test_adaptive_idle.py   # 自适应空闲/读图回收离线测试
│   └── test_plugin_tail.py     # 插件按需追加与权限门离线测试
├── docs/                       # DFlash2 草稿层、引擎升级操作手册
└── measurements/               # 按日期整理的中文实测记录

```

## 安装与启动

下面假设你采用和我一样的目录结构：Strata 根目录 `<Strata>` 下放 `engine/0.1.79-cuda13/` 和 `models/`；模型目录为 `<Strata>/models/Qwen4-35B-A3B-UD-IQ4XS/`，草稿包放在 `<Strata>/models/dflash2/`。把本仓库内容丢进模型目录，里面的相对路径就能直接跑通。

### 第一步：准备模型、引擎与终端包

1. 从上游获取 `Qwen4-35B-A3B-abliterated-UD-IQ4_XS` 的两个 GGUF 分片放进模型目录，然后从第一分片派生出 `trunk40.gguf`、`pack/` 和 `mtp-rt/`（`mtp-rt/` 主要是没用 DFlash2 时的回退选项）：
```bat
set PY=bench\venv-win\Scripts\python.exe
set S1=Qwen4-35B-A3B-abliterated-UD-IQ4_XS-00001-of-00002.gguf
%PY% bench\strata-terminal\tools\qwen4_split_gguf.py --gguf %S1% --out trunk40.gguf
%PY% bench\strata-terminal\tools\iq_pack.py --compat-bf16 --gguf trunk40.gguf --out pack
%PY% bench\strata-terminal\tools\qwen4_mtp_rt.py --gguf %S1% --out mtp-rt --experts native

```


2. 下载 Strata 引擎 `0.1.79-cuda13` 解压到 `<Strata>/engine/0.1.79-cuda13/`（建议单独建目录，别直接覆盖旧版本，方便回退对比）。
3. 把 Strata 终端包 `0.1.77` 解压到 `bench/strata-terminal/`，然后运行 `launcher\setup-python.bat` 初始化 `bench\venv-win` 虚拟环境。
4. 准备好视觉投影 `mmproj-BF16.gguf`、均匀专家表 `bench\tmp\expert-profile-40x256.bin`，以及同级目录 `dflash2/` 里的草稿包与词表。
5. 如果你也想用上插件按需追加、自适应空闲卸载、网页元数据这些小功能，可以先停掉服务，按顺序打上补丁（以后终端包升级覆盖服务端时，重跑一遍就行）：
```bat
%PY% -B -X utf8 tools\patches\serve-web-meta.py
%PY% -B -X utf8 tools\patches\serve-adaptive-idle.py
%PY% -B -X utf8 tools\patches\serve-plugin-tail.py

```


其余几个补丁（`serve-mcp-rounds.py`、`serve-round-limit.py`、`serve-tool-markup-qwen4.py`）按需启用即可。如果想先离线验证一下补丁逻辑，可以跑：
`bench\venv-win\Scripts\python.exe -B bench\tools\test_adaptive_idle.py` 和 `test_plugin_tail.py`。

### 第二步：渲染配置并启动

```bat
launcher\start-strata.bat
curl --noproxy "*" http://127.0.0.1:18210/health

```

`start-strata.bat` 会自动调用 `tools\render-config.py`，把模板里的占位符替换成你本机的路径并生成 `strata-serve.json`。如果你的 `local` MCP 工作区不在默认 WSL 根目录下，启动前先设置一下 `STRATA_EXEC_ROOTS`。

一切顺利的话，`/health` 会返回 `loaded: true`、`images: true`、`max_context: 131072`、`service: strata`，启动日志里也能看到 `expert cache auto ... -> 1604 slots`、`DFlash2 drafter on` 和 `STRATA_HC_Q8=1`。

平时想停掉服务运行 `launcher\stop-strata.bat` 就行。空闲卸载会根据当前可用内存自动在 60/120/300/900 秒之间切换；卸载后 18210 端口和进程都还在，下次来请求时会自动重载（大概 18 秒），日志里看到 `model unloaded after N s idle` 不用慌，是正常现象。

## 测量报告索引

完整记录在 [`measurements/`](measurements/)。下表按主题列出原文，测试方法、结果和适用范围请在同一篇报告中查阅。

| 主题 | 报告 |
| --- | --- |
| 性能与调参 | [任务类型与解码速度](measurements/2027-01-02-任务类型与解码速度.md) · [社区调参、速度波动与上游对照](measurements/2026-12-31-社区调参与显存槽位验证.md) · [性能开关](measurements/2026-12-22-性能开关对比.md) · [线程池与大页](measurements/2026-12-22-线程池与大页.md) · [基础测量](measurements/2026-12-08-本机实测.md) |
| 长上下文 | [同题解码](measurements/2026-12-31-8K到131K同题解码对照.md) · [长文预填与问答](measurements/2026-12-31-源氏物语100K复测.md) · [KV 配置](measurements/2026-12-22-长上下文KV对比.md) · [两种引擎的历史对比](measurements/2026-12-09-两引擎100K对比.md) |
| 中文写作 | [PLE 大表与写作盲测](measurements/2027-01-01-PLE大表与中文写作盲测.md) · [长篇连载与复读](measurements/2026-12-31-只发续写的131K连载实测.md) · [原创连载与目录引导](measurements/2026-12-31-原创仙侠目录导演法对照.md) |
| 编程与工具调用 | [HTML 生成与工具自纠错](measurements/2027-01-01-四题HTML生成与工具自纠错.md) · [工具可靠性与去重](measurements/2026-12-22-工具可靠性与去重对照.md) |
| 视觉与内存 | [视觉接入与 KV 常驻](measurements/2026-12-09-视觉接入与KV常驻.md) · [启动与读图回收](measurements/2026-12-22-启动与读图回收.md) · [长对话切换与内存](measurements/2026-12-22-长对话切换与内存.md) |
| 插件 | [插件说明按需追加](measurements/2026-12-22-插件说明按需追加实测.md) · [接入验收](measurements/2026-12-22-插件按需追加接入验收.md) |

> 运行基准脚本前请先备份配置。`bench/tools/perf-ab/ab.py` 会改写 `strata-serve.json` 并反复启停服务。

## 依赖文件版本与校验值

仓库本身不分发二进制和权重。如果你从上游下载后想确认版本是否和我测试时完全一致，可以核对下表（只对得上文件名但哈希不对的话，跑出来的结果可能会有出入）：

| 文件 | 字节数 | SHA-256 |
| --- | --- | --- |
| `engine/0.1.79-cuda13/strata.exe` | 248,361,984 | `ecf8efc4d11e4a7799895ac23f958cbcfb02744642ea7df308c6be6bb1656154` |
| `engine/0.1.79-cuda13/strata-vision.exe` | 1,271,808 | `d268ba43633c6f8c9708e567f55c85fcc70caa32d7424d91bcee701b030be27d` |
| `strata-terminal-0.1.77-windows-x86_64.zip` | 63,484,080 | `a4068b8bcb06aa3c086beac73024273c7d18e5daf4fb6341c19f35fac7f752b8` |
| `dflash2/qwen4-35b-a3b-dflash2.q4_0-selq4.pack` | 222,655,488 | `5998c27230a728413d0011a3f9522ea9f856b1ccd8d7f078c4a3335b62ff008b` |
| `dflash2/draft_vocab.bin` | 425,196 | `b1e1d3a7a9e4bf862dcd5923ce661fb59bbd07907e594df5cf86a62ac235cb91` |
| `bench/tmp/expert-profile-40x256.bin`（均匀原始表） | 81,944 | `2d2b771dcf90d3a9d56b0ebb4180717eade94adbf4392308dfe90782040a292c` |
| `trunk40.gguf`（由第一分片派生） | 19,922,402,432 | 体积较大，按上游发布校验即可 |
| `Qwen4-35B-A3B-abliterated-UD-IQ4_XS-00002-of-00002.gguf` | 11,520,258,240 | 同上（n-gram 表为 IQ4_NL） |
| `mmproj-BF16.gguf` | 902,822,144 | 同上 |

## 隐私与版权

本地运行配置、密钥和会话日志不随仓库发布。长文本材料由读者自行准备，仓库只提供切片脚本和必要的校验信息。

## 上游致谢与许可

本仓库的自研代码与中文文档采用根目录 [`LICENSE`](LICENSE) 下的 **MIT 许可**。涉及到的上游项目各自保留原有许可：

* **Strata 引擎与终端包**：`Niko1221/Strata`
* **Six-Modes 对照**：`913688905/Qwen4-8G-32G-Six-Modes`（`tools/enable-large-pages.ps1` 改写自其 MIT 许可的同名脚本，文件头已注明）
* **wushi poly15 对照**：`NNNNPPP-wushi/qwen4-8gb-poly15-tuning`（其引用了 `simplexai-labs/PolyStrata`、`appergb/Qwen4-8G-Turbo`、`lilipublic/BigFatFishEngine`）
* **模型权重**：Unsloth `Qwen4-35B-A3B-abliterated-UD-IQ4_XS`（另见 [Strata 模型仓库](https://huggingface.co/strata-engine/Qwen4-35B-A3B-Strata)）
