# agents-run-visual-analysis · 模板规范 v1.0

> 把「一次 agent run 的原始日志」变成「一份可复核的运行分析报告」。
> 本文件是这套模板的**唯一规范来源**：输入契约、可视化约束、报告结构、分析口径、验收门禁都在这里定死。
> 代码实现（`core/` `viz/` `adapters/`）与本文件冲突时，以本文件为准，并同步改代码。

---

## 0. 快速开始

```bash
SKILL=<本 skill 根目录>    # 安装后形如 /home/sandbox/workspace/skills/agents-run-visual-analysis
                           # 草稿态形如 /home/sandbox/workspace/files/skills/agents-run-visual-analysis

# 入口 A：逐事件 markdown 时间线（最常用）
bash $SKILL/scripts/run.sh \
     --timeline run-f37d00ed-timeline.md \
     --meta     $SKILL/scripts/example/meta.f37d00ed.json \
     --date 2026-11-20 --tz +08:00 \
     --out /home/sandbox/workspace/files/viz/report.html

# 入口 B：原始事件流（web_events / agent-replay JSONL）
bash $SKILL/scripts/run.sh --events events.jsonl --meta meta.json --out <可写目录>/report.html

# 入口 C：已经有契约 JSON
bash $SKILL/scripts/run.sh --contract input.json --out <可写目录>/report.html
```

> **`--out` 必须指向可写目录**（用户目录或临时目录）。skill 安装后目录是只读的，
> 流水线会在 `--out` 同目录写 `<base>.contract.json` 与 `<base>.qa.json`；
> 需要另放时用 `--workdir` 指定。

`run.sh` 固定四步，**任一步失败即中止**，不会产出「看起来成功」的报告：

| 步 | 做什么 | 用的文件 | 失败后果 |
|---|---|---|---|
| 1 适配 | 原始日志 → 契约 JSON，并合并 sidecar | `adapters/from_timeline_md.py`、`adapters/from_web_events.py` | 中止 |
| 2 校验 | JSON Schema 结构 + 一致性交叉对账 | `core/validate.py` | 中止（`--force` 可强行渲染，产物视为不可信） |
| 3 渲染 | 契约 → 单文件 HTML | `viz/build.py`（内部调 `core/metrics.py` + `core/rules.py` + `viz/charts.py`） | 中止 |
| 4 自检 | 字号 / 越界 / 压字 / 横滚 / 裁剪 / 外链 / a11y / 符号绘制 | `viz/qa_check.py`，可选 `diagram-design/scripts/self_check.py` | 中止 |

调试时可分步跑：

```bash
export PYTHONDONTWRITEBYTECODE=1   # skill 目录只读时避免写 __pycache__
S=$SKILL/scripts
python3 $S/adapters/from_timeline_md.py --in run.md --out input.json --meta meta.json --date 2026-11-20
python3 $S/core/validate.py input.json                # 退出码 0 才继续
python3 $S/viz/build.py --in input.json --out out.html
python3 $S/viz/qa_check.py out.html --json qa.json
python3 $S/tests/regress.py                           # 41 项断言：黄金样例 + 负例 + 降级 + 门禁
```

依赖：Python 3.9+（标准库即可跑通全链路）；`jsonschema` 用于结构校验（缺失则降级为警告）；
`playwright` 用于浏览器实测自检（缺失则 `qa_check.py` 自动退化为静态估算，并在输出里标 `mode=static`）。

> `--date` 不是可选项：时间线只记录 `HH:MM:SS.mmm`，不给日期就无法还原绝对时刻，
> 页面所有钟点会如实降级为「—」（不猜、不编）。

---

## 1. 输入数据结构要求

输入是一份**契约 JSON**（`schema/run-analysis.schema.json`，`schemaVersion: "1.0"`）。
原始日志不直接喂给渲染器：先由适配器规范化成契约，再由校验器把关。

### 1.1 四条硬规则（违反即校验失败）

| # | 规则 | 为什么 |
|---|---|---|
| 1 | **时间一律是「相对 run 起点的秒」**（number，起点 = 0）。墙钟字符串（`clock` / `startedAt`）只用于展示，不参与计算 | 避免时区、跨天、毫秒舍入累积误差；`相对(s)` 与墙钟列可交叉校验（容差 0.06 s） |
| 2 | **缺数据写 `null`，绝不用 `0` 顶替** | `0` = 实测为零（命中率为 0），`null` = 日志未记录（命中率不可比）。两者混用会让「缓存失效」和「没有缓存字段」变成同一句话 |
| 3 | **token 是非负整数，且 `input` 已包含 `cacheRead`**；比率一律是 0–100 的百分数（不是 0–1 小数） | 全价输入 = `input − cacheRead`；命中率 = `cacheRead / input`。口径写死，任何一层都不许另算一套 |
| 4 | **每个结论可回溯**：明细行带 `seq`（原始事件序号），机制类解释带 `sourceEvidence[].ref`（文件:行号 / 事件名） | 报告里「为什么」这一层必须能点开看到证据；没有 ref 的解释只能以「假设」措辞出现 |

### 1.2 顶层结构

| 键 | 类型 | 必填 | 用途 | 缺失影响 |
|---|---|---|---|---|
| `schemaVersion` | string | ★ | 契约版本，固定 `"1.0"` | 校验直接失败 |
| `run` | object | ★ | 本次运行的身份与总时长 | 校验直接失败 |
| `members` | array | ★ | 执行者（agent / 人）名录，泳道图的行 | 校验直接失败 |
| `phases` | array\|null | | 阶段切分（§02 的对照维度） | 可由 `works[].kind` 聚类推断；推不出则 §02 降级 |
| `works` | array\|null | | work item（任务分片）名录，§03 的条 | §01 泳道只剩请求/工具标记，§03 整节跳过 |
| `requests` | array\|null | | 逐次模型请求（token / 耗时 / 模型） | §04 §05 §07 §08 全部降级 |
| `tools` | array\|null | | 逐次工具调用（耗时 / 成败 / 三段拆分） | §06 整节跳过 |
| `events` | array\|null | | 显式关键时点 | §10 由 metrics 从 phases/works/requests 自动生成（14 个节点级别） |
| `history` | array\|null | | 历史 run 对照（≥2 条才有趋势） | §09 整节跳过 |
| `cost` | object\|null | | 模型单价与折扣假设 | 页面不输出任何金额，只给 token 结构 + 折扣敏感性 |
| `sourceEvidence` | array\|null | | 机制类解释的证据（代码行 / 事件名） | 相关结论降级为「假设」措辞 |
| `overrides` | object\|null | | 口径差异声明与文案覆盖 | 与他人口径不一致时无法并列披露 |
| `meta` | object | | 数据来源、信任边界、聚合口径 sidecar | 页脚无法声明「哪些数字来自实测、哪些是推断」 |

### 1.3 字段字典

**`run`**（★ = 必填）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` ★ | string | run 短标识，如 `f37d00ed` |
| `spanSeconds` ★ | number | 墙钟总秒数 = `endedAt − startedAt` |
| `startedAt` ★ / `endedAt` ★ | string\|null | 首/末事件墙钟（含时区）。`null` = 日志没有日期，页头退化为相对时间并声明缺口 |
| `title` | string\|null | 人类可读任务名 |
| `kind` | string | `squad`=多成员协作，`single`=单 agent；影响泳道图与并发叙述 |
| `taskId` / `roomId` | string\|null | 外部系统标识，只作展示（页头会截断成 `task:b3e-…02a5`） |
| `commit` / `dirty` | string\|null / bool\|null | 被测代码版本，用于「同一份代码不同配置」的对照声明 |
| `version` | object\|null | 组件版本键值对，如 `{"team":"team-v3","tools":"tools-v3"}` |
| `outcome` | object\|null | 交付结果：`submitted` / `published` / `checked`。**`checked` 缺失会触发 `no-check` 规则** |

**`members[]`**（★ = 必填）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` ★ | string | 必须与 `requests/tools/works[].member` 一致 |
| `label` | string\|null | 展示名，缺省用 `id`（页面上形如 `B（协助）`） |
| `role` | string\|null | `facilitator` / `owner` / `builder` / `reviewer`，决定泳道排序与叙述措辞 |
| `model` | string\|null | 主用模型别名 |
| `kind` | string | `agent` / `human`（人参与时利用率口径不同） |
| `order` | integer\|null | 泳道顺序，缺省按 `id` 字典序 |

