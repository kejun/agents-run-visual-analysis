# agents-run-visual-analysis

> 想自己看效果，用自带样例跑一遍即可：
> 
>```bash
> scripts/run.sh --timeline scripts/example/timeline.f37d00ed.md \
> --meta scripts/example/meta.f37d00ed.json --date 2026-11-20 --tz +08:00 \
>   --out /tmp/report.html
>   ```

## 在 Coding Agent 中使用（最快上手）

**第 1 步：全局安装 Skill**（装一次，所有项目可用）

方式 A（推荐）：在 Coding Agent 里直接发这句提示词，由 Agent 自己完成安装

```
全局安装该 skills <你的仓库地址>
```

方式 B：手动安装到共享 skills 目录（等价手动版）

```bash
git clone <你的仓库地址> agents-run-visual-analysis
mv agents-run-visual-analysis ~/.agents/skills/agents-run-visual-analysis
# Claude Code 用 ~/.claude/skills/agents-run-visual-analysis，Codex 用 ~/.codex/skills/agents-run-visual-analysis
```

方式 A 下 Agent 会自行 clone 到全局 skills 目录（如 `~/.agents/skills/agents-run-visual-analysis`）并确认 `SKILL.md` 就位；
若 Agent 问装到哪个客户端，回答「全部 / 默认共享目录」即可。

验证：`ls ~/.agents/skills/agents-run-visual-analysis` 能看到 `SKILL.md` 即安装成功（其他客户端看各自的 skills 目录）。

**第 2 步：输入提示词**

```
调用 agents-run-visual-analysis skills 将最新一次 run 生成报告
```

Agent 会自动完成：判定输入形态 → 适配出契约 → 四道门校验 → 渲染单文件 HTML → 产物自检，
然后把 P1 结论、关键量（span / 请求数 / token 命中率 / 并发加速比）、浪费与数据缺口告诉你，
并给出报告路径（同时生成同名 `.contract.json` / `.qa.json`）。

提示词里补齐这几项，结果会更准（不给也能跑，只是会降级）：

```
调用 agents-run-visual-analysis skills 生成报告：
日志 /path/to/run.md，日期 2026-11-20，时区 +08:00，输出到 /path/to/files/viz/
```

| 提示词里建议带上 | 为什么 |
|---|---|
| 日志/事件流路径（或直接贴内容） | 省去 Agent 猜输入形态 |
| 日期 `--date`（+ 时区） | 日志只有 `HH:MM:SS.mmm` 时，不给则钟点全是「—」 |
| 输出目录 | `--out` 必须可写；skill 安装目录是只读的 |
| sidecar（成员/阶段中文标签、历史 run、模型单价） | 不给则对应章节跳过、页面不输出金额 |

> 没有历史或单价数据时，「历史趋势」「成本」等节会整节跳过并在页脚声明数据缺口——这是设计行为，不是失败。

---

把**一次 agent run 的原始日志**变成**一份可复核的单文件 HTML 运行分析报告**。

- 固定 **12 节**结构 + **10 张内联 SVG 图** + 规则化结论 + P1..Pn 加权建议 + 浪费清单
- 输入支持三种形态：逐事件 markdown 时间线 / 原始事件流 JSONL / 已规范化契约 JSON
- 链路固定**四道门**（适配 → 契约校验 → 渲染 → 产物自检），任一门失败即中止，不会产出「看起来成功」的报告
- 所有数字只由代码算出；缺失数据一律降级为 `null` 并在页脚声明，**不猜不填 0**

完整规范（数据契约、可视化约束、报告结构、分析口径、验收门禁）见 [`SKILL.md`](SKILL.md) 与
[`references/TEMPLATE.md`](references/TEMPLATE.md)；本文件只讲**怎么用**。

---

## 目录结构

```
SKILL.md                      总体说明：流程、铁律、失败路径
references/TEMPLATE.md        规范全文：数据契约 §1 / 可视化约束 §2 / 报告结构 §3 / 口径 §4 / 门禁 §5 / 扩展 §6
scripts/
  run.sh                      一键流水线（推荐入口）
  adapters/
    from_timeline_md.py       入口 A：markdown 时间线 → 契约
    from_web_events.py        入口 B：事件流 JSONL → 契约
  core/
    validate.py               门禁 2：结构校验 + 一致性交叉对账
    metrics.py                指标计算（span / token / 并发 / 缓存 / 三段耗时）
    rules.py                  规则引擎：结论、建议、浪费项（TH / RULES / SEC_BUILDERS）
    fmt.py                    数字与时间格式化
  viz/
    build.py                  门禁 3：契约 → 单文件 HTML 渲染
    charts.py                 10 张 SVG 图（CHARTS）
    lib.py                    样式与图元（单一强调色、最小 16px）
    qa_check.py               门禁 4：产物自检（字号/越界/压字/横滚/裁剪/外链/a11y/符号绘制）
  schema/run-analysis.schema.json   JSON Schema draft 2020-12
  tests/regress.py            41 项回归断言
  example/                    黄金样例（可直接复现）
```

