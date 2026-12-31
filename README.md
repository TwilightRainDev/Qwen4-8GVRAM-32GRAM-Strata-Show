# Qwen4-35B-A3B + Strata 在 8GB 显存 / 32GB 内存机器上的实测与复现包

个人实测仓库：在 RTX 5060 Laptop 8GB、32GB 内存的 Windows 11 机器上，用 Strata 跑 Qwen4-35B-A3B（UD-IQ4_XS）的配置、测速、调参取舍、长上下文和与两个社区上游的轻量对照。内容只收录本次实测相关的自研脚本、补丁、插件、配置模板与中文测量记录；**不包含模型权重、引擎二进制、上游终端包、虚拟环境、聊天记录、密钥和任何未获授权的作品正文。**

## 结论速览

- **当前保留配置**：Strata 0.1.79-cuda13 + Qwen4-35B-A3B UD-IQ4_XS + DFlash2 Q4_0 草稿层（`--spec 6 --draft-conf 0.35 --draft-tap block-input`）+ INT8 KV + `--max-context 131072` + `--kv-resident 20480` + `--pool-workers 6` + `--vram-reserve-mib 256` + `--conversation-cache-mib 1536` + 在线专家热度学习。启动 1604 个专家槽，约 18–20 秒加载，专家区整块载入 16.25 GiB。
- **日常速度与抖动**：普通中文武侠提示词 n=15 中位 **100.5 tok/s**，范围 88.4–106.0（约 ±5%，CV 4.1%）；俄语散文 n=15 中位 **81.1 tok/s**，范围 79.0–84.3（约 ±3%，CV 1.9%）。**单轮差距小于约 5% 不能当配置收益**，需要交替顺序、多次独立重启复测。
- **社区调法取舍**：独显直连 115 W 下，`--pcie-frac 0` 中文约 -3%、俄语约 -4%；按需混锁 10G 约 -13% 至 -16%；`STRATA_DEFAULTS=026` 虽提高到 1722 槽但交替复测稳定慢 2.6%–4.2%；`STRATA_HC_Q8=0` 只多 14 槽且中文约 -7%；`--draft-conf 0.50`、`--suffix-draft 3`、`--adapt-async 1` 均无稳定收益。以上都不采用。
- **混合模式（核显带屏）**：大页一度生效、槽位增加约 150–200，但速度没有提升，还多占约 1.2GB 内存；不值得为了测速保留。本机测试时仍处于混合模式，未切回。
- **上游 1882 槽未复刻**：本机默认为 1604 槽；换 0.1.77 引擎、照搬上游参数、关视觉塔、关 `HC_Q8` 都已排除或只带来负收益。剩余未验证候选是模型/head 文件差异与 WDDM/显存预算层。
- **与上游代表题对照（只读单轮，非严格同题）**：
  - Six-Modes issue #2：Code **107.2 tok/s**，上游引擎 108.5 / 墙钟 107.8，基本持平（约 -1.2%）；Prose **86.4 tok/s**，上游 94.6 / 94.7，慢约 8.7%，差在草稿接受率与槽位。
  - wushi poly15：HumanEval/0（`has_close_elements`）high **116.3 tok/s**（wushi 公示 124.7），xhigh **122.5 tok/s**（wushi 公示 107.3）。本机是单题单轮，wushi 的题面/参数未公开，只能看量级。
- **100K 长上下文复测**：用本地《源氏物语》切出 98,553 token 题面，旧口径与当前默认口径各跑一次，均答对「子儿饼」。旧口径预填 **2540.6 tok/s**，当前默认 **2831.2 tok/s**（单次约 +11.4%）；两边只生成 4 个 token，解码数字只作记录，不能代表长文解码能力。切片位置、文件哈希与复现步骤见 [`measurements/2026-12-31-源氏物语100K复测.md`](measurements/2026-12-31-源氏物语100K复测.md)。

## 本机环境