**`phases[]`**（★ = 必填）

| 字段 | 类型 | 说明 |
|---|---|---|
| `label` ★ / `start` ★ / `end` ★ | string / number / number | 阶段名与区间（相对秒） |
| `index` | string\|null | 序号字形 `①②③④`，缺省自动生成 |
| `concurrency` | integer\|null | 并行成员数；缺省由区间重叠计算。用于「N 人无任务」类叙述 |
| `kinds` | array\|null | 该阶段活跃的 work kind，用于阶段命名与推断 |

> 阶段必须**互不重叠**且**首尾相接**（缝隙 ≤ 1 s）。请求与工具按「最近阶段」唯一归属，
> 因此 Σ 阶段的 token / 请求数 / 工具数必须**精确等于**全 run 总量（校验器 `PHASE-*` 系列硬门禁）。

**`works[]`**（★ = 必填）

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` ★ / `member` ★ / `start` ★ / `end` ★ | | 如 `E1:assistance:2`；`member` 必须能在 `members[].id` 找到 |
| `shortId` | string\|null | 去前缀展示名，如 `assistance:2` |
| `label` | string\|null | 业务含义，如「文档 1」；缺失时页面只显示 `shortId` |
| `kind` | string\|null | `interpretation` / `assistance` / `discussionSummary` / `owner` / `check`…；**阶段推断依赖它** |
| `phase` | string\|null | 所属 `phases[].id` |
| `note` | string\|null | 补充说明，如「19 次 OCR」 |
| `accepted` | boolean\|null | 是否被接收；`false` 会进入浪费项候选 |

**`requests[]`**（★ = 必填）

| 字段 | 类型 | 说明 |
|---|---|---|
| `member` ★ | string | 归属成员 |
| `start` / `end` / `dur` | number\|null | 发起时刻、usage 落库时刻、耗时秒。**有 `end` 时可省 `dur`**；三者全缺则该行不参与延迟与并发计算 |
| `input` / `cacheRead` / `output` | integer\|null | 输入总量（含命中）/ 命中前缀 / 输出。`cacheRead=null` ⇒ §08 整节降级 |
| `model` / `provider` | string\|null | 模型别名（分模型聚合）/ 网关域名（判断是否支持 `prompt_cache_key`） |
| `attempt` | string\|null | 成员内第几次请求，如 `model:4`；`__initial_reserved_request__` 表示冷启动预留请求 |
| `coldStart` | boolean\|null | 是否冷启动（触发 `cold-start` 规则：重发的全价输入即浪费量） |
| `ok` | boolean\|null | 失败请求计入浪费 |
| `work` / `seq` / `note` | | 关联 work、原始事件序号、备注 |

**`tools[]`**（★ = 必填）

| 字段 | 类型 | 说明 |
|---|---|---|
| `member` ★ | string | 归属成员 |
| `kind` | string\|null | `cli` = 落本地进程（参与三段管线分解）；其余（`http` 等）单列为「内置抓取」 |
| `start` / `end` / `dur` | number\|null | `dur` 是**端到端**秒数（含审批与 prepare） |
| `stage` | object\|null | `{prepare, run, result}` 三段拆分（秒）。三段和应 ≈ `dur`；缺失时退回 `meta.toolStageTotals` 聚合口径，再缺则 §06 只画单条 |
| `claims` | integer\|null | 被 `local.claimed` 领取的次数；**>1 即审批重放**（`approval-replay` 规则） |
| `prepares` | integer\|null | 重复 prepare 次数 |
| `approvalWait` | number\|null | 人工审批等待秒数（`approval-wait` 规则） |
| `tool` / `cmd` / `target` | string\|null | 工具名 / 命令或 URL 原文（截断 200 字符）/ 结果标记 |
| `ok` | boolean\|null | `false` = 沙箱或命令失败，触发 `tool-failures` 浪费项 |

**`events[]`**（可选，缺省自动生成）：`at`★、`text`★、`clock`、`kind`（`milestone`/`ok`/`warn`/`fail`，决定圆点样式）、`detail`、`elapsed`。

**`history[]`**（可选）：`run`★、`date`、`commit`、`current`（是否本次 run，缺省按 `run.id` 匹配推断）、`wall`、`requests`、`tools`、`works`、`input`、`hitRate`（百分数，`null`=该 run 未上报缓存字段）、`freshInput`、`output`。
> `current=true` 的行必须与本页重算数字**逐项一致**（校验器 `HIST-CUR-*`）；口径不同（如工具数只算 CLI）必须在 `overrides.metrics` 披露。

**`cost`**：`currency`、`unitPrices`（如 `{"deepseek-v4.1":{"input":0.14,"cacheRead":0.014,"output":0.28}}`）、`cacheReadFactor`（折扣 k 的假设区间，用于画敏感性而非下结论）。

**`sourceEvidence[]`**：`id`★（被 rules 引用）、`ref`★（文件:行号 / 事件名 / 文档路径）、`kind`、`text`。

**`overrides`**：`narrative`（按章节 id 覆盖**措辞**）、`metrics`（口径差异并列声明，每项含 `name/templateValue/reportValue/scope/resolution`）、`recommendations`、`sectionOrder`。
> **覆盖只改措辞与口径披露，永远不改数字**：页面上的数字只能来自 metrics 重算。

**`meta`**（sidecar 合并进来的非规范化信息）：`source`、`parser`、`generatedAt`、`rawEventCount`、`eventCount`、`trustBoundary[]`（原样进入页脚缺口清单）、`derived`、`timelineRef`、`pairingNote`、`clock`、`crossChecked`、`phasesInferred`、`phaseLabels`、`worksLabel`、`toolStageTotals`、`toolClaimStats`、`wasteDetail`、`wasteItems`、`risks`、`modelHistory`。

### 1.4 数据来源映射（适配器能力矩阵）

| 契约字段 | 适配器 A `from_timeline_md.py`（人可读时间线表） | 适配器 B `from_web_events.py`（原始事件流 JSONL） |
|---|---|---|
| `requests` 全字段 | ✓ 从 `🤖 模型请求` 行解析 `attempt model 16.4s in=… cr=…(68%) out=…` | ✓ 从 request/response 事件对配对 |
| `tools` 基本字段 | ✓ 从 `🔧 工具调用` 行解析 `cmd → target 5.4s [⚠️FAIL]` | ✓ |
| `tools.stage` 三段拆分 | ✗ 时间线只有端到端耗时 → 需 `meta.toolStageTotals` 聚合口径 | ✓ B 的核心优势（prepare / run / result 三事件齐全） |
| `tools.claims` / `approvalWait` | △ 只有 `🔐 审批请求/决定` 行时可数 | ✓ |
| `works` / `phases` | ✓ `▶ 开始 work` / `⏹ work 完成`；`phases` 由 `works[].kind` 聚类推断（`meta.phasesInferred=true`） | ✓ |
| `run.*` 元数据、`history`、`cost`、`sourceEvidence`、`works[].label` | ✗ 必须走 `--meta` sidecar | ✗ 同样需要 sidecar |
| 事件名/字段名变体 | 固定 7 列表格，列序不可变 | `EVENT_MAP`/`FIELD_MAP` 候选匹配，可 `--map map.json` 覆盖；匹配不到的计入 `meta.derived.ignoredEvents` 并在页脚声明 |
| 配对不上的开始/结束事件 | 不适用 | 计入 `unpaired` 并声明缺口，**绝不猜测时长** |

### 1.5 缺项 → 降级矩阵

判据在 `core/metrics.py: availability()`；降级由 `viz/build.py` 执行（整节不渲染），并在页脚「缺口与风险」逐条声明。

| 缺什么（判据） | 降级范围 | 页脚声明文案 |
|---|---|---|
| `works` + `requests` + `tools` 全空 | §01 甘特 | 缺 works / requests / tools，无法画泳道 |
| `phases` 空且无法从 `works[].kind` 推断 | §02 阶段对照 | 缺 phases 且无法从 works 推断 |
| `works` 空，或 requests/tools 全空 | §03 work 构成 | 缺 works 或请求/工具明细 |
| 所有 `requests[].dur`/`end` 为 null | §04 延迟分布 | 请求无耗时字段（dur/end 均缺） |
| `input` 或 `output` 全为 null | §05 档位错位、§07 token 结构 | 请求缺 input/output token |
| `tools` 空或全无耗时 | §06 工具管线 | 缺工具调用或工具无耗时 |
| `cacheRead` 全为 null | §08 命中率 + 平台期（整节） | 日志未记录 cacheRead，缓存命中率与平台期分析整体跳过 |
| `cacheRead` 有但无成员 ≥5 次请求 | 仅 §08b 平台期曲线 | 没有任何成员有 ≥5 次请求可画逐请求曲线 |
| `history` 中带 `wall` 的行 < 2 | §09 历史对比 | 历史 run 少于 2 条（或无墙钟值） |
| `cost.unitPrices` 缺失 | 全页不出现金额 | 缺模型单价，页面不输出任何金额，只给 token 结构与折扣敏感性 |
| `run.startedAt` 为 null（没给 `--date`） | 所有钟点显示「—」，时间轴退化为相对秒 | 页头时间行显示 `— — → —`，不猜日期 |
| `members` 只有 1 个 | 并发/车队利用率类规则不触发（`multiMember=false`） | 单 agent run，不输出「N 人无任务」类结论 |

> 混合口径（部分请求有 `cacheRead`、部分没有）不会被静默平均：校验器给 `MIXED-CACHE` 警告，
> 要求在 `meta` 或 `overrides` 中说明覆盖范围。

---

## 2. 可视化要求

风格定调：**极简技术风**——白底浅色、信息密度高、零装饰。所有实现细节集中在 `viz/lib.py`（设计令牌 + 图元 + CSS）与 `viz/charts.py`（10 张图）。

### 2.1 设计令牌（唯一取值来源，禁止在图里写死颜色）

| 令牌 | 值 | 用途 |
|---|---|---|
| `--paper` | `#ffffff` | 页面底色（纯白，不用灰底卡片） |
| `--panel` | `#fafaf9` | `code` 底色、极浅衬底 |
| `--ink` | `#1b1f2a` | 正文、主数据系列（实心墨条） |
| `--muted` | `#4c5568` | 次级数据系列、说明文字 |
| `--soft` | `#69708a` | 轴标签、注释、第三系列 |
| `--rule` / `--rule2` | `rgba(27,31,42,.13)` / `.28` | 1 px 发丝线 / 分隔线 |
| `--grid` | `rgba(27,31,42,.07)` | 网格线（必须比 rule 更淡） |
| `--accent` | `#bf4520`（锈红） | **唯一强调色**，含 `--accent-8/14/30` 三档透明衬底 |
| `--sans` | Geist, Noto Sans SC, PingFang SC… | 正文 |
| `--mono` | Geist Mono, ui-monospace… | 所有数字、标识、轴标签 |

