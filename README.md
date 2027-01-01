# 在 8GB 显存笔记本上跑 Qwen4-35B-A3B：Strata 实测与复现笔记

这是一份个人折腾记录：在一台 **RTX 5060 Laptop (8GB) + 32GB 内存** 的 Windows 11 笔记本上，用 Strata 推理引擎跑通 `Qwen4-35B-A3B (UD-IQ4_XS)` 的完整配置、测速数据、调参踩坑心得，以及和两个社区上游方案的轻量对照。

仓库里主要收录了我自己写的小脚本、补丁、无路径配置模板和中文测量笔记。按开源惯例，模型权重、引擎二进制、上游终端包、虚拟环境以及测试用的小说正文等大文件或受版权保护的内容都没放进来，大家按下面的步骤从各自上游获取即可。

## 省流版结论

如果你手里也是类似的 8GB 显存 + 32GB 内存组合，可以直接参考这套目前我留在日常使用的配置：

* **日常甜点配置**：Strata `0.1.79-cuda13` + `Qwen4-35B-A3B UD-IQ4_XS` + DFlash2 Q4_0 草稿层（`--spec 6 --draft-conf 0.35 --draft-tap block-input`）+ INT8 KV + `--max-context 131072` + `--kv-resident 20480` + `--pool-workers 6` + `--vram-reserve-mib 256` + `--conversation-cache-mib 1536` + 在线专家热度学习。
* 启动时默认分到 **1604 个专家槽**，专家区整块载入约 16.25 GiB，冷启动加载大概 18–20 秒。


* **实测速度与日常抖动**：
* 普通中文武侠提示词（测了 15 轮）：中位数 **100.5 tok/s**，波动范围 88.4–106.0（大约 ±5%，CV 4.1%）。
* 俄语散文提示词（测了 15 轮）：中位数 **81.1 tok/s**，波动范围 79.0–84.3（大约 ±3%，CV 1.9%）。
* *小提醒*：在这个波动幅度下，**单轮差距在 5% 以内基本可以当成误差**，调参时建议交替顺序、多重启几次再下结论。


* **踩过的坑（测完都没留）**：
* 独显直连 115W 下，`--pcie-frac 0` 会让中文慢 ~3%、俄语慢 ~4%；按需混锁 10G 直接掉速 13%–16%。
* `STRATA_DEFAULTS=026` 虽然能把槽位顶到 1722，但交替复测反而稳定慢了 2.6%–4.2%。
* `STRATA_HC_Q8=0` 只多挤出 14 个槽，中文速度却掉了约 7%。
* `--draft-conf 0.50`、`--suffix-draft 3`、`--adapt-async 1` 测下来也没有稳定收益。


* **关于核显混合模式与大页**：本机测试时一直开着混合模式（核显带屏）。大页确实一度生效，槽位也多了 150–200 个，但实际速度并没有涨，还多吃了约 1.2GB 内存，所以个人觉得没必要为了测速专门去折腾大页。
* **没复刻出来的 1882 槽**：上游能做到 1882 槽，我这边默认停在 1604。换 0.1.77 引擎、照搬上游参数、关视觉塔、关 `HC_Q8` 都试过了，要么没变化要么变慢。剩下的可能原因大概在模型/head 文件差异或者 WDDM 显存预算分配上，欢迎有兴趣的朋友一起排查。
* **和社区上游的轻量对照**（都是单轮只读，不是严格同题对打，看个量级就好）：
* **Six-Modes issue #2**：Code 场景 **107.2 tok/s**（上游引擎 108.5 / 墙钟 107.8），基本打平（差约 1.2%）；Prose 场景 **86.4 tok/s**（上游 94.6 / 94.7），慢了约 8.7%，主要差在草稿接受率和专家槽位上。
* **wushi poly15**：拿 HumanEval/0（`has_close_elements`）跑了一下，high 档 **116.3 tok/s**（wushi 公示 124.7），xhigh 档 **122.5 tok/s**（wushi 公示 107.3）。不过 wushi 没公开具体题面和参数，仅供参考。