---

## 环境依赖

| 依赖 | 是否必需 | 缺失时的行为 |
|---|---|---|
| Python 3.9+（标准库） | 必需 | 全链路跑不通 |
| `jsonschema` | 可选 | 结构校验降级为警告 |
| `playwright` | 可选 | 产物自检降级为静态估算（`mode=static`） |
| `Pillow` | 可选 | 跳过像素级「图例符号是否真的被绘制」检查 |

macOS / Linux 均可，不依赖任何第三方 CLI。

---

## 快速开始

### 1. 判定输入形态（三选一，互斥）

| 用户给的是 | 识别特征 | 参数 |
|---|---|---|
| 逐事件 markdown 时间线 | 表格/列表，每行一个事件，含成员、耗时、token、工具名，常带 `HH:MM:SS.mmm` | `--timeline` |
| 原始事件流 | JSONL / JSON 数组，字段名形如 `web_events`、`agent-replay`、`ts`+`type`+`payload` | `--events` |
| 已规范化契约 | 顶层有 `schemaVersion`、`run`、`members`、`works`、`requests` 等键 | `--contract` |

拿不准就先 `head -5` 看原始内容。三者给了两个或一个都没给，`run.sh` 直接报参数错误。
日志不是这三种形态（纯自然语言总结、只有截图）→ 不要硬凑，缺的是可解析的事件数据。

### 2. 一键跑通（推荐）

```bash
bash scripts/run.sh \
  --timeline <原始日志.md> \
  --meta     <sidecar.json> \
  --date     2026-11-20 --tz +08:00 \
  --out      /tmp/report.html
```

### 3. 复现黄金样例（验证安装是否正常）

```bash
bash scripts/run.sh \
  --timeline scripts/example/timeline.f37d00ed.md \
  --meta     scripts/example/meta.f37d00ed.json \
  --date     2026-11-20 --tz +08:00 \
  --out      /tmp/rar-demo/report.html
```

预期输出（4 行）全部 PASS，退出码 0：

```
PASS /tmp/rar-demo/report.contract.json      error 0 · warning 0
written /tmp/rar-demo/report.html（约 165 KB）  章节 12 个 · 结论 23 条 · 建议 9 条 · 浪费项 7 条
PASS /tmp/rar-demo/report.html               mode=browser|static  svg=10  remote=1
```

样例的重算口径：6 成员 / 11 works / 4 阶段 / 83 请求 / 72 工具 / span 544.450 s / 命中率 43.85% / 加速比 1.58×。

---

## 参数速查（`scripts/run.sh`）

| 参数 | 必填 | 说明 |
|---|---|---|
| `--timeline` / `--events` / `--contract` | 三选一 | 输入形态 |
| `--out` | **是** | 产物 HTML 路径，**必须落在可写目录** |
| `--meta` | 否 | sidecar JSON（见下节） |
| `--date` / `--tz` | 视日志 | 日志只有 `HH:MM:SS.mmm` 时必填，用于还原绝对时刻；跨时区再加 `--tz ±HH:MM` |
| `--workdir` | 否 | 契约与 `qa.json` 的落盘目录，默认取 `--out` 同目录 |
| `--title` | 否 | 页头标题 |
| `--skip-qa` | 否 | 跳过门禁 4（**只在排查时用，交付不许用**） |
| `--force` | 否 | 校验失败仍渲染（产物不可信，必须向用户说明） |

`--help` 可查看全部参数。退出码：`0` 四道门全通过；`2` 参数错误或任一门失败。

> skill 安装后目录通常只读：流水线会在 `--out` 同目录写 `<base>.contract.json` 和 `<base>.qa.json`，
> 想另放用 `--workdir`。直接调 Python 脚本时先 `export PYTHONDONTWRITEBYTECODE=1`。

---

## sidecar（`--meta`）：补充日志里没有的信息

不给也能跑，只是页面信息更少、缺口更多。样板见 `scripts/example/meta.f37d00ed.json`。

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
`phases` / `events` / `history` / `cost` / `sourceEvidence` / `overrides` 整体替换；`worksLabel` / `members` 按 id 打补丁。

> `history` 里本次 run 那一行必须与契约算出的数字一致，否则校验器以 `HIST-CUR-*` 拦下——
> 这是故意的，别为了过门禁去改契约。

---

## 产物

固定三个文件：

| 文件 | 内容 |
|---|---|
| `<base>.html` | 报告本体，单文件、内联 SVG、无外部依赖（可离线打开） |
| `<base>.contract.json` | 中间契约（审计用，可复跑 `build.py --in`） |
| `<base>.qa.json` | 门禁 4 的自检明细 |