字体：远程只允许一个链接 `fonts.googleapis.com/css2`（Geist + Geist Mono），中文字体走系统栈。

### 2.2 硬性约束（每条都有自动检查）

| # | 约束 | 强制方式 |
|---|---|---|
| 1 | **最小字号 16px**，含 SVG 内 `<text>` | `qa_check.py` 用浏览器实测 computed font-size；`lib.T()` 默认 16，不接受更小值 |
| 2 | **无大标题**：顶部用 mono 标识行（`.hdr .id`）+ 元信息条（`.meta`）+ 一句导语（`.lede`）代替 H1 | 模板不生成 `<h1>`；章节标题是 `<h2>` 带 `.ix` 序号 |
| 3 | **单文件 HTML**：CSS 内联、图表内联 SVG，无 JS、无图片、无构建 | `qa_check.py` 外链白名单只放 `fonts.googleapis.com` |
| 4 | **无阴影、圆角 ≤6px、线宽 1px 发丝线** | `lib.CSS` 中无 `box-shadow`；圆角令牌固定 |
| 5 | **所有图 viewBox 宽 1440**，容器 `.fig{overflow-x:auto}` + `svg{min-width:1440px}` | 保证窄屏时字号不被等比缩小（宁可横向滚动，也不缩小文字） |
| 6 | **强调色预算：每张图 ≤2 处焦点** | 见 2.3；焦点之外的系列一律用 ink/muted/soft 灰阶 + 斜纹 |
| 7 | **SVG 可访问性**：`role="img"` + `aria-labelledby="<slug>-t <slug>-d"` + `<title>` + `<desc>`，id 必须带 slug 前缀 | `qa_check.py` 第 7 项检查 + `diagram-design/self_check.py` |
| 8 | **不出现页面级横向滚动**（只有 `.fig` 内部可滚） | `qa_check.py` 比较 `body.scrollWidth` 与 `clientWidth` |
| 9 | **图例符号必须真的被画出来**（不能只有布局框） | `qa_check.py` 逐元素截图统计非背景像素，少于 6 px 判失败；悬挂缩进禁用负 `text-indent`（见 §2.5 第 6 条） |

### 2.3 强调色预算

锈红 `--accent` 只用于「这一页最想让你看的那一两处」：

- §01 甘特：最长单次请求条 + 最长空闲块标注；
- §02 阶段对照：墙钟占比最大的阶段；
- §04 延迟：长尾 4 个点的标注引线；
- §05 档位错位：产出占比最高的那一档；
- §07 token：输出段（占比极小但最关键）；
- §08 命中率：全 run 参考虚线 + 上一 run 对照标记；
- §09 历史：本次 run 的点与涨跌幅；
- §11/§12：P1 建议卡片边框。

超过预算的做法（禁止）：给每个系列上色、用渐变、给柱子描边、把注释全部标红。
灰阶 + 斜纹（`HATCH`）承担「区分系列」的职责，颜色只承担「指出重点」的职责。

### 2.4 图表选型表

| 节 | 数据形态 | 图型 | 编码通道 | 为什么是它 |
|---|---|---|---|---|
| 01 | 6 成员 × 11 work × 83 请求 × 72 工具，带时间轴 | **泳道甘特**（等比时间轴） | y=成员泳道，x=相对秒，实心墨条=请求，斜纹条=工具，浅底圆角块=work，淡斜纹区=空闲，阶段带在顶部 | 「串行还是并行」只能靠真实时间轴看出来；任何聚合图都会掩盖 4 段严格串行 |
| 02 | 4 阶段 × 3 个份额（墙钟/输入/输出） | **三系列水平条**（每阶段一行） | 行=阶段，条长=百分比，三条并列 | 份额错位（时间 42% vs 输出 9%）需要同一行内直接对比 |
| 03 | 11 个 work 的墙钟构成 | **堆叠水平条**（模型/工具/其它）+ 右侧事实标注 | 条长=墙钟秒，段=时间性质 | 回答「这个 work 的时间到底花在模型还是工具」 |
| 04 | 83 次请求的耗时分布（0.9–156 s，跨两个量级） | **√ 刻度散点/条**（每点一次请求） | x=√耗时，y=成员，颜色=输出档位 | 双峰分布用直方图会被长尾压平；√ 刻度让 1 s 和 156 s 同屏可读 |
| 05 | 4 个输出档位的输入份额 vs 输出份额 | **哑铃图**（dumbbell） | 两点=输入%/输出%，连线=错位幅度 | 「22% 的请求产出 85% 的输出」本质是两个份额的差，哑铃图直接画差值 |
| 06 | 工具端到端时间的三段拆分 + 内置抓取 | **单条堆叠 + 引出标注**（两行：CLI / 内置） | 段=prepare/run/result，标注=各段秒数与占比 | 只有 2 个类别，画柱状图浪费空间；重点是「54% 不在执行」 |
| 07 | token 结构（命中/全价/输出）+ 按成员拆分 | **总量条 + 成员行**（斜纹=命中，实心=全价，红=输出） | 条长=token 数 | 33.8:1 的输入输出比必须用同一尺度并列才震撼 |
| 08 | 命中率分层（全 run/阶段/模型）+ 逐请求曲线 | **a. 水平条对照** b. **双面板折线**（平台期） | a: 条长=命中率；b: x=第 n 次请求，y=token，两条线=输入/命中 | a 回答「谁低」，b 回答「为什么低」（命中量封顶 = 前缀缓存失效） |
| 09 | 4 次 run × 3 个指标 | **三面板折线**（墙钟 / 命中率 / 全价输入） | x=run 序，y=指标，本次 run 用强调色 | 趋势必须与本次 run 同尺度对照；缺值画虚线 + 「未上报」 |
| 10 | 14 个关键时点 | **竖向时间线**（左钟点 + 右事件，圆点表性质） | 圆点样式=milestone/ok/warn/fail | 表格已够，不需要图 |
| 11 | 7 个浪费项 | **三列表格**（浪费项 / 实测量 / 影响） | — | 每项都要给出可核对的数字，表格比图更诚实 |
| 12 | 9 条建议 | **卡片网格**（P1 高亮） | 排序=预期收益权重 | 决策者只看 P1；其余按权重降级排列 |