* **100K 长上下文复测**：用本地《源氏物语》切了一段 98,553 token 的题面，分别用旧口径和当前默认口径各跑了一次，两边都准确答对了「子儿饼」。预填速度从旧口径的 **2540.6 tok/s** 提到了当前默认的 **2831.2 tok/s**（单次约 +11.4%）。因为输出只生成了 4 个 token，解码速度只作记录，就不拿来说明长文解码能力了。详细切片位置和哈希在 [`measurements/2026-12-31-源氏物语100K复测.md`](https://www.google.com/search?q=measurements/2026-12-31-%E6%BA%90%E6%B0%8F%E7%89%A9%E8%AF%AD100K%E5%A4%8D%E6%B5%8B.md)。

* **[8K 到 131K，解码会慢多少？](measurements/2026-12-31-8K到131K同题解码对照.md)** 同样 10 道原创写作题，每次生成 256 token。接近满窗时，中位速度从 **85.35 降到 81.90 tok/s**（−4.0%），按解码总耗时算的吞吐下降 10.5%。其中两题只有 60–61 tok/s。

* **[131K 连载为什么先慢后快？](measurements/2026-12-31-只发续写的131K连载实测.md)** 首轮交代创作要求，之后 182 次只发「续写」。解码从约 95 升到 160 tok/s 左右时，模型已经开始大段复用前文。另用《水浒传》做了 120 轮对照：只发「续写」时有 31 轮整段照搬此前正文，逐回给目录时没有一轮整段照搬。

* **[原创连载，给章号就够了吗？](measurements/2026-12-31-原创仙侠目录导演法对照.md)** 另起一条《仙人修凡传》故事，三组各跑 120 轮。只发「续写」、只给章号、逐章给情节的 32 字片段重复率分别为 **28.50%、46.21%、2.01%**。目录组没有整章照搬，但章尾仍会套用同一句式。

* **[换成 BF16 大表，中文写作更自然吗？](measurements/2027-01-01-PLE大表与中文写作盲测.md)** 同一场景各写 15 篇，两次匿名盲读没有看出稳定改善。写作解码中位数为 IQ4_NL **90.4**、BF16 **89.3 tok/s**。日常仍用 IQ4_NL。

* **[让模型看自己的动画再改一次](measurements/2027-01-01-四题HTML生成与工具自纠错.md)** 四题、两张表，能运行且采样画面有变化的作品从 **5/8 增至 7/8**。另给三份作品局部补测机会后达到 **8/8**，但运动方向、碰撞和构图仍有问题。

## 测试环境一览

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
| 功耗条件 | 测速前确保插电满电且 `Current Power Limit >= 100 W`；本机实测时为 115.00 W |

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
│   ├── perf-ab/                # 性能开关 ABBA 对比脚本
│   ├── thread-ab/              # 线程池/大页反复测速脚本
│   ├── longctx/                # 《源氏物语》100K 切片构造与单题测试
│   ├── test_adaptive_idle.py   # 自适应空闲/读图回收离线测试
│   └── test_plugin_tail.py     # 插件按需追加与权限门离线测试
├── docs/                       # DFlash2 草稿层、引擎升级操作手册
└── measurements/               # 按日期整理的中文实测记录

```

## 上手与复现指南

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

### 第三步：复测 100K《源氏物语》

1. 自己准备一份与下文校验表哈希一致的 `源氏物语.txt`（放本地任意位置都行）。
2. 生成切片题面并核对一下哈希：
```bat
bench\venv-win\Scripts\python.exe -B -X utf8 bench\tools\longctx\build_genji_100k.py ^
  --source <本地文本路径>\源氏物语.txt --out bench\tmp\genji-100k

```


正常生成的 `prompt.txt` SHA-256 应该是 `79816bf992fca51ac11499bcfa8ee4f749b1aca8612fc77e231ca201909948f8`，详细元数据见 `bench\tmp\genji-100k\prompt-meta.json`。
3. **跑旧口径对照**：记得先备份一下当前的 `strata-serve.json`，然后照着 [`measurements/2026-12-31-源氏物语100K复测.md`](https://www.google.com/search?q=measurements/2026-12-31-%E6%BA%90%E6%B0%8F%E7%89%A9%E8%AF%AD100K%E5%A4%8D%E6%B5%8B.md) 里的参数临时改一份配置（0.1.79、102400 上下文、`--kv q4_0 --kv-grow`、无 DFlash2/MTP、均匀 profile），重启服务后跑：
```bat
bench\venv-win\Scripts\python.exe -B -X utf8 bench\tools\longctx\run_longctx.py --label old --prompt bench\tmp\genji-100k\prompt.txt

```


4. **跑当前默认口径**：把原配置恢复回来（怕污染原专家表的话，可以临时把 `expert_profile_save` 指向一个副本），重启后再跑 `--label current`。测完记得换回你原本的 `strata-serve.json` 并确认一下没留临时改动。

### 第四步：其他基准脚本

`bench/tools/` 下的脚本默认都在模型目录运行，支持通过环境变量覆盖 `STRATA_LOG`（默认 `logs/engine.log`）、`STRATA_URL`（默认 `[http://127.0.0.1:18210/v1/chat/completions](http://127.0.0.1:18210/v1/chat/completions)`）以及 `STRATA_PROMPT_FILE`（给 `kv-ab` 用）。

> **小提示**：`perf-ab/ab.py` 为了做 ABBA 对比，会直接改写当前的 `strata-serve.json` 并反复启停服务。跑之前记得先备份自己的配置文件；传入参数 `adapt` 或 `draft` 就能分别复测 `--adapt-async 1` 和 `--draft-conf 0.5`。

## 历次测量记录索引

| 文档 | 主要内容 |
| --- | --- |
| [`2026-12-08-本机实测.md`](https://www.google.com/search?q=measurements/2026-12-08-%E6%9C%AC%E6%9C%BA%E5%AE%9E%E6%B5%8B.md) | 显存/内存带宽与 KV 精度基础测量（稠密模型） |
| [`2026-12-09-两引擎100K对比.md`](https://www.google.com/search?q=measurements/2026-12-09-%E4%B8%A4%E5%BC%95%E6%93%8E100K%E5%AF%B9%E6%AF%94.md) | llama.cpp b13083 与 Strata 0.1.77 的 100K 历史对比及 MTP 补测 |
| [`2026-12-09-视觉接入与KV常驻.md`](https://www.google.com/search?q=measurements/2026-12-09-%E8%A7%86%E8%A7%89%E6%8E%A5%E5%85%A5%E4%B8%8EKV%E5%B8%B8%E9%A9%BB.md) | 视觉投影按需启动、KV 常驻显存对比 |
| [`2026-12-22-启动与读图回收.md`](https://www.google.com/search?q=measurements/2026-12-22-%E5%90%AF%E5%8A%A8%E4%B8%8E%E8%AF%BB%E5%9B%BE%E5%9B%9E%E6%94%B6.md) | 启动预留、预热、读图进程空闲回收 |
| [`2026-12-22-工具可靠性与去重对照.md`](https://www.google.com/search?q=measurements/2026-12-22-%E5%B7%A5%E5%85%B7%E5%8F%AF%E9%9D%A0%E6%80%A7%E4%B8%8E%E5%8E%BB%E9%87%8D%E5%AF%B9%E7%85%A7.md) | 工具调用目标纠偏、去重与提醒的隔离对照 |
| [`2026-12-22-性能开关对比.md`](https://www.google.com/search?q=measurements/2026-12-22-%E6%80%A7%E8%83%BD%E5%BC%80%E5%85%B3%E5%AF%B9%E6%AF%94.md) | `--adapt-async 1`、`--draft-conf 0.5` 与空闲卸载 |
| [`2026-12-22-插件按需追加接入验收.md`](https://www.google.com/search?q=measurements/2026-12-22-%E6%8F%92%E4%BB%B6%E6%8C%89%E9%9C%80%E8%BF%BD%E5%8A%A0%E6%8E%A5%E5%85%A5%E9%AA%8C%E6%94%B6.md) | 插件说明追加接入验收 |
| [`2026-12-22-插件说明按需追加实测.md`](https://www.google.com/search?q=measurements/2026-12-22-%E6%8F%92%E4%BB%B6%E8%AF%B4%E6%98%8E%E6%8C%89%E9%9C%80%E8%BF%BD%E5%8A%A0%E5%AE%9E%E6%B5%8B.md) | 插件说明按需追加的 token 与耗时对照 |
| [`2026-12-22-线程池与大页.md`](https://www.google.com/search?q=measurements/2026-12-22-%E7%BA%BF%E7%A8%8B%E6%B1%A0%E4%B8%8E%E5%A4%A7%E9%A1%B5.md) | 15 线程 vs 6 线程 ABBA、大页权限与 4KB 回退 |
| [`2026-12-22-长上下文KV对比.md`](https://www.google.com/search?q=measurements/2026-12-22-%E9%95%BF%E4%B8%8A%E4%B8%8B%E6%96%87KV%E5%AF%B9%E6%AF%94.md) | 三种 KV 配置在约 98.7K 上下文下的对比 |
| [`2026-12-22-长对话切换与内存.md`](https://www.google.com/search?q=measurements/2026-12-22-%E9%95%BF%E5%AF%B9%E8%AF%9D%E5%88%87%E6%8D%A2%E4%B8%8E%E5%86%85%E5%AD%98.md) | 对话缓存、SSD spill 与切回原题耗时 |
| [`2026-12-31-源氏物语100K复测.md`](https://www.google.com/search?q=measurements/2026-12-31-%E6%BA%90%E6%B0%8F%E7%89%A9%E8%AF%AD100K%E5%A4%8D%E6%B5%8B.md) | 《源氏物语》切片口径、旧口径与当前默认口径复测 |
| [`2026-12-31-8K到131K同题解码对照.md`](measurements/2026-12-31-8K到131K同题解码对照.md) | 五档上下文的同题解码、逐题速度、复读检查和复测方法 |
| [`2026-12-31-只发续写的131K连载实测.md`](measurements/2026-12-31-只发续写的131K连载实测.md) | 183 章连载的解码速度、草稿接受率、跨章重复率与轻度重复惩罚对照 |
| [`2026-12-31-原创仙侠目录导演法对照.md`](measurements/2026-12-31-原创仙侠目录导演法对照.md) | 原创新故事的三组 120 轮对照、速度和重复率曲线、完整实验目录 |
| [`2027-01-01-PLE大表与中文写作盲测.md`](measurements/2027-01-01-PLE大表与中文写作盲测.md) | 两种 PLE 精度的写作盲测，以及关闭可选推理优化的独立对照 |
| [`2027-01-01-四题HTML生成与工具自纠错.md`](measurements/2027-01-01-四题HTML生成与工具自纠错.md) | 四道动画题的首次生成、浏览器实测、一次自改与后续补丁 |
| [`2026-12-31-社区调参与显存槽位验证.md`](https://www.google.com/search?q=measurements/2026-12-31-%E7%A4%BE%E5%8C%BA%E8%B0%83%E5%8F%82%E4%B8%8E%E6%98%BE%E5%AD%98%E6%A7%BD%E4%BD%8D%E9%AA%8C%E8%AF%81.md) | 社区调法逐项测试、抖动范围、上游对照与槽位排查 |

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

## 一些说明与限制

* **单机样本局限**：所有数据都来自这一台 RTX 5060 Laptop 8GB + 32GB 机器（且测试时处于核显带屏的混合模式）。换别的显卡、内存容量、驱动或新版引擎，表现可能会不一样。
* **对照实验的边界**：100K 复测每个口径只跑了一次，而且同时改了草稿层、KV、上下文和槽位，不算严格的单变量实验；和两个上游的对照也是单轮只读测试（Six-Modes 复现了公开题面，wushi 因未公开题面只测了标准 HumanEval/0）。
* **隐私与版权**：仓库已经做过脱敏处理，不含任何本地运行态配置、密钥、会话日志或模型权重；之前测试用过的视觉小说节选和《源氏物语》正文也都没上传，只保留了偏移量、哈希和切片脚本。

## 上游致谢与许可

本仓库的自研代码与中文文档采用根目录 [`LICENSE`](https://www.google.com/search?q=LICENSE) 下的 **MIT 许可**。涉及到的上游项目各自保留原有许可：

* **Strata 引擎与终端包**：`Niko1221/Strata`
* **Six-Modes 对照**：`913688905/Qwen4-8G-32G-Six-Modes`（参考了 issue #2 的 DF2 配置与提示词口径；`tools/enable-large-pages.ps1` 改写自其 MIT 许可的同名脚本，文件头已注明）
* **wushi poly15 对照**：`NNNNPPP-wushi/qwen4-8gb-poly15-tuning`（其引用了 `simplexai-labs/PolyStrata`、`appergb/Qwen4-8G-Turbo`、`lilipublic/BigFatFishEngine`）
* **模型权重**：Unsloth `Qwen4-35B-A3B-abliterated-UD-IQ4_XS`（官方权重来源参考：`[https://huggingface.co/strata-engine/Qwen4-35B-A3B-Strata](https://huggingface.co/strata-engine/Qwen4-35B-A3B-Strata)`）
