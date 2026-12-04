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
DATE=""; TZOFF=""; SKIP_QA=0; REQUIRE_BROWSER=0; FORCE=0; TITLE=""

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
    --require-browser) REQUIRE_BROWSER=1; shift ;;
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
  --require-browser 要求浏览器自检（与 --skip-qa 互斥）
  --force           校验失败仍渲染（产物不可信，须向用户说明）

退出码：0 完成（详见 status）；非 0 表示参数错误或门禁失败。
EOF
      exit 0 ;;
    *) die "未知参数 $1（--help 看用法）" ;;
  esac
done

[[ -n "$OUT" ]] || die "必须指定 --out"
[[ "$SKIP_QA" -eq 0 || "$REQUIRE_BROWSER" -eq 0 ]] || die "--skip-qa 与 --require-browser 互斥"
INPUTS=()
SRC_N=0
for source in "$TIMELINE" "$EVENTS" "$CONTRACT"; do
  if [[ -n "$source" ]]; then
    INPUTS+=("$source")
    SRC_N=$((SRC_N + 1))
  fi
done
[[ "$SRC_N" -eq 1 ]] || die "--timeline / --events / --contract 必须且只能指定一个"
[[ -z "$META" ]] || INPUTS+=("$META")
for source in "${INPUTS[@]}"; do
  [[ -f "$source" ]] || die "找不到输入文件 $source"
done
if [[ "$SKIP_QA" -eq 0 && -f "$SELFCHECK" ]]; then
  INPUTS+=("$SELFCHECK")
fi

WORKDIR="${WORKDIR:-$(dirname -- "$OUT")}"
BASE="$(basename -- "$OUT" .html)"
CONTRACT_OUT="$WORKDIR/$BASE.contract.json"
QA_JSON="$WORKDIR/$BASE.qa.json"
DIAGNOSTIC=0

artifacts() {
  "$PY" - "$1" "$CONTRACT_OUT" "$QA_JSON" "$OUT" "${STAGE:-}" "$DIAGNOSTIC" "$SKIP_QA" "${INPUTS[@]}" <<'PYEOF'
import fcntl
import json
import os
import shutil
import sys
from contextlib import ExitStack
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory

action, contract_path, qa_path, html_path, stage, diagnostic, skip_qa, *inputs = sys.argv[1:]
outputs = (contract_path, qa_path, html_path)


def same_file(first, second):
    return first == second or (first.exists() and second.exists() and first.samefile(second))


def checked_targets():
    sources = [Path(path).resolve() for path in inputs]
    targets = [Path(path).resolve() for path in outputs]
    for name, target in zip(outputs, targets):
        if target.exists() and not target.is_file():
            raise ValueError(f"产物路径不是普通文件：{name}")
        for source_name, source in zip(inputs, sources):
            if same_file(source, target):
                raise ValueError(f"输入与产物指向同一文件：{source_name}、{name}；"
                                 "请改用 --workdir 或新的 --out 文件名")
    for (left_name, left), (right_name, right) in combinations(zip(outputs, targets), 2):
        if same_file(left, right):
            raise ValueError(f"产物路径重叠：{left_name}、{right_name}；"
                             "请改用 --workdir 或新的 --out 文件名")
    return targets


def publish(targets):
    stage_dir = Path(stage)
    result_path = stage_dir / "qa.json"
    if skip_qa == "1":
        result = {"mode": "skipped", "status": "skipped", "svgCount": None, "height": None,
                  "remote": [], "blankGlyphs": [], "fails": []}
    else:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    result["path"] = html_path
    if diagnostic == "1":
        result["status"] = "diagnostic"
    result_path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    # Lock destination directories only during publication so overlapping runs cannot interleave.
    with ExitStack() as resources:
        directories = sorted({target.parent for target in targets})
        for directory in directories:
            directory.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(directory, os.O_RDONLY)
            resources.callback(os.close, descriptor)
            fcntl.flock(descriptor, fcntl.LOCK_EX)
        if checked_targets() != targets:
            raise ValueError("产物路径在发布前发生变化，请重试")
        temporary = {}
        for directory in directories:
            temporary[directory] = Path(resources.enter_context(
                TemporaryDirectory(prefix=".agents-run-", dir=directory)))
        prepared = []
        for index, (name, target) in enumerate(zip(("contract.json", "qa.json", "report.html"), targets)):
            work = temporary[target.parent]
            replacement = work / f"output-{index}"
            shutil.copyfile(stage_dir / name, replacement)
            backup = None
            if target.exists():
                # Keep the access mode and writability checks of an ordinary overwrite.
                os.close(os.open(target, os.O_WRONLY))
                shutil.copymode(target, replacement)
                backup = work / f"backup-{index}"
                try:
                    os.link(target, backup)
                except OSError:
                    shutil.copy2(target, backup)
            prepared.append((replacement, target, backup))

        replaced = []
        try:
            for replacement, target, backup in prepared:
                os.replace(replacement, target)
                replaced.append((target, backup))
        except OSError:
            for target, backup in reversed(replaced):
                if backup is None:
                    target.unlink(missing_ok=True)
                else:
                    os.replace(backup, target)
            raise
    print(result["status"])


try:
    targets = checked_targets()
    if action == "publish":
        publish(targets)
except (OSError, RuntimeError, ValueError) as error:
    sys.exit(f"run.sh: {error}")
PYEOF
}