### 2.5 参数化纪律（决定能否稳定复用）

1. **图里不许出现任何写死的数字或文案**：所有数值来自 `M`（metrics），所有句子来自 `R`（rules），
   `charts.py` 的函数签名固定为 `(M, RU, doc) -> (svg_html, facts)`。
   > 命名约定：规则层参数叫 `RU`，因为 `lib.R()` 是画矩形的图元，`R` 会遮蔽它。
2. **几何量随数据自适应**：`H = y0 + n*row_h + pad`（n = 成员数 / work 数 / 阶段数 / 面板数），
   刻度用 `lib.ticks()`（nice step：1/2/2.5/3/5/6/10 × 10^k），
   比例尺用 `sc = 可用宽 / max(值)`。黄金样例下高度必须复现：452/348/540/404/362/296/486/362/400/384。
3. **标注防碰撞五条规则**（已在 §03/§06/§08/§09 踩过的坑，写死为纪律）：
   - 文本宽度用 `lib.est_w()` 估算（CJK 1.0em / ASCII 0.62em），起点用 `lib.fit_x()` 收进画布；
   - 右侧标注区**按最宽的一条动态留白**（`reserve = 80 + max(est_w(tail)) + 16`），不用固定值；
   - 首末数据点的数值标注**朝面板内侧靠**（`start` / `end` 锚定），避免压住 Y 轴刻度或画出右缘；
   - 落在轴线上的点（如命中率 0%），标注**翻到点上方**；
   - 多段引出标注按 `prev_end + 14` 顺次排开，并在超宽时改为右对齐。
4. **`facts` 回填机制**：图在渲染时才知道的几何量（如 §01 的 `1 s ≈ 2.33 px`）通过 `facts` 返回，
   由 `build.py` 替换章节 `tag` / `sub` / `notes` 里的 `{pxsec}` 占位符。文案层不许自己算像素。
5. **画不出来就整张不画**：`charts.render()` 按 `M['availability']` 跳过；`build.py` 按同一开关跳过整节，
   并把跳过原因追加到页脚缺口清单。**禁止**画空坐标系、禁止用 0 填充缺失系列。
6. **悬挂缩进用 flex，不用负 `text-indent`**：图例（`.marks`）在多栏容器里若用
   `padding-left:34px + text-indent:-34px`，Chromium 会把行首图形符号画到布局框**左侧 34px 之外**——
   第一栏的符号被裁掉（完全不可见），第二栏的符号错位到栏间距里，而 `getBoundingClientRect()`
   仍报告正常坐标，**布局类检查抓不到**。已改为 `li{display:flex;gap:8px}` + `i{flex:0 0 26px}`。
   教训：涉及「符号/色块是否真的画出来」的验收，必须做**像素级**核对
   （统计目标色像素数并按元素定位），不能只看 DOM 布局与视觉模型的整体印象。

---

## 3. 报告结构

页面骨架固定为 **头部 → 12 节 → 页脚**，节序由 `core/rules.py: SECTIONS` 定义，
`build.py` 只按 `R['order']` 装配，**不得增删或重排**（要改顺序请改 `overrides.sectionOrder` 并同步本表）。

```
.wrap
├── .hdr      > .id（mono 标识行）+ .ts（时间行）      ← 代替 H1
├── .lede     一句导语（含四个必答问题）
├── .meta     6 项元信息条（TASK / ROOM / WINDOW / COMMIT / VERSION / OUTCOME）
├── .stats    8 个统计块（.stat，其中 ≤2 个 .focal）
├── h2 + .sub + .fig + .marks + .note   × 12 节
└── .ft       > .gap 两栏（口径与配对 / 缺口与风险）+ 数据来源行
```

### 3.1 头部

| 元素 | 内容规范 | 黄金样例 |
|---|---|---|
| `.hdr .id` | `run analysis · **run:<短id>** · <任务名>`，强调色只给 run id | `run analysis · run:f37d00ed · 11 月 20 日 17:10 月度报告` |
| `.hdr .ts` | `<日期> <起钟点> → <止钟点> · <墙钟> s · <kind>`；无绝对时刻则整段显示 `— — → —` | `2026-11-20 17:10:33.187 → 17:19:37.637 · 544.45 s · squad` |
| `.lede` | 一段话交代：结果状态 + 规模三件套（work/请求/工具）+ 数据来源与规范化条数 + **四个必答问题** + 「缺失标注为缺口，不做推测」的承诺 | 见 `example/` 渲染结果 |
| `.meta` | 固定 6 项，全 mono；长 id 用 `shortid()` 截断成 `task:b3e-…02a5` | TASK / ROOM / WINDOW / COMMIT / VERSION / OUTCOME |
| `.stats` | 固定 8 块，`n` 是大数字、`k` 是口径说明；**最多 2 块标 focal**（强调色），选取规则见下 | 9:04.5 / 11 / 83 / 72 / 1.58× / 4.25 M / **43.85%** / **42.0%** |

focal 选取规则（`rules.build_header`）：① 缓存命中率（若可算）② 独占墙钟最多的阶段占比。
这两块正是全篇结论的落点（缓存低 + 串行结构），其余统计块一律灰阶。

### 3.2 十二节

| ix | key | 标题句式（`主题：结论`，由 rules 生成） | 图 | 必答问题 | 降级 |
|---|---|---|---|---|---|
| 01 | `gantt` | 泳道甘特：四段严格串行，没有一段重叠 | 泳道甘特 | 时间花在哪：串行还是并行？空闲在哪？ | 无 works+requests+tools |
| 02 | `phaseShares` | 阶段对照：时间份额与 token 份额错位 | 三系列水平条 | 哪个阶段吃时间、哪个阶段吃 token？ | 无 phases |
| 03 | `workBars` | work item 构成：模型时间主导，负载按份数切分失衡 | 堆叠水平条 | 单个 work 的时间是模型还是工具？分片是否均衡？ | 无 works |
| 04 | `latency` | 调用延迟分布：83 次请求的双峰 | √ 刻度散点 | 慢请求是普遍现象还是长尾？ | 无 dur |
| 05 | `buckets` | 档位错位：22% 的请求产出 85% 的输出 | 哑铃图 | 输入 token 花在哪类请求上？值不值？ | 无 input/output |
| 06 | `toolpipe` | 工具管线：253 秒里有 54% 不是在执行 | 单条堆叠 + 引出标注 | 工具时间花在执行还是调度/审批？ | 无工具耗时 |
| 07 | `tokens` | token 结构：33.8 : 1 的输入输出比 | 总量条 + 成员行 | token 花在哪：谁在重发上下文？ | 无 token |
| 08 | `cache` | 缓存命中率：43.85%，且命中量有平台期 | a 分层条 + b 双面板折线 | 缓存为什么低？是策略问题还是结构问题？ | 无 cacheRead（b 另需 ≥5 次请求） |
| 09 | `history` | 历史对比：墙钟 −58%，全价输入 +13% | 三面板折线 + 明细表 | 相比之前几次 run，改了什么、代价是什么？ | 有效历史 <2 条 |
| 10 | `timeline` | 关键时点 | 竖向时间线 | 什么时候发生了什么（可回溯到事件）？ | 无可用时刻 |
| 11 | `waste` | 可量化的浪费项 | 三列表格 | 浪费了多少（可核对的数字）？ | 无可量化浪费项 |
| 12 | `options` | 建议：按预期收益排序 | 卡片网格（P1 高亮） | 先改哪一条？ | 无触发的建议 |

