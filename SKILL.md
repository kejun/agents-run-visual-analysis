---
name: agents-run-visual-analysis
description: |
  把一次 agent run 的原始日志变成一份可复核的单文件 HTML 运行分析报告：12 节结构 + 10 张内联 SVG 图 +
  规则化结论 + P1..Pn 加权建议 + 浪费清单。输入支持三种形态（逐事件 markdown 时间线 / 原始事件流 JSONL /
  已规范化契约 JSON），链路固定四道门（适配 → 契约校验 → 渲染 → 产物自检），任一门失败即中止。
  所有数字只由代码算出，缺失数据一律降级为 null 并在页脚声明，不猜不填 0。
  TRIGGER：用户给出 agent run / squad run 的时间线日志、事件流或 replay 数据，要求「分析这次运行」
  「复盘 run」「这次为什么这么慢/这么贵」「token 花在哪」「缓存命中率多少」「并发有没有跑满」
  「生成运行报告」「把 run 可视化」「按上次的格式再出一份 run 分析」。
  SKIP：与 agent run 无关的通用图表（用 diagram-design）、业务指标问数与报表解读（用 fbi-* 系列）、
  只想要一句结论不要报告、日志里没有任何可解析的请求/工具/耗时事件。
disable-model-invocation: true
---

# agents-run-visual-analysis

把「一次 agent run 的原始日志」变成「一份可复核的运行分析报告」。规范全部写在
`references/TEMPLATE.md`（数据契约 §1 / 可视化约束 §2 / 报告结构 §3 / 分析口径 §4 / 验收门禁 §5 /
扩展指南 §6）；本文件只讲**怎么跑、跑挂了怎么办**。

## 铁律

1. **数字只能由代码算出**。不许手写任何数值进 HTML，也不许把外部报告里的数字覆盖模板算出的数字。
   外部结论只能改**措辞与口径说明**（`overrides.narrative` / `overrides.metrics`），且改动会在页脚披露。
2. **四道门任一失败即中止**。`run.sh` 退出码非 0 就是没产出可信报告，如实告知用户失败原因，
   不要拿半成品当结果。`--force` 只用于排查，用它产出的页面必须说明「校验未通过」。
3. **缺数据 = null，不是 0**。契约里任何缺失字段写 `null`；对应图表自动降级或整节跳过，
   页脚「数据缺口」必须列出。宁可少画一节，不可编一个数。
4. **产物必须过 `qa_check`**（字号 / 越界 / 压字 / 横滚 / 裁剪 / 外链 / a11y / 符号绘制 共 8 项）。
   最小字号 16px、无大标题、单一强调色每图 ≤2 处焦点，这些是硬约束不是审美偏好。
5. **`--out` 必须指向可写目录**（用户目录或临时目录）。skill 安装后目录只读，
   流水线会在 `--out` 同目录写 `<base>.contract.json` 与 `<base>.qa.json`，需要另放用 `--workdir`。
   直接调 Python 脚本时先 `export PYTHONDONTWRITEBYTECODE=1`。
6. **绝对时刻不靠猜**。日志只有 `HH:MM:SS.mmm` 时必须给 `--date YYYY-MM-DD`（跨时区再加 `--tz ±HH:MM`），
   否则页面所有钟点如实显示「—」。

## 步骤 1：判定输入形态

| 用户给的是 | 识别特征 | 入口 |
|---|---|---|
| 逐事件 markdown 时间线 | 表格/列表，每行一个事件，含成员、耗时、token、工具名，常带 `HH:MM:SS.mmm` | `--timeline`（适配器 A） |
| 原始事件流 | JSONL / JSON 数组，字段名形如 `web_events`、`agent-replay`、`ts`+`type`+`payload` | `--events`（适配器 B） |
| 已规范化契约 | 顶层有 `schemaVersion`、`run`、`members`、`works`、`requests` 等 13 个键 | `--contract` |

- 三者互斥，只能给一个。拿不准就先 `head -5` 看原始内容，别猜。
- 适配器 B 能力更强（能还原工具三段耗时、审批等待、claim 重放）；适配器 A 只能从时间线表还原，
  缺的部分由 metrics 自动降级。能力差异见 `references/TEMPLATE.md` §1.4。
- 日志既不是这三种形态（例如纯自然语言总结、只有截图）→ **不要用本 skill 硬凑**，
  如实告知缺少可解析的事件数据，并说明需要哪些字段（§1.2 字段字典）。

