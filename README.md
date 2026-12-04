# agents-run-visual-analysis

把一次 agent run 的原始日志变成可复核的单文件 HTML 运行分析报告。支持逐事件 Markdown 时间线、JSONL 或 JSON 事件流及规范化契约 JSON。
完整样例有 12 节、10 张内联 SVG、规则化结论、优先建议和浪费清单。指标由代码重算，缺失数据按契约降级并在页脚披露。

<a name="quick-start"></a>

## 快速开始

在仓库根目录运行下面的命令。

```bash
report_dir="$(mktemp -d)"
./scripts/run.sh \
  --timeline "scripts/example/timeline.f37d00ed.md" \
  --meta "scripts/example/meta.f37d00ed.json" \
  --date 2026-11-20 --tz +08:00 \
  --out "$report_dir/report.html"
```

命令通过时会在输出目录写入 HTML、契约 JSON 和 QA JSON，并打印实际路径。
有可用的 Playwright Chromium 时做浏览器自检，否则默认做静态自检。
样例包含 6 个成员、11 个 work、4 个阶段、83 次模型请求、72 次工具调用，墙钟 544.450 秒，缓存命中率 43.85%，加速比 1.58×。

## 在 Coding Agent 中安装和调用

| 客户端 | 用户级目录 | 当前项目目录 | 显式调用 |
|---|---|---|---|
| Codex | `$HOME/.agents/skills` | `.agents/skills` | `$agents-run-visual-analysis` |
| Claude Code | `$HOME/.claude/skills` | `.claude/skills` | `/agents-run-visual-analysis` |

以下以 Codex 用户级安装为例。安装 Claude Code 时将第一行改为 `skill_parent="$HOME/.claude/skills"`。
安装当前项目时，在项目根目录将它设为表中对应的项目目录。

```bash
skill_parent="$HOME/.agents/skills"
mkdir -p "$skill_parent"
git clone https://github.com/kejun/agents-run-visual-analysis.git \
  "$skill_parent/agents-run-visual-analysis"
```

Codex 可用 `/skills` 查看技能，也可输入 `$` 选择。Claude Code 可输入 `/agents-run-visual-analysis`。
安装后用自带样例验证脚本，再用以下提示词确认客户端可调用。

```text
$agents-run-visual-analysis 用 /path/to/run.md 生成报告，日期 2026-11-20，时区 +08:00，输出到 /path/to/report.html
```

在 Claude Code 中，改用 `/agents-run-visual-analysis`。客户端也可根据请求自动选择技能。

| 自然语言提示示例 | 预期行为 |
|---|---|
| 「复盘 `/data/run-42.jsonl`，分析模型耗时和缓存命中，出一份 HTML 报告」 | 选择此技能，从事件流生成完整报告 |
| 「根据已附的 run 时间线生成一份报告，日志日期为 2026-11-20」 | 选择此技能，从时间线生成完整报告 |
| 「用一句话解释为什么 token 缓存有用」 | 直接回答简短问题 |
| 「把销售数据画成柱状图」 | 按通用图表任务处理 |
| 「把最新一次 run 做成报告」，当前会话没有日志或已指定的来源 | 先确认日志路径或来源，再生成报告 |

有可读的指定来源时，按其中可核实的运行时间选择最新一条。来源或运行身份不明确时，先向用户确认。
Agent 工作流程见 [SKILL.md](SKILL.md)，指标与格式定义见[模板规范](references/TEMPLATE.md)。

## 目录结构

```
SKILL.md                      Agent 入口：适用范围、流程、验收
references/TEMPLATE.md        契约、可视化、报告结构、指标口径、自检与扩展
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
  tests/                      黄金样例、负例、降级、产物门禁与 CLI 回归
  example/                    黄金样例（可直接复现）
```

---

<a name="environment"></a>

## 环境依赖