标题里的数字随数据变化，**标题也是 rules 生成的文案**，`build.py` 不许自己拼。

### 3.3 节内结构

```html
<h2><span class="ix">01</span>泳道甘特：…<span class="tag">横轴 1 s ≈ 2.33 px · …</span></h2>
<p class="sub">…口径说明…</p>
<div class="fig"><svg viewBox="0 0 1440 H" role="img" aria-labelledby="gantt-t gantt-d">…</svg></div>
<ul class="marks"><li><i>■</i><b>实心墨条</b> 一次模型请求…</li>…</ul>   <!-- 图例，仅 §01 -->
<p class="note">…结论段（首段带强调色左边框，后续段 .plain）…</p>
```

- `.tag`：右上角 mono 小字，放**读图所需的尺度信息**（如 `1 s ≈ {pxsec} px`），占位符由图的 `facts` 回填；
- `.sub`：一句话交代口径（分母是什么、按什么排序、颜色代表什么）；
- `.marks`：图例，字形（`■▨▢░◆`）+ 粗体名词 + 解释，由 `build.split_mark()` 拆成 `<i>/<b>`；
- `.note`：结论段。每节 1–4 段，**第一段**是必答问题的正面回答（带强调色左边框），其余是支撑与反证（`.plain`）。

### 3.4 页脚

| 栏 | 内容 | 条数（黄金样例） |
|---|---|---|
| 口径与配对 | 事件配对规则、计时基准、并集口径、缓存口径、交叉校验结论、**与他人口径的差异并列披露**、验收状态 | 9 |
| 缺口与风险 | 降级章节声明、日志未记录的内容（`meta.trustBoundary`）、自动推断的内容（阶段划分、时间线节点）、不可比之处（历史 run 任务不同） | 8 |
| 数据来源行 | `数据来源：<source>（解析器 <parser>；原始事件 N 条；人可读事件 M 条；逐事件明细 <ref>）。本页所有数字均由日志逐条重算，未使用任何推测值。` | 1 |

**跳过的章节必须在「缺口与风险」里留一行**（`build.py` 自动追加），不允许静默消失。

### 3.5 文案生成规则

每条结论 = **具名阈值 + 判据 + 措辞模板** 三件套，全部在 `core/rules.py`：

- 阈值集中在 `TH`（见 §4.2）：改判定口径只改 `TH`，不改文案；改文案只改模板，不改判定；
- 触发不了的规则**不出现**（不留空话）；触发所需字段缺失时规则返回 `None`，并由 `SKIPPED` 记入页脚；
- 机制类解释必须挂 `sourceEvidence` 的 ref；没有 ref 的解释只能用「假设」措辞；
- `overrides.narrative` 按章节 id 覆盖**措辞**：值为字符串时作为一条补充结论**追加**到该节 `notes` 末尾
  （规则化结论不被删除）；值为对象时可改写 `title` / `tag` / `sub`，并用 `note` 追加补充结论。
  任何覆盖都会在页脚自动披露「§xx 结论措辞含人工覆盖（overrides.narrative）；页面数字仍由日志重算」。
- `overrides.metrics` 并列披露**口径差异**（模板重算值 vs 报告口径值 + 范围 + 结论），页脚逐条列出。
- 两者都**不许改数字**——页面上的数字只能来自 `metrics` 重算，`overrides` 里没有数字通道。

---

## 4. 分析要点

### 4.1 四个必答问题

整份报告只为回答这四个问题；每节都必须能挂到其中之一，挂不上的节不该存在。

| 问题 | 由哪些节回答 | 判定核心 |
|---|---|---|
| **时间花在哪** | §01 §02 §03 §04 §06 §10 | 关键路径 / 墙钟、阶段份额、单点长尾、工具三段拆分、空闲区间 |
| **token 花在哪** | §05 §07 | 输入输出比、档位错位（少数请求吃掉多数输入）、冷启动重发、按成员分布 |
| **缓存为什么低** | §08 §09 | 命中率分层、命中量平台期、换模型/换分区导致前缀失效、与历史 run 对照 |
| **先改哪一条** | §11 §12 | 浪费项必须可量化；建议按预期收益权重排序，P1 唯一高亮 |

### 4.2 阈值表 `TH`（唯一判定口径来源，`core/rules.py`）

| 阈值 | 值 | 含义 / 触发的规则 |
|---|---|---|
| `serialGapSec` | 0.8 s | 阶段或 work 之间超过此值的空档记为「可感知空闲」 |
| `criticalPathPct` | 95 % | 关键路径占墙钟 ≥ 此值 → `serial-structure`（串行结构主导） |
| `tailSharePct` | 20 % | 单次请求占墙钟 ≥ 此值 → `tail-request`（单点长尾） |
| `probeSharePct` | 35 % | 探测型请求（输出 < 200 tok）占比 ≥ 此值 → `probe-share` |
| `topBucketOutputPct` | 70 % | 最高输出档产出占比 ≥ 此值 … |
| `topBucketRequestPct` | 30 % | … 且请求占比 ≤ 此值 → `bucket-mismatch`（档位错位） |
| `prepareSharePct` | 40 % | 工具准备段占 CLI 总时长 ≥ 此值 → `prepare-dominance` |
| `coldStartN` | 3 次 | 冷启动请求次数 ≥ 此值 → `cold-start` |
| `coldStartInputPct` | 10 % | 或冷启动全新输入占全价输入 ≥ 此值 → `cold-start` |
| `replayRatioPct` | 15 % | 审批重放次数 / 实际执行 ≥ 此值 → `approval-replay` |
| `hitFloorPct` | 50 % | 缓存命中率低于此值 → 结构性问题（`cache-prefix`） |
| `hitDropPct` | 10 pp | 命中率相对上一次 run 下降 ≥ 此值 → `hit-drop` |
| `plateauGrowth` | 3 × | 输入增长倍数 ≥ 此值 … |
| `plateauCap` | 0.5 | … 且命中量封顶 / 最大输入 < 此值 → 平台期成立 |
| `failRatePct` | 5 % | 工具失败率 ≥ 此值 → `tool-failures` |
| `memberUtilPct` | 60 % | 成员利用率低于此值 → `idle-member:<id>`（空转） |
| `fleetUtilPct` | 50 % | 车队利用率（忙碌 / 墙钟×人数）低于此值 → `fleet-util` |
| `inputOutputRatio` | 10 | 输入输出比 ≥ 此值 → `input-ratio`（上下文重发主导） |
| `approvalWaitPct` | 1 % | 人工等待占墙钟 ≥ 此值 → `approval-wait` |
| `imbalancePct` | 10 % | 最长 work 比同阶段均值高出 ≥ 此值 → `load-imbalance` |
| `wastedFetchN` | 1 次 | 内置抓取失败次数 ≥ 此值 → `fetch-detour`（计为浪费项） |

调参纪律：**只改 `TH`，不改判据代码，也不改文案**；改完必须重跑黄金样例回归（§5.2）。

### 4.3 结论目录（23 条规则，触发才出现）