## 步骤 2：准备 sidecar（可选，但强烈建议）

sidecar 是一个 JSON，用来补充日志里没有的信息。样板见 `scripts/example/meta.f37d00ed.json`。
不给 `--meta` 也能跑，只是页面信息更少、缺口更多。

| 键 | 作用 | 不给的后果 |
|---|---|---|
| `run` | id / title / kind / taskId / roomId / commit / version / outcome | 页头只剩 run 短 id |
| `meta.trustBoundary` | 数据来源与可信边界说明 | 页脚少一条口径声明 |
| `meta.wasteItems` / `meta.wasteDetail` | 人工确认的浪费项明细 | 只用规则自动识别的浪费项 |
| `phaseLabels` / `worksLabel` / `members` | 阶段、work、成员的中文标签 | 图上显示原始 id |
| `toolStageTotals` / `toolClaimStats` | 工具管线聚合口径（时间线无三段拆分时） | 工具节降级为端到端耗时 |
| `history` | 同任务历史 run 的对比行（**列表**，恰好一行 `current=true`） | §09 历史趋势整节跳过 |
| `cost.unitPrices` / `cost.cacheReadFactor` | 模型单价与缓存折扣 | 页面不输出任何金额，只给 token 结构 |
| `sourceEvidence` | 结论对应的原始证据引用 | 结论无溯源链接 |
| `overrides.metrics` / `overrides.narrative` | 口径差异披露 / 措辞覆盖 | 无 |

合并语义：`run`、`meta` 浅合并（sidecar 优先，`null` 不覆盖已有值）；
`phases`/`events`/`history`/`cost`/`sourceEvidence`/`overrides` 整体替换；`worksLabel`/`members` 按 id 打补丁。

> `history` 里本次 run 那一行必须与契约算出的数字一致，否则校验器会以
> `HIST-CUR-*` 报错拦下——这是故意的，别为了过门禁去改契约。

## 步骤 3：跑一键流水线

```bash
SKILL=<本 skill 根目录>     # 安装后 /home/sandbox/workspace/skills/agents-run-visual-analysis

bash $SKILL/scripts/run.sh \
     --timeline <原始日志.md> \
     --meta     <sidecar.json> \
     --date 2026-11-20 --tz +08:00 \
     --out /home/sandbox/workspace/files/viz/run-<短id>.html
```

四步依次是：适配（→ 契约 JSON）→ 校验（结构 + 一致性交叉对账）→ 渲染（单文件 HTML）→ 自检。
`--help` 看全部参数。产物固定三个：`<base>.html`、`<base>.contract.json`、`<base>.qa.json`。

分步调试（出错时定位更快）：

```bash
export PYTHONDONTWRITEBYTECODE=1
S=$SKILL/scripts
python3 $S/adapters/from_timeline_md.py --in run.md --out /tmp/input.json --meta meta.json --date 2026-11-20
python3 $S/core/validate.py /tmp/input.json          # 退出码 0 才继续，输出 error/warning/note
python3 $S/viz/build.py --in /tmp/input.json --out /tmp/out.html --no-validate
python3 $S/viz/qa_check.py /tmp/out.html --json /tmp/qa.json
```

`adapters/from_web_events.py` 参数同理（`--in` 而非 `--events`），另有 `--map`（字段名映射）、`--run-id`。

## 步骤 4：读输出并向用户转述

`run.sh` 的 stdout 已经给了转述所需的骨架，照实说，不要加工数字：

- 适配行：`members / works / phases / requests / tools / events / history / span / clockDrift`
- 校验行：`PASS`、error 与 warning 计数、以及 `[i]` 提示（口径差异、未提供单价等）
- 渲染行：文件大小、章节数、结论条数、建议条数与 **P1 原文**、浪费项条数、数据缺口
- 自检行：`PASS` + `mode=browser|static svg=N height=N remote=N`；`mode=static` 要说明
  「无 Playwright，字号与重叠为静态估算」

转述顺序建议：一句结论（P1）→ 关键量（span / 请求数 / token 与命中率 / 并发与加速比）→
浪费与缺口 → 产物路径。`mode=static`、`--force`、任何降级都要显式说出来。

## 步骤 5：需要定制时