`run.sh` 的 stdout 已给出转述骨架：适配行（members / works / phases / requests / tools / events / history / span / clockDrift）、
校验行（PASS + error/warning 计数 + `[i]` 提示）、渲染行（文件大小、章节数、结论与建议条数、**P1 原文**、浪费项、数据缺口）、
自检行（`mode=browser|static`）。转述时照实说，不要加工数字；`mode=static`、`--force`、任何降级都要显式说明。

---

## 分步调试（出错时定位更快）

```bash
export PYTHONDONTWRITEBYTECODE=1
S=scripts

# 1) 适配
python3 $S/adapters/from_timeline_md.py --in run.md --out /tmp/input.json --meta meta.json --date 2026-11-20
#   或 python3 $S/adapters/from_web_events.py --in ev.jsonl --out /tmp/input.json --meta meta.json \
#            [--map 字段映射] [--run-id xxx]

# 2) 校验（退出码 0 才继续）
python3 $S/core/validate.py /tmp/input.json

# 3) 渲染
python3 $S/viz/build.py --in /tmp/input.json --out /tmp/out.html --no-validate

# 4) 自检
python3 $S/viz/qa_check.py /tmp/out.html --json /tmp/qa.json
```

---

## 回归测试

```bash
python3 scripts/tests/regress.py                # 41 项断言：黄金样例 + 8 校验负例 + 5 降级 + 产物门禁
python3 scripts/tests/regress.py --no-browser   # 无 Playwright 时退化为静态检查（40 项，跳过浏览器项）
```

改了 `core/` 或 `viz/` 任何一行，回归必须仍是 **41 通过 / 0 失败**，否则不要交付。

---

## 常见问题

| 症状 | 原因 | 处置 |
|---|---|---|
| `契约校验未通过，已中止` + `SCHEMA Additional properties` | 契约里有非契约字段 | 删掉该字段或走适配器，别直接塞进契约 |
| `TOOL-STAGE-N` / `HIST-CUR-*` | sidecar 聚合值或历史行与契约算出的不一致 | 以契约为准修 sidecar；口径确实不同就写进 `overrides.metrics` |
| 钟点全是「—」 | 没给 `--date` | 补 `--date`（必要时 `--tz`）重跑 |
| §09 历史趋势整节跳过 | `history` 为空 | 如实说明无历史对比，或补 sidecar `history` |
| 工具节没有三段拆分 | 入口 A 且无 `toolStageTotals` | 降级为端到端耗时，页脚已声明 |
| 页面没有任何金额 | 未提供 `cost.unitPrices` | 预期降级，不是错误 |
| `qa_check` 报 `SVG 文本重叠` | 标签贴边或被相邻标签压住 | 调该图的标签锚点/避让逻辑，不要缩字号绕过 |
| `qa_check` 报 `图例符号未被绘制` | 多列布局里用了 `text-indent` 负值悬挂缩进 | 改用 flex 悬挂缩进（`viz/lib.py` 的 `.marks li`） |
| `mode=static` | 环境无 Playwright | 可用，但转述时必须说明字号/重叠为静态估算 |
| `diagram-design self_check：未找到` | 同级没装 diagram-design | 可跳过，不影响其余 8 项门禁 |

---

## 定制与扩展

| 想改什么 | 怎么改 | 边界 |
|---|---|---|
| 报告标题 | `--title "..."` | 只改页头标识行 |
| 某节措辞 | sidecar `overrides.narrative`（**追加**语义，附在规则文案之后） | 不能改数字；页脚会披露被覆盖的节 |
| 口径差异 | sidecar `overrides.metrics`（如「工具数只算 CLI 64 ≠ 端到端 72」） | 必须写清两种口径 |
| 阈值 / 新增规则 / 新增图 | `scripts/core/rules.py`（`TH`、`RULES`、`SEC_BUILDERS`）、`scripts/viz/charts.py`（`CHARTS`） | 改完必须跑回归；分层不许反向引用 |
| 新输入形态 | 在 `scripts/adapters/` 加适配器，产出同一份契约 | 必须过 `core/validate.py` |

---

## 铁律（别绕过）

1. **数字只能由代码算出**。不许手写数值进 HTML，也不许用外部报告的数字覆盖模板算出的数字；
   外部结论只能改措辞与口径说明，且会在页脚披露。
2. **四道门任一失败即中止**。退出码非 0 就是没产出可信报告——如实告知失败原因，别拿半成品当结果。
   `--force` 只用于排查，用它产出的页面必须标注「校验未通过」。
3. **缺数据 = `null`，不是 0**。对应图表自动降级或整节跳过，页脚「数据缺口」必须列出。
   宁可少画一节，不可编一个数。
4. **产物必须过 `qa_check`**：最小字号 16px、无大标题、单一强调色每图 ≤2 处焦点，是硬约束不是审美偏好。
5. **绝对时刻不靠猜**：只有 `HH:MM:SS.mmm` 时必须给 `--date`，否则所有钟点如实显示「—」。