artifacts check
STAGE="$(mktemp -d "${TMPDIR:-/tmp}/agents-run-report.XXXXXXXX")"
trap 'rm -rf -- "$STAGE"' EXIT

step() { echo; echo "── $* ─────────────────────────"; }

# 1. 适配：原始日志 → 契约 JSON -------------------------------------------
step "1/4 适配输入"
ADAPTER=""
if [[ -n "$TIMELINE" ]]; then
  ADAPTER=from_timeline_md.py
elif [[ -n "$EVENTS" ]]; then
  ADAPTER=from_web_events.py
fi
if [[ -n "$ADAPTER" ]]; then
  ARGS=(--in "${INPUTS[0]}" --out "$STAGE/contract.json")
  [[ -n "$DATE" ]] && ARGS+=(--date "$DATE")
  [[ -n "$TZOFF" ]] && ARGS+=("--tz=$TZOFF")
  [[ -n "$META" ]] && ARGS+=(--meta "$META")
  "$PY" "$ROOT/adapters/$ADAPTER" "${ARGS[@]}"
elif [[ -n "$META" ]]; then
  CONTRACT_SRC="$CONTRACT" META_SRC="$META" CONTRACT_DST="$STAGE/contract.json" TPL_ROOT="$ROOT" \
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
  cp -- "$CONTRACT" "$STAGE/contract.json"
  echo "  直接使用既有契约：$CONTRACT"
fi

# 1b. 绝对时刻缺失提示：不给 --date，页面所有钟点会降级为「—」
if [[ -z "$DATE" ]]; then
  if "$PY" - "$STAGE/contract.json" <<'PYEOF'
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
if ! "$PY" "$ROOT/core/validate.py" "$STAGE/contract.json"; then
  if [[ "$FORCE" -eq 1 ]]; then
    DIAGNOSTIC=1
    echo "  --force：忽略校验错误继续渲染（产物不可信，仅用于排查）"
  else
    die "契约校验未通过，已中止。修复数据或加 --force 强行渲染"
  fi
fi

# 3. 渲染：契约 → 单文件 HTML ----------------------------------------------
step "3/4 渲染报告"
BUILD=(--in "$STAGE/contract.json" --out "$STAGE/report.html" --no-validate)
[[ -n "$TITLE" ]] && BUILD+=(--title "$TITLE")
[[ "$DIAGNOSTIC" -eq 1 ]] && BUILD+=(--diagnostic)
"$PY" "$ROOT/viz/build.py" "${BUILD[@]}"

# 4. 产物自检：字号 / 溢出 / 重叠 / 外链 / a11y -----------------------------
step "4/4 产物自检"
if [[ "$SKIP_QA" -eq 1 ]]; then
  echo "  已跳过（--skip-qa）"
else
  QA=("$STAGE/report.html" --json "$STAGE/qa.json")
  [[ "$REQUIRE_BROWSER" -eq 0 ]] || QA+=(--require-browser)
  "$PY" "$ROOT/viz/qa_check.py" "${QA[@]}" || die "产物自检未通过，见上方 ✗ 项"
  if [[ -f "$SELFCHECK" ]]; then
    "$PY" "$SELFCHECK" "$STAGE/report.html" || die "diagram-design self_check 未通过"
    echo "  diagram-design self_check：OK"
  else
    echo "  diagram-design self_check：未找到（SELFCHECK=${SELFCHECK}），已跳过"
  fi
fi
STATUS="$(artifacts publish)"
echo
echo "完成：$OUT"
echo "状态：status=$STATUS"
echo "  契约 $CONTRACT_OUT · 自检明细 $QA_JSON"