| 项目 | 值 |
| --- | --- |
| 机器 | RTX 5060 Laptop 8GB（报告 8151 MiB）、Intel Ultra 9 275HX（24 核 24 线程）、32GB 内存、LENOVO 83F4 |
| 系统与驱动 | Windows 11；NVIDIA 驱动 615.56 / CUDA 13.4；WSL2 Ubuntu |
| 显示模式 | 混合模式（Intel 核显输出 2560×1600 240Hz，独显 `display_active=Disabled`） |
| 权重 | Unsloth `Qwen4-35B-A3B-abliterated-UD-IQ4_XS`（两个分片约 30GB；本机保留第二分片、`trunk40.gguf`、`pack/`、`mmproj-BF16.gguf`） |
| n-gram 表（PLE） | 第二分片中的 `per_layer_token_embd.weight`（160,003,584 行 × 128 维）为 **IQ4_NL（4-bit）**，11.5GB；上游另提供 Q8_0 表（约 21.8GB），本机未使用、未下载 |
| 引擎 | Strata `0.1.79-cuda13`（`strata-q4-lite`，build `bda530469671+cuda13.0`） |
| 终端包 | `strata-terminal 0.1.77`（commit `c6957016d3345de2c4e1c8121cbf5f11dc6e0250`）；仓库不附带，需按上游安装 |
| 草稿层 | DFlash2 pack `qwen4-35b-a3b-dflash2.q4_0-selq4.pack` + `draft_vocab.bin`（放在模型目录同级的 `dflash2/`） |
| 功耗 | 测速前要求电池满电/接电且 `Current Power Limit >= 100 W`；本机测试时 115.00 W |

### 版本与校验值

| 文件 | 字节数 | SHA-256 |
| --- | ---: | --- |
| `engine/0.1.79-cuda13/strata.exe` | 248,361,984 | `ecf8efc4d11e4a7799895ac23f958cbcfb02744642ea7df308c6be6bb1656154` |
| `engine/0.1.79-cuda13/strata-vision.exe` | 1,271,808 | `d268ba43633c6f8c9708e567f55c85fcc70caa32d7424d91bcee701b030be27d` |
| `strata-terminal-0.1.77-windows-x86_64.zip` | 63,484,080 | `a4068b8bcb06aa3c086beac73024273c7d18e5daf4fb6341c19f35fac7f752b8` |
| `dflash2/qwen4-35b-a3b-dflash2.q4_0-selq4.pack` | 222,655,488 | `5998c27230a728413d0011a3f9522ea9f856b1ccd8d7f078c4a3335b62ff008b` |
| `dflash2/draft_vocab.bin` | 425,196 | `b1e1d3a7a9e4bf862dcd5923ce661fb59bbd07907e594df5cf86a62ac235cb91` |
| `bench/tmp/expert-profile-40x256.bin`（均匀原始表） | 81,944 | `2d2b771dcf90d3a9d56b0ebb4180717eade94adbf4392308dfe90782040a292c` |
| `trunk40.gguf`（由第一分片派生） | 19,922,402,432 | 体积大，未在本仓库记录；按上游发布校验 |
| `Qwen4-35B-A3B-abliterated-UD-IQ4_XS-00002-of-00002.gguf`（n-gram 表为 IQ4_NL） | 11,520,258,240 | 同上 |
| `mmproj-BF16.gguf` | 902,822,144 | 同上 |

本仓库不提供上述二进制和权重。引擎、终端包、草稿层、模型分片请从各自上游发布页获取，并核对文件大小与上游公布的 SHA-256；只对得上文件名不对得上哈希的文件不要用来复现。

## 目录结构

```text
.
├── README.md
├── LICENSE                     # MIT，仅覆盖本仓库自研代码与文档
├── .gitignore
├── serve-config.template.json  # 无绝对路径的配置模板（${ROOT}/${STRATA_HOME}/${WSL_*}）
├── launcher/                   # Windows 启停脚本、隐藏窗口、venv 安装脚本
├── tools/                      # 转发层、五个 MCP 服务、网页插件、补丁、渲染配置脚本
│   └── patches/                # 终端包升级后需重跑的服务端/网页补丁（幂等）
├── bench/tools/
│   ├── json-bench/             # JSON 结构与工具调用基准
│   ├── kv-ab/                  # 长上下文 KV 测试脚本（公开版从环境变量读题面）
│   ├── perf-ab/                # 性能开关 ABBA 对比脚本
│   ├── thread-ab/              # 线程池/大页反复测速脚本
│   ├── longctx/                # 《源氏物语》100K 切片构造与单题测试
│   ├── test_adaptive_idle.py   # 自适应空闲/读图回收离线测试
│   └── test_plugin_tail.py     # 插件按需追加与权限门离线测试
├── docs/                       # DFlash2 草稿层、引擎升级操作手册
└── measurements/               # 按日期整理的中文实测记录（不含原始大文件与作品正文）
```

