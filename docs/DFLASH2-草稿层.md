# DFlash2 草稿层

当前草稿层用 DFlash2 代替 MTP（多 167 个专家槽）。DFlash2 由 Strata 原生支持，配置写对即可。

## 配置

- `strata-serve.json` 的模型身份按官方 GGUF 配置写全：`"model_name": "qwen4-35b-a3b-ud-iq4_xs"`、`"arch": "qwen4exp_q4_lite"`。
- 草稿层：`"drafting": "dflash2"`、`"dflash2": {"tap": "block-input"}`；`args` 里的 `--mtp` / `--spec` 留着当回退。
- serve 从模型数据目录找草稿包（`dflash2\qwen4-35b-a3b-dflash2.q4_0-selq4.pack` 与 `draft_vocab.bin`），翻译成引擎参数：`--draft dflash2 --draft-model <pack> --mtp-draft-vocab <vocab> --spec 6 --draft-conf 0.35 --draft-tap block-input`。

## 生效验证

`logs\server-console.log` 出现 `drafting: DFlash2 alone`；`logs\engine.log` 启动命令行含 `--draft dflash2 --draft-tap block-input`。

## 回退

`strata-serve.json` 的 `"drafting"` 改成 `"mtp"` 或 `"off"`（或删除该键），重启服务。

## 升级注意

- 终端包升级：以新的 `serve/` 和 `docs/` 为准，重跑 `tools/patches/*.py`。
- 引擎升级：改 `strata-serve.json` 的 `exe`、`cwd`、`vision.exe` 三处。