| id | 节 | 级别 | 判据（阈值来源） |
|---|---|---|---|
| `serial-structure` | 01 | warn | 关键路径 / 墙钟 ≥ `criticalPathPct` |
| `single-lane` | 01 | warn | 某阶段并发 = 1 且墙钟占比 ≥ `tailSharePct` |
| `idle-member:<id>` | 01 | ok | 成员利用率 < `memberUtilPct`（每个成员一条） |
| `idle-after:<id>` | 01 | warn | 成员收工后仍有 > `serialGapSec` 的空转尾巴 |
| `fleet-util` | 01 | warn | 车队利用率 < `fleetUtilPct` |
| `tail-request` | 04 | warn | 单次请求 / 墙钟 ≥ `tailSharePct` |
| `probe-share` | 04 | warn | 探测型请求占比 ≥ `probeSharePct` |
| `bucket-mismatch` | 05 | warn | 最高档输出占比 ≥ `topBucketOutputPct` 且请求占比 ≤ `topBucketRequestPct` |
| `load-imbalance` | 03 | warn | 最长 work 超出同阶段均值 ≥ `imbalancePct` |
| `prepare-dominance` | 06 | warn | prepare 段 / CLI 总时长 ≥ `prepareSharePct` |
| `approval-replay` | 06 | warn | 重放次数 / 实际执行 ≥ `replayRatioPct` |
| `approval-wait` | 06 | ok | 人工等待 / 墙钟 ≥ `approvalWaitPct` |
| `tool-failures` | 06 | warn | 失败率 ≥ `failRatePct` |
| `fetch-detour` | 06 | warn | 内置抓取打鉴权站点且失败 ≥ `wastedFetchN` 次 |
| `input-ratio` | 07 | warn | 输入 / 输出 ≥ `inputOutputRatio` |
| `cold-start` | 07 | warn | 冷启动次数 ≥ `coldStartN` 或冷启动全价输入占比 ≥ `coldStartInputPct` |
| `model-switch` | 07 | warn | 同一 work 内换模型且换后首请求命中 = 0 |
| `summary-reread` | 03 | warn | 汇总类 work 单次重读全部上游产出（输入远超同阶段中位） |
| `cache-prefix` | 08 | warn | 命中率 < `hitFloorPct` 且平台期成立（`plateauGrowth` + `plateauCap`）— **权重 100** |
| `cache-partition` | 08 | warn | 分供应商命中率差异显著（部分网关未生效）— **权重 95** |
| `hit-drop` | 09 | warn | 命中率比上一次 run 低 ≥ `hitDropPct` 个百分点 |
| `speed-no-saving` | 09 | warn | 墙钟下降但全价输入上升（省时间没省钱） |
| `no-check` | 10 | **fail** | `outcome` 无 `checked`，且无 check 类 work |

级别语义：`fail` = 交付合规风险（红点，进 §10 时间线末节点）；`warn` = 效率/成本问题；`ok` = 观察项（不构成建议）。

### 4.4 建议排序（§12）

- 每条建议由一条 finding 派生（`from`），按 `weight` 降序编号 P1…Pn；**只有 P1 用强调色边框**；
- 卡片四段固定：`rk`（P1）+ `ti`（做什么，动词开头）+ `sv`（预期收益，必须带可核对的量）+ `ev`（证据）+ `do`（落点：改哪个文件/配置/流程）；
- 权重口径：能直接降低**计费输入**的排最前（缓存类 100/95），其次是**墙钟**（增量汇总 70、分片 50、并行 45），
  再次是**往返次数**（审批去抖 40、沙箱指引 35、抓取绕行 30），风险类最后（强制核查 10，需产品裁决）；
- 收益必须写成「可验证的形式」：`计费输入 ≈ −58%`、`再省 ≈25.7 s`、`该段 228.4 s → 约 125.1 s`；
  **禁止**写「显著提升」「大幅优化」这类无量词表述。

黄金样例的 P1–P9：

| 编号 | 建议 | 收益 | 来源 finding |
|---|---|---|---|
| P1 | 把易变内容移到消息尾部，保住前缀缓存 | 计费输入 ≈ −58% | `cache-prefix` |
| P2 | 给所有供应商固定缓存分区 | 与上一条叠加 | `cache-partition` |
| P3 | 汇总阶段改为增量 / 分段合成 | 最多省 85.6 s 的大部分（15.7% 墙钟） | `summary-reread` |
| P4 | 并行阶段按「单位重量」而非「份数」分片 | 再省 ≈25.7 s | `load-imbalance` |
| P5 | 让主笔交付阶段并行化 | 该段 228.4 s → 约 125.1 s | `single-lane` |
| P6 | 审批重放去抖 | 去掉 17 次重复 prepare 与对应事件 | `approval-replay` |
| P7 | 把环境能力边界前置写进 tool guidance | 省 6 次往返 + 相应模型请求 | `tool-failures` |
| P8 | 鉴权站点不要再走通用抓取 | 省 16.9 s + 3 轮调用 | `fetch-detour` |
| P9 | 发布前强制一次独立核查 | 风险项，需产品侧裁决 | `no-check` |

### 4.5 浪费项口径（§11）

浪费项 = **能用日志数字量化的损失**，每项三列：`label`（是什么）/ `quant`（多少，必须带单位与出处）/ `impact`（导致什么）。
黄金样例 7 项：审批重放（86 次 claim → 81 次 prepare → 64 个进程）、工具失败（6 次 / 7.9 s）、
内置抓取绕行（3 次 / 16.9 s，返回 242 字符登录页）、work 冷启动（11 次 / 461,393 输入，命中仅 5.4%）、
换模型失去前缀（173,827 输入 / 0 命中 / 33.7 s）、汇总重读（65,850 输入 / 0 命中 / 85.6 s）、重复图片采集（1 次，同 hash）。

不许进浪费项的：无法量化的主观判断、「可能存在的重复」、「建议进一步观察」。

### 4.6 分析纪律（红线）

1. **不用 0 顶替缺失**：`cacheRead=null` 的请求不进命中率分母，也不写「命中率 0%」；
2. **不跨口径混用**：分位数、求和、并集各自口径固定并在页脚写明；与他人口径不同时**并列披露**，不悄悄改数；
3. **区间量必须用并集**（`coveredDuration`）：并发场景下求和会算出 >100% 的利用率；
4. **阶段归属唯一**：每个请求/工具只归一个阶段（最近阶段），否则 Σ 阶段 ≠ 全 run（校验器会拦）；
5. **分位数用最近秩法**（`ceil(q*n)−1`），不用插值；页面写明「最近秩法」；
6. **机制解释必须有证据**：讲「为什么」必须挂 `sourceEvidence.ref`（代码行 / 事件名），否则只能写「假设」；
7. **不推测未记录的事实**：日志没有金额就不给金额，没有日期就不给钟点，没有 check 就直说没有 check。

---

## 5. QA 门禁

四道门，全过才算产出。前三道是自动的，第四道是人工/视觉复核。

### 5.1 门 1：契约校验 `core/validate.py`

```bash
python3 scripts/core/validate.py input.json          # 退出码 0 = PASS
```