## 复现步骤

以下假设采用本机同款布局：Strata 根目录 `<Strata>` 下有 `engine/0.1.79-cuda13/` 与 `models/`；模型目录为 `<Strata>/models/Qwen4-35B-A3B-UD-IQ4XS/`，草稿包在 `<Strata>/models/dflash2/`。把本仓库内容放到模型目录下即可直接使用相对路径。

### 1. 准备模型、引擎与终端包

1. 取得 `Qwen4-35B-A3B-abliterated-UD-IQ4_XS` 的两个 GGUF 分片，放到模型目录；从第一分片生成 `trunk40.gguf`、`pack/`、`mtp-rt/`（`mtp-rt/` 仅作无 DFlash2 时的回退）：

   ```bat
   set PY=bench\venv-win\Scripts\python.exe
   set S1=Qwen4-35B-A3B-abliterated-UD-IQ4_XS-00001-of-00002.gguf
   %PY% bench\strata-terminal\tools\qwen4_split_gguf.py --gguf %S1% --out trunk40.gguf
   %PY% bench\strata-terminal\tools\iq_pack.py --compat-bf16 --gguf trunk40.gguf --out pack
   %PY% bench\strata-terminal\tools\qwen4_mtp_rt.py --gguf %S1% --out mtp-rt --experts native
   ```

2. 安装 Strata 引擎 `0.1.79-cuda13` 到 `<Strata>/engine/0.1.79-cuda13/`；不要覆盖旧引擎目录。核对 `engine-component.json` 里的校验值。
3. 安装 Strata 终端包 `0.1.77` 到 `bench/strata-terminal/`（上游的 `serve/`、`tools/`、`requirements.txt` 等），然后运行 `launcher\setup-python.bat` 创建 `bench\venv-win`。
4. 准备视觉投影 `mmproj-BF16.gguf`、均匀专家表 `bench\tmp\expert-profile-40x256.bin`，以及同级的 `dflash2/` 草稿包与词表。
5. 如需插件按需追加、自适应空闲卸载、网页元数据等本机功能，按 README 升级顺序把 `tools/patches/` 应用到终端包（终端包升级后会覆盖服务端，需重跑；应用前先停服务）：

   ```bat
   %PY% -B -X utf8 tools\patches\serve-web-meta.py
   %PY% -B -X utf8 tools\patches\serve-adaptive-idle.py
   %PY% -B -X utf8 tools\patches\serve-plugin-tail.py
   ```

   其他补丁（`serve-mcp-rounds.py`、`serve-round-limit.py`、`serve-tool-markup-qwen4.py`）按需应用。离线验证：`bench\venv-win\Scripts\python.exe -B bench\tools\test_adaptive_idle.py` 与 `test_plugin_tail.py`。

### 2. 生成配置并启动

```bat
launcher\start-strata.bat
curl --noproxy "*" http://127.0.0.1:18210/health
```

`start-strata.bat` 会先运行 `tools\render-config.py`，把 `serve-config.template.json` 的 `${ROOT}`、`${STRATA_HOME}`、`${WSL_*}` 替换成本机路径生成 `strata-serve.json`；模板里没有个人绝对路径。若 `local` MCP 要执行的 WSL 工作区不在默认根下，设置 `STRATA_EXEC_ROOTS` 再启动。期望 `/health` 返回：`loaded: true`、`images: true`、`max_context: 131072`、`service: strata`。启动日志应出现 `expert cache auto ... -> 1604 slots`、`DFlash2 drafter on`、`STRATA_HC_Q8=1`。

停止服务：`launcher\stop-strata.bat`。空闲卸载按可用内存自适应 60/120/300/900 秒；卸载后服务进程和 18210 端口仍在，下一次请求重载（约 18 秒），日志会写 `model unloaded after N s idle`（正常现象）。

