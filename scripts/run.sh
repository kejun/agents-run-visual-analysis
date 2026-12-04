#!/usr/bin/env bash
# 一键流水线：原始日志 → 契约 JSON → 校验 → 渲染 → 产物自检
#
#   scripts/run.sh --timeline run.md   --meta meta.json --out report.html
#   scripts/run.sh --events   ev.jsonl --meta meta.json --out report.html
#   scripts/run.sh --contract input.json                --out report.html
#
# 任一道门失败即中止（退出码非 0），不会产出「看起来成功」的报告。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY="${PYTHON:-python3}"
# skill 目录安装后是只读的：不在源码树里生成 __pycache__
export PYTHONDONTWRITEBYTECODE=1

# diagram-design 的 self_check.py 不是本模板的一部分：向上逐层找，找不到就跳过
find_selfcheck() {
  if [[ -n "${SELFCHECK:-}" && -f "${SELFCHECK}" ]]; then echo "$SELFCHECK"; return 0; fi
  local d="$ROOT" i
  for i in 1 2 3 4 5 6; do
    if [[ -f "$d/skills/diagram-design/scripts/self_check.py" ]]; then
      echo "$d/skills/diagram-design/scripts/self_check.py"; return 0
    fi
    d="$(dirname "$d")"
  done
  echo ""
}
SELFCHECK="$(find_selfcheck)"

TIMELINE=""; EVENTS=""; CONTRACT=""; META=""; OUT=""; WORKDIR=""
DATE=""; TZOFF=""; SKIP_QA=0; FORCE=0; TITLE=""

die() { echo "run.sh: $*" >&2; exit 2; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --timeline)  TIMELINE="$2"; shift 2 ;;
    --events)    EVENTS="$2";   shift 2 ;;
    --contract)  CONTRACT="$2"; shift 2 ;;
    --meta)      META="$2";     shift 2 ;;
    --out)       OUT="$2";      shift 2 ;;
    --workdir)   WORKDIR="$2";  shift 2 ;;
    --date)      DATE="$2";     shift 2 ;;
    --tz)        TZOFF="$2";    shift 2 ;;
    --title)     TITLE="$2";    shift 2 ;;
    --skip-qa)   SKIP_QA=1;     shift ;;
    --force)     FORCE=1;       shift ;;
    -h|--help)
      sed -n '2,8p' "$0"
      cat <<'EOF'

参数：
  --timeline FILE   入口 A：逐事件 markdown 时间线（三个入口互斥，必须且只能给一个）
  --events   FILE   入口 B：原始事件流 JSONL / JSON 数组
  --contract FILE   入口 C：已规范化的契约 JSON
  --meta     FILE   sidecar：run 元数据 / 标签 / 历史 / 单价 / 口径覆盖（可选）
  --out      FILE   产物 HTML 路径，必须可写（必填）
  --workdir  DIR    契约与 qa.json 的落盘目录，默认取 --out 同目录
  --date YYYY-MM-DD 还原绝对时刻；日志只有 HH:MM:SS.mmm 时必填
  --tz   ±HH:MM     时区偏移，配合 --date
  --title  TEXT     页头标题
  --skip-qa         跳过第 4 道门（仅排查用）
  --force           校验失败仍渲染（产物不可信，须向用户说明）

退出码：0 全部门通过；2 参数错误或任一门失败。
EOF
      exit 0 ;;
    *) die "未知参数 $1（--help 看用法）" ;;
  esac
done

[[ -n "$OUT" ]] || die "必须指定 --out"
SRC_N=0
if [[ -n "$TIMELINE" ]]; then SRC_N=$((SRC_N + 1)); fi
if [[ -n "$EVENTS" ]];   then SRC_N=$((SRC_N + 1)); fi
if [[ -n "$CONTRACT" ]]; then SRC_N=$((SRC_N + 1)); fi
[[ "$SRC_N" -eq 1 ]] || die "--timeline / --events / --contract 必须且只能指定一个"

WORKDIR="${WORKDIR:-$(dirname "$OUT")}"
mkdir -p "$WORKDIR"
BASE="$(basename "$OUT" .html)"
CONTRACT_OUT="$WORKDIR/$BASE.contract.json"
QA_JSON="$WORKDIR/$BASE.qa.json"

step() { echo; echo "── $* ─────────────────────────"; }

