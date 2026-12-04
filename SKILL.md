---
name: agents-run-visual-analysis
description: 从用户提供或明确指出位置的 agent run 或 squad run 日志生成单文件 HTML 运行分析报告。支持逐事件 Markdown 时间线、JSONL 或 JSON 事件流及契约 JSON。用于复盘单次运行，分析耗时、token、缓存命中率与并发，并交付完整报告。只需简短结论、通用图表或只有截图时，按对应需求处理。
---

# Agent run 运行分析

在 skill 根目录运行自带样例，验证当前环境能生成报告。

```bash
report_dir="$(mktemp -d)"
./scripts/run.sh \
  --timeline "scripts/example/timeline.f37d00ed.md" \
  --meta "scripts/example/meta.f37d00ed.json" \
  --date 2026-11-20 --tz +08:00 \
  --out "$report_dir/report.html"
```

处理用户日志时，从本文件所在目录定位 `scripts/run.sh`。用引号包住实际输入及输出路径。
[环境依赖](README.md#environment)和[完整参数](README.md#cli)见 README。

## 1. 确认输入

| 输入 | 识别特征 | 参数 |
|---|---|---|
| 逐事件 Markdown 时间线 | 每行一个事件，常含成员、耗时、token、工具名或钟点 | `--timeline` |
| 原始事件流 | JSONL 或 JSON 数组，常见 `ts`、`type`、`payload` | `--events` |
| 规范化契约 JSON | 顶层必填 `schemaVersion`、`run`、`members`，其余按契约提供 | `--contract` |

- 三种入口选一。使用用户给的文件、已附日志或用户指定的可读来源。如果用户要求分析「最新一次 run」，在该来源里按可核实的运行时间选择。缺少来源、运行身份或可解析日志时，请用户补齐后再运行。
- 用 `--date YYYY-MM-DD` 为纯钟点日志补日期，按需指定 `--tz ±HH:MM`。事件流中的绝对时间保留其真实时刻。纯钟点缺日期时，报告降级显示相对时间或「—」。
- 可用 `--meta` 补充标签、历史、模型单价及证据。参考 [sidecar 说明](README.md#sidecar)和[样例](scripts/example/meta.f37d00ed.json)。历史对照的 `current=true` 行须与本次重算值一致。
- 时间线与原始事件流可还原的指标有差异。需要判断取数能力时，读[适配器能力矩阵](references/TEMPLATE.md#adapter-coverage)。

## 2. 生成报告

用 `--out` 指定可写目录中的 HTML 文件。脚本依次适配、校验、渲染和自检，再写入
`<base>.html`、`<base>.contract.json`、`<base>.qa.json`。用 `--workdir` 单独放置两个 JSON。
如果现有输入契约恰好占用产物契约的路径，另选 `--workdir` 或换输出文件名。

- 指标以脚本计算值为准。缺失值按 `null` 或契约的省略规则处理，图表可降级或跳过并在页脚披露。成本分析需要模型单价。涉及机制的解释应附原始证据。
- 浏览器自检可用时优先运行，Chromium 不可用时默认回退到静态检查。需要浏览器实测时加 `--require-browser`。
- 流水线失败时按错误定位并重新执行。普通失败保留原有产物。`--force` 和 `--skip-qa` 仅用于排查，交付按 QA 状态判定。

## 3. 验收和交付

读取本次运行日志和 `<base>.qa.json`。报告结果以本次输出和 QA 状态为准。

| `status` | 含义 | 交付时说明 |
|---|---|---|
| `passed` | 浏览器自检通过 | 说明已完成浏览器自检 |
| `degraded` | 静态自检通过 | 披露布局估算及依赖浏览器的检查尚未执行 |
| `skipped` | 显式跳过产物自检 | 仅交付排查结果 |
| `diagnostic` | 契约校验失败后强制渲染，HTML 已标记 | 仅交付排查结果 |

向用户给出优先建议、关键指标、数据缺口和报告路径，并按需附契约与 QA 文件。
出现降级或排查状态时明确说明。更多检查项见[报告自检规则](references/TEMPLATE.md#qa)。

## 按需参考

- [契约字段和缺项降级](references/TEMPLATE.md#input-contract)
- [图表约束](references/TEMPLATE.md#visual-design)、[报告结构](references/TEMPLATE.md#report-structure)和[指标规则](references/TEMPLATE.md#analysis-rules)
- [失败与降级处理](README.md#troubleshooting)
- [本地截图复核](references/TEMPLATE.md#visual-review)、[维护者扩展](references/TEMPLATE.md#extensions)和[回归命令](README.md#regression)