| 想改什么 | 怎么改 | 边界 |
|---|---|---|
| 报告标题 | `--title "..."` | 只改页头标识行 |
| 某节措辞 | sidecar `overrides.narrative`（**追加**语义，附在规则文案之后） | 不能改数字；页脚会披露被覆盖的节 |
| 口径差异 | sidecar `overrides.metrics`（如「工具数只算 CLI 64 ≠ 端到端 72」） | 必须写清两种口径 |
| 阈值 / 新增规则 / 新增图 | 改 `scripts/core/rules.py`（`TH`、`RULES`、`SEC_BUILDERS`）、`scripts/viz/charts.py`（`CHARTS`） | 改完必须跑步骤 6 的回归；分层不许反向引用 |

## 步骤 6：交付前自检

```bash
python3 $SKILL/scripts/tests/regress.py              # 41 项断言：黄金样例 + 8 校验负例 + 5 降级 + 产物门禁
python3 $SKILL/scripts/tests/regress.py --no-browser # 无 Playwright 时退化为静态检查
```

黄金样例自带（`scripts/example/timeline.f37d00ed.md` + `meta.f37d00ed.json`），
可随时复现：6 成员 / 11 works / 4 阶段 / 83 请求 / 72 工具 / span 544.450 s / 命中率 43.85% /
加速比 1.58×。改了任何一层代码，回归必须仍是 41 通过 / 0 失败；失败就别交付。

视觉复查（可选但推荐）：用 Playwright 全页截图分片，再用 WebFetch 传本地图片路径核对
「图例符号是否真的画出来了、标签有没有压字」。DOM 检查和肉眼印象都可能漏掉绘制层问题，
只有像素级计数能确认（`qa_check.py` 的 `blankGlyphs` 就是为此加的）。

## 失败路径与降级对照

| 症状 | 原因 | 处置 |
|---|---|---|
| `契约校验未通过，已中止` + `SCHEMA Additional properties` | 契约里有非契约字段 | 删掉该字段或走适配器，别直接塞进契约 |
| `TOOL-STAGE-N` / `HIST-CUR-*` | sidecar 聚合值或历史行与契约算出的不一致 | 以契约为准修 sidecar；确认口径不同就写进 `overrides.metrics` |
| 钟点全是「—」 | 没给 `--date` | 补 `--date`（必要时 `--tz`）重跑 |
| §09 历史趋势整节跳过 | `history` 为空 | 如实说明无历史对比，或补 sidecar `history` |
| 工具节没有三段拆分 | 适配器 A 且无 `toolStageTotals` | 降级为端到端耗时，页脚已声明 |
| 页面没有任何金额 | 未提供 `cost.unitPrices` | 预期降级，不是错误；补单价可出成本节 |
| `qa_check` 报 `SVG 文本重叠` | 标签贴边或被相邻标签压住 | 调该图的标签锚点/避让逻辑（见 `charts.py` 里 `chart_hitrates` 的内外侧自适应写法），不要靠缩小字号绕过 |
| `qa_check` 报 `图例符号未被绘制` | 多列布局里用了 `text-indent` 负值悬挂缩进 | 改用 flex 悬挂缩进（`lib.py` 的 `.marks li`），这是踩过的坑 |
| `mode=static` | 环境无 Playwright | 可用，但转述时必须说明字号/重叠为静态估算 |
| `diagram-design self_check：未找到` | 同级没装 diagram-design | 可跳过，不影响其余 8 项门禁 |

## 参数速查（`scripts/run.sh`）

| 参数 | 必填 | 说明 |
|---|---|---|
| `--timeline` / `--events` / `--contract` | 三选一 | 输入形态，见步骤 1 |
| `--out` | 是 | 产物 HTML 路径，**必须可写** |
| `--meta` | 否 | sidecar JSON，见步骤 2 |
| `--date` / `--tz` | 视日志 | 还原绝对时刻；缺失则钟点显示「—」 |
| `--workdir` | 否 | 契约与 qa.json 的落盘目录，默认取 `--out` 同目录 |
| `--title` | 否 | 页头标题 |
| `--skip-qa` | 否 | 跳过第 4 道门（只在排查时用，交付不许用） |
| `--force` | 否 | 校验失败仍渲染（产物不可信，必须向用户说明） |

依赖：Python 3.9+（标准库即可跑通全链路）；`jsonschema` 缺失时结构校验降级为警告；
`playwright` 缺失时自检降级为静态估算；`Pillow` 缺失时跳过像素级符号检查。