# 1. 适配：原始日志 → 契约 JSON -------------------------------------------
step "1/4 适配输入"
EXTRA=()
[[ -n "$DATE"  ]] && EXTRA+=(--date "$DATE")
[[ -n "$TZOFF" ]] && EXTRA+=(--tz "$TZOFF")
if [[ -n "$TIMELINE" ]]; then
  [[ -f "$TIMELINE" ]] || die "找不到时间线文件 $TIMELINE"
  ARGS=(--in "$TIMELINE" --out "$CONTRACT_OUT" "${EXTRA[@]}")
  [[ -n "$META" ]] && ARGS+=(--meta "$META")
  "$PY" "$ROOT/adapters/from_timeline_md.py" "${ARGS[@]}"
  echo "  适配器 A（逐事件 markdown 时间线）→ $CONTRACT_OUT"
elif [[ -n "$EVENTS" ]]; then
  [[ -f "$EVENTS" ]] || die "找不到事件流文件 $EVENTS"
  ARGS=(--in "$EVENTS" --out "$CONTRACT_OUT" "${EXTRA[@]}")
  [[ -n "$META" ]] && ARGS+=(--meta "$META")
  "$PY" "$ROOT/adapters/from_web_events.py" "${ARGS[@]}"
  echo "  适配器 B（原始事件流 JSONL）→ $CONTRACT_OUT"
else
  [[ -f "$CONTRACT" ]] || die "找不到契约文件 $CONTRACT"
  if [[ -n "$META" ]]; then
    CONTRACT_SRC="$CONTRACT" META_SRC="$META" CONTRACT_DST="$CONTRACT_OUT" TPL_ROOT="$ROOT" \
    "$PY" - <<'PYEOF'
import json, os, sys
sys.path.insert(0, os.path.join(os.environ['TPL_ROOT'], 'adapters'))
from from_timeline_md import merge_meta
doc = json.load(open(os.environ['CONTRACT_SRC'], encoding='utf-8'))
meta = json.load(open(os.environ['META_SRC'], encoding='utf-8'))
json.dump(merge_meta(doc, meta), open(os.environ['CONTRACT_DST'], 'w', encoding='utf-8'),
          ensure_ascii=False, indent=1)
print('  已合并 sidecar：%s → %s' % (os.environ['META_SRC'], os.environ['CONTRACT_DST']))
PYEOF
  else
    cp "$CONTRACT" "$CONTRACT_OUT"
    echo "  直接使用既有契约 → $CONTRACT_OUT"
  fi
fi

# 1b. 绝对时刻缺失提示：不给 --date，页面所有钟点会降级为「—」
if [[ -z "$DATE" ]]; then
  if "$PY" - "$CONTRACT_OUT" <<'PYEOF'
import json, sys
d = json.load(open(sys.argv[1], encoding='utf-8'))
sys.exit(0 if (d.get('run') or {}).get('startedAt') else 1)
PYEOF
  then :; else
    echo "  ⚠ 契约里没有绝对时刻（run.startedAt 为空）：页面钟点将显示「—」。"
    echo "    若日志只有 HH:MM:SS.mmm，请加 --date YYYY-MM-DD（必要时再加 --tz ±HH:MM）。"
  fi
fi

# 2. 校验：结构 + 一致性交叉对账（硬门禁）----------------------------------
step "2/4 契约校验"
if ! "$PY" "$ROOT/core/validate.py" "$CONTRACT_OUT"; then
  if [[ "$FORCE" -eq 1 ]]; then
    echo "  --force：忽略校验错误继续渲染（产物不可信，仅用于排查）"
  else
    die "契约校验未通过，已中止。修复数据或加 --force 强行渲染"
  fi
fi

# 3. 渲染：契约 → 单文件 HTML ----------------------------------------------
step "3/4 渲染报告"
BUILD=(--in "$CONTRACT_OUT" --out "$OUT" --no-validate)
[[ -n "$TITLE" ]] && BUILD+=(--title "$TITLE")
"$PY" "$ROOT/viz/build.py" "${BUILD[@]}"

# 4. 产物自检：字号 / 溢出 / 重叠 / 外链 / a11y -----------------------------
step "4/4 产物自检"
if [[ "$SKIP_QA" -eq 1 ]]; then
  echo "  已跳过（--skip-qa）"
else
  "$PY" "$ROOT/viz/qa_check.py" "$OUT" --json "$QA_JSON" || die "产物自检未通过，见上方 ✗ 项"
  if [[ -f "$SELFCHECK" ]]; then
    "$PY" "$SELFCHECK" "$OUT" >/dev/null && echo "  diagram-design self_check：OK"
  else
    echo "  diagram-design self_check：未找到（SELFCHECK=${SELFCHECK}），已跳过"
  fi
fi

echo
echo "完成：$OUT"
echo "  契约 $CONTRACT_OUT · 自检明细 $QA_JSON"