| 依赖 | 用途 |
|---|---|
| Bash、Python 3.9+ | 运行流水线 |
| `jsonschema` | 建议安装以启用结构校验。生成报告时缺失会记录警告，项目回归测试需要它 |
| `playwright` 与它安装的 Chromium | 浏览器实测布局。默认在不可用时回退到静态，`--require-browser` 则要求此检查通过 |
| `Pillow` | 浏览器自检中的像素级图例检查。缺失时跳过该项 |

安装结构校验和测试依赖。

```bash
python3 -m pip install jsonschema
```

需要浏览器与像素级检查时，继续安装 Chromium 和所需库。

```bash
python3 -m pip install playwright Pillow
python3 -m playwright install chromium
```

## 选择输入入口

| 输入形态 | 识别特征 | 参数 |
|---|---|---|
| 逐事件 Markdown 时间线 | 表格或列表，每行一个事件，常见 `HH:MM:SS.mmm` | `--timeline` |
| 原始事件流 | JSONL 或 JSON 数组，常见 `ts`、`type`、`payload` | `--events` |
| 规范化契约 | 顶层必填 `schemaVersion`、`run`、`members` | `--contract` |

三种入口选一。按[契约与适配器说明](references/TEMPLATE.md#input-contract)选择可解析的输入。
运行自己的日志时，换用对应入口，并给路径加引号。只有钟点的日志通过 `--date` 恢复日期。
时区偏移支持 `--tz +08:00` 和 `--tz -05:00`。

<a name="cli"></a>

## 参数速查（`scripts/run.sh`）

| 参数 | 必填 | 说明 |
|---|---|---|
| `--timeline` / `--events` / `--contract` | 三选一 | 输入形态 |
| `--out FILE` | 是 | 可写目录中的 HTML 文件路径 |
| `--meta FILE` | 否 | [sidecar JSON](#sidecar) |
| `--date YYYY-MM-DD` | 视日志 | 为仅有钟点的日志补日期。缺少日期时按相对时间展示。事件流中的绝对时间保留其真实时刻 |
| `--tz ±HH:MM` | 否 | 解释没有时区的钟点或日期时间，默认 `+08:00` |
| `--workdir DIR` | 否 | 两个 JSON 的落盘目录，默认与 HTML 同目录。输入契约与待生成契约同路径时另选目录或换输出文件名 |
| `--title TEXT` | 否 | 页头标题 |
| `--require-browser` | 否 | 要求 Chromium 实测自检，无法执行则失败。与 `--skip-qa` 互斥 |
| `--skip-qa` | 否 | 排查用，跳过产物自检，仍生成 QA 状态 JSON |
| `--force` | 否 | 排查用，契约校验失败时继续渲染标有警示的 HTML，QA 状态为 `diagnostic` |

运行 `./scripts/run.sh --help` 可以查看参数。普通失败返回非零且保留原有产物。
退出码为 0 时，仍需读取 QA JSON 的 `status` 区分完整通过、降级和排查结果。

<a name="sidecar"></a>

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

<a name="output"></a>

## 产物

| 文件 | 内容 |
|---|---|
| `<base>.html` | 单文件报告，CSS 与 SVG 内联。在线时可加载 Google Fonts，离线时使用本地回退字体 |
| `<base>.contract.json` | 审计与重跑所用的契约 |
| `<base>.qa.json` | 自检模式 `mode`、状态 `status` 与检查结果 |

| `status` | `mode` | 含义 |
|---|---|---|
| `passed` | `browser` | 浏览器自检通过 |
| `degraded` | `static` | 静态自检通过，部分布局检查为估算，依赖浏览器的检查未执行 |
| `skipped` | `skipped` | 使用 `--skip-qa` 跳过自检，仅供排查 |
| `diagnostic` | `browser`、`static` 或 `skipped` | 使用 `--force` 越过契约校验失败，HTML 带警示，仅供排查 |

`--force` 在输入校验通过时保留正常状态。契约校验失败后强制出的报告以 `diagnostic` 为准，即使也跳过了自检。
产物自检的覆盖范围见[模板规范](references/TEMPLATE.md#qa)。

汇报本次结果时使用日志和 QA JSON 中的实际值，给出优先建议、关键指标、数据缺口、检查状态和文件路径。
运行失败时报告错误并保留原有文件。

---

## 分步调试（出错时定位更快）

```bash
export PYTHONDONTWRITEBYTECODE=1
script_dir="./scripts"

# 1) 适配
python3 "$script_dir/adapters/from_timeline_md.py" --in run.md --out /tmp/input.json --meta meta.json --date 2026-11-20
#   或 python3 "$script_dir/adapters/from_web_events.py" --in ev.jsonl --out /tmp/input.json --meta meta.json \
#            [--map 字段映射] [--run-id xxx]

# 2) 校验（退出码 0 才继续）
python3 "$script_dir/core/validate.py" /tmp/input.json

# 3) 渲染
python3 "$script_dir/viz/build.py" --in /tmp/input.json --out /tmp/out.html --no-validate

# 4) 自检
python3 "$script_dir/viz/qa_check.py" /tmp/out.html --json /tmp/qa.json
```

---

<a name="regression"></a>

## 回归测试

```bash
PYTHONDONTWRITEBYTECODE=1 python3 scripts/tests/regress.py              # 完整浏览器回归，需 Chromium 和 Pillow
PYTHONDONTWRITEBYTECODE=1 python3 scripts/tests/regress.py --no-browser # 40 项静态回归
python3 scripts/tests/cli.py                                         # 命令、输入边界、产物状态
```

回归覆盖黄金样例、校验负例、数据降级、产物检查和命令行入口。修改适配、校验、渲染或入口后，运行回归并重跑[快速开始](#quick-start)。

---

<a name="troubleshooting"></a>

## 常见问题

| 症状 | 原因 | 处置 |
|---|---|---|
| `契约校验未通过，已中止` + `SCHEMA Additional properties` | 契约里有非契约字段 | 删掉该字段或走适配器，别直接塞进契约 |
| `TOOL-STAGE-N` / `HIST-CUR-*` | sidecar 聚合值或历史行与契约算出的不一致 | 以契约为准修 sidecar；口径确实不同就写进 `overrides.metrics` |
| 仅有钟点的日志在报告中显示「—」 | 缺少日期 | 补 `--date` 和适用的 `--tz` 重跑 |
| §09 历史趋势整节跳过 | `history` 为空 | 如实说明无历史对比，或补 sidecar `history` |
| 工具节没有三段拆分 | 入口 A 且无 `toolStageTotals` | 降级为端到端耗时，页脚已声明 |
| 页面没有任何金额 | 未提供 `cost.unitPrices` | 预期降级，不是错误 |
| `qa_check` 报 `SVG 文本重叠` | 标签贴边或被相邻标签压住 | 调该图的标签锚点/避让逻辑，不要缩字号绕过 |
| `qa_check` 报 `图例符号未被绘制` | 多列布局里用了 `text-indent` 负值悬挂缩进 | 改用 flex 悬挂缩进（`viz/lib.py` 的 `.marks li`） |
| `status=degraded` | Chromium 未能执行浏览器自检 | 说明静态检查的范围。需要浏览器实测时按[环境依赖](#environment)安装后用 `--require-browser` 重跑 |
| `diagram-design self_check：未找到` | 环境未安装可选的 diagram-design | 继续按内置自检的状态交付 |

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
2. **以本次运行和 QA 状态验收**。普通失败保留原有产物。`diagnostic` 和 `skipped` 仅供排查，`degraded` 交付时披露限制。
3. **缺数据 = `null`，不是 0**。对应图表自动降级或整节跳过，页脚「数据缺口」必须列出。
   宁可少画一节，不可编一个数。
4. **依报告规范做产物自检**。最小字号 16px、页头避免大标题、单一强调色每图 ≤2 处焦点。
5. **保留输入的时间语义**。用 `--date` 为纯钟点补日期。缺日期时如实展示相对时间或「—」。