### 3. 复测 100K《源氏物语》

1. 自备与上表源文件 SHA-256 一致的同版本 `源氏物语.txt`（放在本地任意路径），核对上表源文件 SHA-256；仓库不附带正文。
2. 生成题面并确认哈希：

   ```bat
   bench\venv-win\Scripts\python.exe -B -X utf8 bench\tools\longctx\build_genji_100k.py ^
     --source <本地文本路径>\源氏物语.txt --out bench\tmp\genji-100k
   ```

   生成的 `prompt.txt` SHA-256 应为 `79816bf992fca51ac11499bcfa8ee4f749b1aca8612fc77e231ca201909948f8`；元数据见 `bench\tmp\genji-100k\prompt-meta.json`。

3. 旧口径（0.1.79、102400 上下文、`--kv q4_0 --kv-grow`、无 DFlash2/MTP、`--conversation-cache-mib 1024`、均匀 profile、槽位约 2035）：备份 `strata-serve.json`，按 [`measurements/2026-12-31-源氏物语100K复测.md`](measurements/2026-12-31-源氏物语100K复测.md) 的表格改临时配置，停/起服务后运行：

   ```bat
   bench\venv-win\Scripts\python.exe -B -X utf8 bench\tools\longctx\run_longctx.py --label old --prompt bench\tmp\genji-100k\prompt.txt
   ```

4. 当前默认口径（131072/INT8/DFlash2/1604 槽）：恢复原配置（可把 `expert_profile_save` 临时指向 learned 的副本，避免测试写回原文件），重启服务，再跑 `--label current`。测完必须恢复 `strata-serve.json` 并用 `cmp` 或哈希确认与原配置完全一致。详细结果与限制见复测文档。

### 4. 其他基准脚本

脚本从模型目录运行，支持环境变量覆盖：`STRATA_LOG`（默认 `logs/engine.log`）、`STRATA_URL`（默认 `http://127.0.0.1:18210/v1/chat/completions`）、`STRATA_PROMPT_FILE`（`kv-ab` 用）。`perf-ab/ab.py` 会直接改写当前 `strata-serve.json` 并反复启动/停止服务，运行前先备份自己的配置；参数 `adapt` 或 `draft` 分别复测 `--adapt-async 1` 与 `--draft-conf 0.5`。

## 测量文档索引

| 文档 | 内容 |
| --- | --- |
| [`2026-12-08-本机实测.md`](measurements/2026-12-08-本机实测.md) | 本机显存/内存带宽与 KV 精度基础测量（稠密模型） |
| [`2026-12-09-两引擎100K对比.md`](measurements/2026-12-09-两引擎100K对比.md) | llama.cpp b13083 与 Strata 0.1.77 的 100K 历史对比及 MTP 补测（旧文本未提供） |
| [`2026-12-09-视觉接入与KV常驻.md`](measurements/2026-12-09-视觉接入与KV常驻.md) | 视觉投影按需启动、KV 常驻显存对比 |
| [`2026-12-22-启动与读图回收.md`](measurements/2026-12-22-启动与读图回收.md) | 启动预留、预热、读图进程空闲回收 |
| [`2026-12-22-工具可靠性与去重对照.md`](measurements/2026-12-22-工具可靠性与去重对照.md) | 工具动作落到错误目标、去重与提醒的隔离对照 |
| [`2026-12-22-性能开关对比.md`](measurements/2026-12-22-性能开关对比.md) | `--adapt-async 1`、`--draft-conf 0.5`、空闲卸载 |
| [`2026-12-22-插件按需追加接入验收.md`](measurements/2026-12-22-插件按需追加接入验收.md) | 插件说明追加接入验收 |
| [`2026-12-22-插件说明按需追加实测.md`](measurements/2026-12-22-插件说明按需追加实测.md) | 插件说明按需追加的 token 与耗时对照 |
| [`2026-12-22-线程池与大页.md`](measurements/2026-12-22-线程池与大页.md) | 15 线程对 6 线程 ABBA、大页权限与 4KB 回退 |
| [`2026-12-22-长上下文KV对比.md`](measurements/2026-12-22-长上下文KV对比.md) | 三种 KV 配置在约 98.7K 上下文下的对比（旧文本未提供） |
| [`2026-12-22-长对话切换与内存.md`](measurements/2026-12-22-长对话切换与内存.md) | 对话缓存、SSD spill、切回原题耗时 |
| [`2026-12-31-源氏物语100K复测.md`](measurements/2026-12-31-源氏物语100K复测.md) | 《源氏物语》切片口径、旧口径与当前默认口径复测 |
| [`2026-12-31-社区调参与显存槽位验证.md`](measurements/2026-12-31-社区调参与显存槽位验证.md) | 社区调法逐项否决、抖动范围、与两个上游代表题对照、槽位缺口排查 |