| 检查族 | 代码前缀 | 级别 | 内容 |
|---|---|---|---|
| 结构 | `SCHEMA` | error | JSON Schema draft 2020-12 全量校验（root 禁止未知字段） |
| 引用完整性 | `REF-*` | error | member / work / phase 的外键必须存在 |
| 时间域 | `TIME-*` | error | `0 ≤ start ≤ end ≤ spanSeconds`，`end ≥ start` |
| token 域 | `TOK-*` | error | 非负整数，`cacheRead ≤ input`，`fresh = input − cacheRead`，`hitPct = cacheRead/input` |
| 阶段拼接 | `PHASE-*` | error | 不重叠、Σ墙钟 = span、**Σ阶段 token/请求数/工具数 = 全 run 总量（精确相等）** |
| 成员账 | `MEM-*` | error | Σ成员 input = 全 run，利用率 ∈ [0,100]，busy/idle ≤ span |
| 并集账 | `UNI-*` `SUM-*` `SPEEDUP` | error | 独立重算区间并集与 metrics 对账；并集 ≤ 求和；speedup = Σ/并集；各并集 ≤ span |
| 延迟 | `LAT-*` | error | 用最近秩法独立重算 median/p90/p99/max，mean 允许 2 位小数舍入 |
| 分档 | `BUCKET-*` | error | Σ档位请求数 = 请求总数，Σ档位 token = 全 run token（互斥且穷尽） |
| 工具管线 | `TOOL-*` | error | prepare+run+result ≈ CLI 总时长，`stage.cliCount = tools.cliCount`，fails 计数一致 |
| 历史 | `HIST-*` | error | 恰好 1 行 `current=true`，且其 wall/requests/input/output/hitRate 与本页重算一致 |
| 可用性 | `AVAIL-*` | error | `availability` 开关必须与真实字段存在性一致（不许「有数据却说没有」） |
| 披露 | `MIXED-*` `META-*` `OVERRIDE-*` `EVIDENCE-*` | warn | 混合口径、交叉核对依据、信任边界、覆盖项字段完整性 |

> 设计要点：validate **不复用 metrics 的聚合代码**，所有交叉量（并集、分位数、分组求和）独立重算一遍。
> 两边一致才说明指标层没算错——这是「第二实现」对账，不是自证。
> 负向自测：注入 8 类错误（阶段重叠 / 命中>输入 / 幽灵成员 / span 不符 / 历史行篡改 / 非法字段 / 负时间 / 无 current 行）必须全部 exit=1。

### 5.2 门 2：产物自检 `viz/qa_check.py`

```bash
python3 scripts/viz/qa_check.py out.html --json qa.json
```

8 项检查（见 §2.2 表）：最小字号、SVG 文本越界、SVG 文本压字、页面横向滚动、容器裁剪、外链白名单、SVG a11y、
**图例符号是否真的被画出来**。

- 压字判定用**浏览器实测 getBBox** + 双条件：横向重叠 > 2px 且（纵向重叠 > 8px 或 基线间距 < 10px）——
  只靠包围盒相交会把「行距紧」误报成「压字」。
- 符号绘制核对用**逐元素截图 + 非背景像素计数**（`_blank_glyphs`）：布局框正常但符号被画到容器外时
  （见 §2.5 第 6 条），DOM 检查与视觉模型都可能放过，只有像素统计能拦住。缺 PIL 时该项自动跳过。

### 5.3 门 3：图表规范自检 `diagram-design/scripts/self_check.py`

`run.sh` 会自动向上查找该脚本；找不到则跳过（它是外部 skill，不属于本模板）。

### 5.4 门 4：视觉复核（不可省略）

```bash
# 全页截图 → 等分 6 片 → 逐片交给视觉模型复核
python3 - <<'PY'   # Playwright: viewport 1480×1100, full_page=True
PY
```

复核清单：文字重叠 / 截断 / 超框、对齐、留白异常、对比度过低、图表元素错位。
对可疑区域再拍**元素级高清图**（`device_scale_factor=2` + `element.screenshot()`）单点确认。
已知易错点（都踩过）：右侧标注被画布裁掉、轴单位压网格线、首末点数值压 Y 轴刻度、命中率为 0 的点标注压横轴刻度、多面板末点标注互相重叠。

### 5.5 数值回归（黄金样例 `example/`）

**一条命令跑完全部回归**（黄金样例 + 8 个校验负例 + 5 个降级用例 + 产物门禁，共 41 项断言）：

```bash
python3 scripts/tests/regress.py              # 浏览器实测门禁（推荐）
python3 scripts/tests/regress.py --no-browser # 无 Playwright 时退化为静态检查
```

任何改动（阈值、指标、图、文案模板）后必须全绿；手工复核单条链路时用：

```bash
bash scripts/run.sh --timeline scripts/example/timeline.f37d00ed.md \
     --meta scripts/example/meta.f37d00ed.json \
     --date 2026-11-20 --tz +08:00 --out /tmp/regress.html
# 1) 契约回归：产物 contract.json 与 example/input.f37d00ed.json 逐字段相等（generatedAt 除外）
# 2) 指标回归：下表数字全部一致
# 3) 结构回归：12 节 / 23 结论 / 9 建议 / 7 浪费项 / 9 口径 / 8 缺口
# 4) 几何回归：10 张图 viewBox 高度 = 452 348 540 404 362 296 486 362 400 384
```

| 量 | 黄金值 |
|---|---|
| 墙钟 / 成员 / work / 阶段 / 请求 / 工具 / 历史 run | 544.450 s / 6 / 11 / 4 / 83 / 72 / 4 |
| 输入 / 命中 / 输出 / 命中率 | 4,252,252 / 1,864,448 / 125,847 / 43.85% |
| 阶段墙钟 | 16.4 + 213.8 + 85.6 + 228.4（= 544.2 ≈ 墙钟） |
| 模型 Σ / 并集 / 加速比 / 忙碌占比 | 826.3 s / 523.8 s / 1.58× / 99.81% |
| 延迟 中位 / 均值 / p90 / p99（全 83 次，最近秩法） | 2.90 / 9.96 / 24.80 / 156.40 s |
| 工具端到端 / 失败 / prepare 段 | 253.0 s / 6 次 7.9 s / 127.0 s（50%） |
| 冷启动 | 11 次 / 461,393 输入 / 命中 5.4% |
| 输入输出比 | 33.8 : 1 |

已知的**口径差异**（不是 bug，由 `overrides.metrics` 并列披露）：p90/p99（全 83 次 vs 报告只取 deepseek 78 次）、
工具次数（端到端 72 vs 报告只算 CLI 64）、tesseract（26 次 / 56.1 s vs 25 次 / 53.5 s）。

### 5.6 降级用例（必须跑）

| 用例 | 输入 | 期望 |
|---|---|---|
| 小样本原始事件流 | `example/fixture-events.jsonl`（27 条合成事件，走适配器 B） | 正常出图；`plateau` / `history` / `costMoney` 标记不可用并给出原因 |
| 抹掉缓存字段 | 把所有 `requests[].cacheRead` 置 null | §08 整节跳过；页脚出现「日志未记录 cacheRead…」；`MIXED-CACHE` 不触发（全 null 属一致口径） |
| 抹掉历史 | `history = []` | §09 整节跳过；页脚声明「历史 run 少于 2 条」 |
| 不给 `--date` | 适配器 A 不带 `--date` | 所有钟点显示「—」，`run.sh` 打出 ⚠ 提示，其余照常渲染 |
| 单成员 run | `members` 只留 1 个 | 并发/车队类规则不触发，不出现「N 人无任务」 |

---

## 6. 扩展指南

四种扩展场景，每种都规定了「必须改哪些文件」。**改完必须跑 §5.5 回归**。

### 6.1 新增一条分析规则

1. `core/rules.py`：写 `def r_xxx(M, ctx)`（或 `(doc)` / `(M, doc, ctx)`，参数按名字自动注入），
   命中则返回 `[F(id, section, severity, title, quant=…, impact=…, evidence=…, waste=…, option=…, weight=…)]`，
   不命中返回 `None`；
2. 把函数加进 `RULES` 注册表；阈值加进 `TH`（**不要在函数体里写魔法数**）；
3. 若要产出建议：给 finding 带 `option=`（做什么）+ `weight=`（排序）+ `do=`（落点），`build_options` 会自动排名为 Pn；
4. 若要进浪费清单：带 `waste=`（可量化的损失）；
5. 在对应 `sec_xxx()` 里把结论织进该节 `notes`；
6. 机制类解释必须带 `evidence=<sourceEvidence.id>`，并在契约里补该证据条目。

> 容错：单条规则抛异常不会中断报告，`run_rules` 会把它降级成一条 `rule-error:<fn>` 的 warn 结论，
> 并在页面上明确写「该条结论缺席，其余章节不受影响」。

### 6.2 新增一张图

1. `viz/charts.py`：写 `def chart_xxx(M, RU, doc) -> (svg_html, facts)`；
   只用 `lib` 的图元（`T/L/R/P/C/HATCH/fig`）与 `lib.ticks/est_w/fit_x`；
2. 在 `SLUG` 里登记 slug（决定 `<title>/<desc>` 的 id 前缀），在 `AVAIL` 里登记可用性键，
   在 `CHARTS[section_key]` 里登记 `(name, fn)`；
3. 遵守 §2.5 全部纪律：几何量自适应、无写死数字文案、强调色 ≤2 处、标注防碰撞五条规则；
4. 需要回填到文案的几何量（如比例尺）放进 `facts`，并在 `rules.sec_xxx()` 的 tag/sub/notes 里用 `{key}` 占位；
5. 跑 `qa_check.py`，确认 viewBox 内无越界、无压字。

### 6.3 新增一节

1. `core/rules.py`：`SECTIONS` 里加 `(key, ix)`；写 `sec_xxx()` 产出 `title/tag/sub/notes/marks`；在 `derive()` 里装配；
2. `viz/build.py`：`SECTION_AVAIL` 里加 `key → availability 键`；若该节需要 HTML 块（表格/卡片/列表）而非图，在 `section_html()` 里加分支；
3. `core/metrics.py`：`availability()` 里加 `need(key, 判据, section, 缺口文案)`；
4. 更新本文件 §3.2 的十二节表与 §5.5 的结构回归数字（节数会变）。

### 6.4 新增一个输入适配器

1. `adapters/from_xxx.py`：输出**契约 v1.0**，遵守 §1.1 四条硬规则；
2. 时间基准：优先用最高精度的原始时刻换算相对秒，其余时刻列只做交叉校验；
3. 配对：优先关联 id（toolCallId / opId / requestId），无关联 id 才按 (成员, 类型) FIFO；
   **配不上就声明缺口，绝不猜测时长**；
4. 拿不到的信息一律走 `--meta` sidecar（`merge_meta` 已提供浅合并 + 整体替换 + 补丁三种语义）；
5. 在 `meta.parser` 写适配器标识与版本（如 `from_xxx@1.0`），在 `meta.trustBoundary` 写「原始日志未记录、因此无法还原」的内容；
6. 无法识别的事件计入 `meta.derived.ignoredEvents` 并在页脚声明；
7. 提供一个小 fixture（参考 `example/fixture-events.jsonl`）用于降级用例回归。

---

## 7. 目录结构与职责

```
agents-run-visual-analysis/                ← skill 根目录
├── SKILL.md                        ← skill 入口说明：触发场景、执行流程、参数、失败路径
├── references/TEMPLATE.md          ← 本文件：唯一规范来源
└── scripts/
    ├── run.sh                      ← 一键流水线（适配 → 校验 → 渲染 → 自检），任一步失败即中止
    ├── schema/run-analysis.schema.json ← 输入契约 v1.0（JSON Schema draft 2020-12，root 禁未知字段）
    ├── adapters/
    │   ├── from_timeline_md.py     ← A：人可读时间线表（7 列）→ 契约；含 infer_phases / merge_meta
    │   └── from_web_events.py      ← B：原始事件流 JSONL → 契约；能还原工具三段耗时、审批等待、claim 重放
    ├── core/
    │   ├── fmt.py                  ← 数字/时间/百分比格式化（唯一出口：num kfmt secs mmss pf spf shortid clock daystamp ratio）
    │   ├── metrics.py              ← 指标层：契约 → M（只做算术，不下判断、不写文案）+ availability 降级判据
    │   ├── rules.py                ← 规则层：M → R（TH 阈值 + 23 条规则 + 12 节文案 + 建议排序 + 浪费项 + 口径 + 缺口）
    │   └── validate.py             ← 校验器：结构 + 一致性交叉对账（第二实现，不复用 metrics）
    ├── viz/
    │   ├── lib.py                  ← 设计令牌 + 图元 + CSS + page/section/fig/stats/marks/note/table + ticks/est_w/fit_x
    │   ├── charts.py               ← 10 张图，签名统一 (M, RU, doc) → (svg, facts)；CHARTS 注册表 + render()
    │   ├── build.py                ← 装配器：R + charts → 单文件 HTML（只做排版，不新增数字与结论）
    │   └── qa_check.py             ← 产物自检门禁（浏览器实测 8 项，无 Playwright 时退化为静态估算）
    ├── tests/regress.py            ← 回归套件：黄金样例 + 8 校验负例 + 5 降级用例 + 产物门禁（41 项断言）
    └── example/
        ├── timeline.f37d00ed.md    ← 黄金样例原始日志（197 条逐事件时间线，适配器 A 的输入）
        ├── input.f37d00ed.json     ← 黄金样例契约（回归基准，逐字段可比）
        ├── meta.f37d00ed.json      ← 黄金样例 sidecar（run 元数据 / 历史 / 口径覆盖 / 证据 / 浪费明细）
        ├── report.f37d00ed.html    ← 黄金样例产物（164.6 KB / 12 节 / 10 图，可直接打开对照）
        ├── report.f37d00ed.qa.json ← 上例的门禁明细（8 项检查全过）
        └── fixture-events.jsonl    ← 27 条合成事件，用于适配器 B 与降级用例
```

分层依赖方向（单向，不许反向引用）：

```
adapters → 契约 JSON → core/metrics → core/rules → viz/charts → viz/build → HTML
                              ↑                        ↑
                        core/validate（对账）      viz/qa_check（对账）
```

- `metrics` 不知道页面长什么样；`rules` 不知道 SVG 怎么画；`charts` 不写文案；`build` 不算数字。
- 三层共用 `fmt.py` 做格式化，保证「同一个数字在页面任何位置长得一样」。
- 精度纪律：`metrics` 里百分比保留 6 位小数，**显示层的四舍五入只发生在 `fmt.pf/secs/num`**；
  绝不在指标层提前舍入（否则 Σ 会对不上）。

## 8. 变更记录

| 版本 | 日期 | 变更 |
|---|---|---|
| 1.0 | 2026-11-23 | 首版。从 `run:f37d00ed` 月度报告分析沉淀：契约 v1.0 + 2 个适配器 + 指标/规则/校验三层 + 10 图 12 节 + 四道门。黄金样例逐字段可复现 |
| 1.0.1 | 2026-11-23 | 加固：① 图例改用 flex 悬挂缩进，修掉「负 `text-indent` 在多栏下把符号画出容器」的隐形缺陷；② `qa_check` 新增第 8 项**像素级符号绘制核对**（含负例断言）；③ §05 档位图支持空档位（0 次请求不再崩溃）；④ §08 命中率图长条时把百分比标注移入条内，避免压右侧计数标注；⑤ 页脚去重「已降级 / 已跳过」，`plateau` 缺口归位到 §08，`overrides.narrative` 覆盖自动披露；⑥ 新增 `tests/regress.py`（41 项断言） |
| 1.0.2 | 2026-11-23 | 打包为 skill `agents-run-visual-analysis`：① 本文件移入 `references/`，代码移入 `scripts/`，入口从 `bin/run.sh` 变为 `scripts/run.sh`（`ROOT` 改为脚本所在目录）；② 全链路设 `PYTHONDONTWRITEBYTECODE=1`，安装后只读目录不会因写 `__pycache__` 失败；③ 黄金样例原始日志随包自带（`scripts/example/timeline.f37d00ed.md`），回归不再依赖外部路径；④ `--help` 补全参数说明；⑤ 新增 `SKILL.md`（触发场景 / 六步流程 / 失败与降级对照 / 参数速查） |

### 已知边界（后续版本的候选改进）

- §06 工具三段耗时在适配器 A 下只能拿聚合口径（`meta.toolStageTotals`），逐次分布不可用——页脚已声明；
- §10 时间线节点由日志边界自动生成，可能遗漏只存在于原始日志正文里的语义节点；
- 无模型单价时不给金额，只做 token 结构与折扣敏感性（`cost.cacheReadFactor`）；
- `overrides.narrative` 是「追加 + 页脚披露」，不逐句合并，也不校验人工文案里出现的数字。