## 数据、隐私与版权边界

- **未收录作品正文**：2026-12-09 与 2026-12-22 使用的旧视觉小说节选（`bench/prompt-100k.txt` 及其派生的 `prompt-100k.tokens`、`tok4k.txt`）未上传；相关旧文档只保留结论摘要并已标注文本未随仓库提供。2026-12-31 重测使用本地《源氏物语》，仓库只保留源文件哈希、起止偏移/行号、首尾短摘录、问题与切片脚本，不保留正文和 token 序列。
- **未收录运行态数据**：`Config/Key`、`Config/Sessions`、`chats/`、`logs/`、`prompts/`、原始测量 JSON/日志、会话记录和模型输出存档均未上传。
- **统一脱敏**：配置只以带 `${ROOT}` 等占位符的模板形式提供；脚本里的本机绝对路径改为相对模型目录或环境变量；局域网地址、密钥/token、个人用户名/主机名不进入仓库。
- **未收录大文件**：模型权重、Strata 引擎、上游终端包、Python venv、DFlash2 草稿包、专家 profile 二进制均不随仓库提供，只列版本、大小或校验值与获取说明。

## 上游引用与许可

- 本仓库自研代码与中文文档采用根目录 [`LICENSE`](LICENSE) 的 MIT 许可。
- 上游及其许可各自独立，不因本仓库的 MIT 而改变：
  - Strata 引擎与终端包：`Niko1221/Strata`（按上游发布页获取，保留其 `licenses/` 与组件声明）。
  - Six-Modes 对照：`913688905/Qwen4-8G-32G-Six-Modes`（issue #2 的 DF2 配置与 `bench_suite/bench_runner.py` 提示词口径）；`tools/enable-large-pages.ps1` 改写自其 `bench_suite/enable_large_pages.ps1`（MIT），已在文件头注明。
  - wushi poly15 对照：`NNNNPPP-wushi/qwen4-8gb-poly15-tuning`，其引用 `simplexai-labs/PolyStrata`、`appergb/Qwen4-8G-Turbo`、`lilipublic/BigFatFishEngine`。
  - 模型权重：Unsloth `Qwen4-35B-A3B-abliterated-UD-IQ4_XS`，使用受其原发布许可约束。
  - Qwen4-35B-A3B-Strata 官方权重来源参考：`https://huggingface.co/strata-engine/Qwen4-35B-A3B-Strata`（本机使用 GGUF，按其上游说明转派生文件）。

## 已知限制

- 全部结果来自单台 RTX 5060 Laptop 8GB + 32GB 机器；普通短提示词抖动约中文 ±5%、俄语 ±3%，单轮结论必须谨慎。100K 复测每口径只跑一次，且旧口径与当前默认同时改变了草稿层、KV、上下文和槽位，不是单变量实验。
- 与两个上游的对照是代表题单轮只读测试：Six-Modes 题面与参数按公开脚本复现；wushi 的题面/参数未公开，只能按标准 HumanEval/0 取一题看量级，不是严格同题对打。
- 上游 1882 个专家槽未复刻；本机默认 1604 槽，关闭 12 个默认加速开关可到 1722 槽但更慢。
- 本机测试时仍是混合模式（核显带屏），未切回独显直连；驱动版本差异按用户判断排除，未重装验证。
- 本仓库不保证在其它显卡、内存容量、驱动或未来引擎版本上的结果一致；没有附带原始大规模日志和全部中间 profile。
