#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""适配器 A：逐事件 markdown 时间线 → run-analysis 契约 JSON v1.0

输入格式（7 列表格，列序固定）：
    | # | 墙钟 | 相对(s) | 成员 | work | 事件 | 数据 |
支持的事件类型（第 6 列前缀匹配，emoji 之后的中文可任意）：
    ▶ 开始 work      数据含 kind=xxx
    ⏹ work 完成      数据含 code=OK accepted=True
    🤖 模型请求      数据形如 `<attempt> <model> 16.4s in=4537 cr=3072(68%) out=3622`
    🔧 工具调用      数据形如 `<cmd> → <target> 5.4s [⚠️FAIL]`
    🔐 审批请求/决定  数据含 op=[...]
    📦 交付提交 / ✅ 交付发布 / ❌ 交付失败

时间基准：优先用「墙钟」列（HH:MM:SS.mmm，毫秒精度）换算相对秒，
「相对(s)」列仅用于交叉校验（容差 0.06 s）。这样能避免 0.1 s 舍入累积。

无法从时间线得到的信息（run 元数据、历史 run、成本单价、工具三段耗时、
机制证据、work 业务标签）通过 --meta sidecar JSON 提供，见 example/meta.f37d00ed.json。

用法：
    python3 from_timeline_md.py --in timeline.md --out input.json \
        [--meta meta.json] [--date 2026-11-20] [--tz +08:00]
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from collections import Counter, OrderedDict
from datetime import datetime, timedelta, timezone

SCHEMA_VERSION = '1.0'
PARSER_ID = 'from_timeline_md@1.0'

# ---------------------------------------------------------------- 表格解析

ROW_RE = re.compile(r'^\|\s*\d+\s*\|')


def read_rows(path):
    """读 markdown 表格，返回 [cells]；自动把被换行拆开的单元格续行拼回。"""
    rows, buf = [], None
    for line in open(path, encoding='utf-8').read().split('\n'):
        line = line.rstrip()
        if ROW_RE.match(line):
            if buf:
                rows.append(buf)
            buf = line
        elif buf is not None and (line.startswith(' ') or line.startswith('|')):
            buf += ' ' + line.strip()
        else:
            if buf:
                rows.append(buf)
            buf = None
    if buf:
        rows.append(buf)
    out = []
    for r in rows:
        cells = [c.strip() for c in r.strip().strip('|').split('|')]
        if len(cells) >= 7:
            out.append(cells[:6] + [' | '.join(cells[6:])])
    return out


CLOCK_RE = re.compile(r'^(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d{1,6}))?$')


def parse_clock(s):
    """HH:MM:SS[.mmm] → 当日秒（float）。跨零点由调用方按单调递增修正。"""
    m = CLOCK_RE.match(s.strip())
    if not m:
        return None
    h, mi, sec, frac = m.groups()
    hours, minutes, seconds = int(h), int(mi), int(sec)
    if hours > 23 or minutes > 59 or seconds > 59:
        return None
    return hours * 3600 + minutes * 60 + seconds + (float('0.' + frac) if frac else 0.0)


def parse_utc_offset(value):
    if not re.fullmatch(r'[+-](?:[01][0-9]|2[0-3]):[0-5][0-9]', value):
        raise ValueError('--tz 需要 ±HH:MM 格式（收到 %r）' % value)
    minutes = int(value[1:3]) * 60 + int(value[4:6])
    return timezone(timedelta(minutes=-minutes if value.startswith('-') else minutes))


def unwrap_clocks(vals):
    """把当日秒转成单调递增序列（处理跨零点）。"""
    out, offset = [], 0.0
    prev = None
    for v in vals:
        if v is None:
            out.append(None)
            continue
        if prev is not None and v + offset < prev - 3600:
            offset += 86400.0
        out.append(v + offset)
        prev = v + offset
    return out


# ---------------------------------------------------------------- 各类事件

DUR_TAIL_RE = re.compile(r'([\d.]+)\s*s\s*$')
NUM_RE = lambda key: re.compile(r'\b%s\s*=\s*(\d+)' % key)


def parse_request(data):
    """🤖 模型请求的数据列 → dict（字段缺失即 None，不填 0）。"""
    toks = data.split()
    dur = None
    m = re.search(r'([\d.]+)\s*s\b', data)
    if m:
        dur = float(m.group(1))
    g = lambda key: (int(mm.group(1)) if (mm := NUM_RE(key).search(data)) else None)
    attempt = toks[0] if toks else None
    model = toks[1] if len(toks) > 1 and '=' not in toks[1] else None
    return dict(attempt=attempt, model=model, dur=dur, input=g('in'),
                cacheRead=g('cr'), output=g('out'),
                coldStart=bool(attempt and attempt.startswith('__')), ok=True)


def parse_tool(data):
    """🔧 工具调用的数据列 → dict。"""
    fail = '⚠️' in data or 'FAIL' in data
    body = data.replace('⚠️FAIL', '').replace('⚠️', '').strip()
    left, _, right = body.partition('→')
    cmd = left.strip()
    dur = None
    m = DUR_TAIL_RE.search(right.strip())
    if m:
        dur = float(m.group(1))
        target = right.strip()[:m.start()].strip()
    else:
        target = right.strip()
    if not target:
        m2 = DUR_TAIL_RE.search(cmd)
        if m2:
            dur = float(m2.group(1))
            cmd = cmd[:m2.start()].strip()
    is_cli = target.split(' ')[0] in ('succeeded', 'failed', 'exit', 'ok')
    kind = 'cli' if is_cli else ('http' if cmd.startswith('http') else 'builtin')
    tool = (cmd.split()[0].split('/')[-1] if kind == 'cli' and cmd.split()
            else (target.split()[0] if target and not is_cli else None))
    return dict(kind=kind, tool=tool, cmd=cmd[:200] or None, target=target[:60] or None,
                dur=dur, ok=(not fail) and ('failed' not in target))


WORK_KIND_RE = re.compile(r'kind\s*=\s*([A-Za-z_][\w-]*)')
ACCEPTED_RE = re.compile(r'accepted\s*=\s*(True|False)', re.I)
CODE_RE = re.compile(r'code\s*=\s*([A-Z_]+)')
OP_RE = re.compile(r"op\s*=\s*(\[[^\]]*\])")


# ---------------------------------------------------------------- 阶段推断

PHASE_LABELS = {
    'interpretation': '解释输入',
    'assistance': '并行执行',
    'discussionSummary': '讨论汇总',
    'owner': '主笔交付',
    'check': '独立核查',
    'review': '评审',
    'delivery': '交付',
}
CIRCLED = '①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮'


def infer_phases(works):
    """按「活跃 work 的 kind 集合」切分串行阶段。

    规则：把所有 work 的起止时刻作为断点，相邻断点之间活跃 kind 集合相同的
    合并为一个阶段；阶段名取该集合的中文标签（多个 kind 用「/」连接）。
    这个推断对『先解释 → 并行调研 → 汇总 → 主笔』这类串行结构是精确的。
    """
    ws = [w for w in works if w.get('end') is not None]
    if not ws:
        return None
    bps = sorted({w['start'] for w in ws} | {w['end'] for w in ws})
    segs = []
    for a, b in zip(bps, bps[1:]):
        if b - a <= 0:
            continue
        mid = (a + b) / 2
        active = [w for w in ws if w['start'] <= mid < w['end']]
        if not active:
            continue
        kinds = tuple(OrderedDict.fromkeys(w.get('kind') or 'work' for w in active))
        segs.append((a, b, kinds, len(active)))
    phases, cur = [], None
    for a, b, kinds, conc in segs:
        if cur and cur['kinds'] == kinds and a - cur['end'] < 1.0:
            cur['end'] = b
            cur['conc'] = max(cur['conc'], conc)
        else:
            if cur:
                phases.append(cur)
            cur = dict(start=a, end=b, kinds=kinds, conc=conc)
    if cur:
        phases.append(cur)
    out = []
    for i, p in enumerate(phases):
        label = '/'.join(PHASE_LABELS.get(k, k) for k in p['kinds'])
        out.append(dict(id='phase:%d' % (i + 1), label=label,
                        index=CIRCLED[i] if i < len(CIRCLED) else str(i + 1),
                        start=round(p['start'], 3), end=round(p['end'], 3),
                        concurrency=p['conc'], kinds=list(p['kinds'])))
    return out


# ---------------------------------------------------------------- 主构建

def build(path, date=None, tz='+08:00'):
    rows = read_rows(path)
    if not rows:
        raise SystemExit('未在 %s 中找到事件表格（需要 | # | 墙钟 | 相对(s) | ... 结构）' % path)

    clocks = unwrap_clocks([parse_clock(r[1]) for r in rows])
    rels = [float(r[2]) if re.match(r'^[\d.]+$', r[2]) else None for r in rows]
    base = next((c for c in clocks if c is not None), None)
    if base is None:
        raise SystemExit('墙钟列无法解析，无法建立时间基准')

    # 交叉校验：墙钟推算的相对秒 vs 表格给出的相对秒
    drift = max((abs(c - base - r) for c, r in zip(clocks, rels)
                 if c is not None and r is not None), default=0.0)

    def T(i):
        return round(clocks[i] - base, 3) if clocks[i] is not None else (rels[i] or 0.0)

    requests, tools, works_map, approvals, deliveries = [], [], OrderedDict(), [], []
    member_first, member_models = {}, Counter()
    kinds_seen = Counter()

    for i, cells in enumerate(rows):
        idx, wall, rel, member, work, ev, data = cells
        t = T(i)
        member_first.setdefault(member, t)
        seq = int(idx) if idx.isdigit() else i + 1
        if ev.startswith('🤖'):
            r = parse_request(data)
            r.update(seq=seq, member=member, work=work or None, start=t,
                     end=round(t + r['dur'], 3) if r['dur'] is not None else None)
            if r['model']:
                member_models[(member, r['model'])] += 1
            requests.append(r)
        elif ev.startswith('🔧'):
            d = parse_tool(data)
            d.update(seq=seq, member=member, work=work or None, start=t,
                     end=round(t + d['dur'], 3) if d['dur'] is not None else None)
            tools.append(d)
        elif ev.startswith('▶'):
            m = WORK_KIND_RE.search(data)
            kind = m.group(1) if m else None
            kinds_seen[kind or 'work'] += 1
            works_map.setdefault(work, {}).update(id=work, member=member, start=t, kind=kind)
        elif ev.startswith('⏹'):
            w = works_map.setdefault(work, {'id': work, 'member': member, 'start': t})
            w['end'] = t
            a = ACCEPTED_RE.search(data)
            c = CODE_RE.search(data)
            w['accepted'] = (a.group(1).lower() == 'true') if a else None
            w['ok'] = (c.group(1) == 'OK') if c else None
            m = WORK_KIND_RE.search(data)
            if m and not w.get('kind'):
                w['kind'] = m.group(1)
        elif ev.startswith('🔐'):
            op = OP_RE.search(data)
            approvals.append(dict(at=t, member=member, work=work or None,
                                  decided=ev.startswith('🔐 审批决定') or 'approve' in data.lower(),
                                  op=op.group(1) if op else None))
        elif ev.startswith('📦') or ev.startswith('✅') or ev.startswith('❌'):
            deliveries.append(dict(at=t, member=member, work=work or None,
                                   kind='submitted' if ev.startswith('📦')
                                   else ('published' if ev.startswith('✅') else 'failed'),
                                   data=data[:160]))

    span = round(max(T(i) for i in range(len(rows))), 3)

    # ---- members：按首次活动时间排序，角色由 work kind 反推
    roles = {}
    for w in works_map.values():
        k = w.get('kind')
        if k == 'owner':
            roles[w['member']] = 'owner'
        elif k in ('interpretation', 'discussionSummary'):
            roles.setdefault(w['member'], 'facilitator')
        elif k in ('check', 'review'):
            roles.setdefault(w['member'], 'reviewer')
        else:
            roles.setdefault(w['member'], 'builder')
    models_by_member = {}
    for (m, mo), n in member_models.items():
        if n > models_by_member.get(m, (0, None))[0]:
            models_by_member[m] = (n, mo)
    members = [dict(id=m, label=m, role=roles.get(m, 'builder'),
                    model=models_by_member.get(m, (0, None))[1], kind='agent', order=i)
               for i, m in enumerate(sorted(member_first, key=lambda x: member_first[x]))]

    works = []
    for wid, w in works_map.items():
        works.append(dict(id=wid, shortId=wid.split(':', 1)[1] if ':' in wid else wid,
                          label=None, kind=w.get('kind'), member=w['member'],
                          phase=None, start=w.get('start'), end=w.get('end'),
                          note=None, accepted=w.get('accepted')))

    phases = infer_phases([w for w in works if w.get('end') is not None])
    if phases:
        for w in works:
            if w.get('start') is None or w.get('end') is None:
                continue
            # 按「与阶段区间的重叠时长最大」归属，避免边界容差把 work 分错阶段
            best, best_ov = None, 0.0
            for p in phases:
                ov = min(w['end'], p['end']) - max(w['start'], p['start'])
                if ov > best_ov:
                    best, best_ov = p['id'], ov
            if best is None:      # 完全落在阶段缝隙里（如收尾 work）→ 就近归入
                best = min(phases, key=lambda p: abs(p['start'] - w['start']))['id']
            w['phase'] = best

    # ---- 交付与终态
    status = None
    if any(d['kind'] == 'published' for d in deliveries):
        status = 'published'
    elif any(d['kind'] == 'submitted' for d in deliveries):
        status = 'submitted'
    elif any(d['kind'] == 'failed' for d in deliveries):
        status = 'failed'
    has_check = any((w.get('kind') in ('check', 'review')) for w in works)

    # ---- 绝对时间
    started = ended = None
    if date:
        try:
            d0 = datetime.strptime(date, '%Y-%m-%d').replace(tzinfo=parse_utc_offset(tz))
            started = (d0 + timedelta(seconds=base)).isoformat(timespec='milliseconds')
            ended = (d0 + timedelta(seconds=base + span)).isoformat(timespec='milliseconds')
        except ValueError as e:
            print('warn: --date/--tz 解析失败（%s），startedAt/endedAt 置 null' % e, file=sys.stderr)

    doc = dict(
        schemaVersion=SCHEMA_VERSION,
        meta=dict(source=path, parser=PARSER_ID,
                  generatedAt=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                  rawEventCount=None, eventCount=len(rows),
                  trustBoundary=[],
                  derived=dict(clockDriftSeconds=round(drift, 3),
                               approvalsRequested=sum(1 for a in approvals if not a['decided']),
                               approvalsDecided=sum(1 for a in approvals if a['decided']),
                               deliveries=deliveries)),
        run=dict(id=None, title=None, kind='squad' if len(members) > 1 else 'single',
                 taskId=None, roomId=None, commit=None, dirty=None, version=None,
                 startedAt=started, endedAt=ended, spanSeconds=span,
                 outcome=dict(status=status, checked=has_check if status else None,
                              deliveredChars=None, artifacts=[])),
        members=members, phases=phases, works=works, requests=requests, tools=tools,
        events=None, history=None, cost=None, sourceEvidence=None, overrides=None,
    )
    doc['_timeline'] = dict(approvals=approvals)   # 供 rules 使用，出图前会被剥到 meta
    return doc


# ---------------------------------------------------------------- sidecar 合并

REPLACE_KEYS = ('phases', 'events', 'history', 'sourceEvidence', 'overrides', 'cost')


def merge_meta(doc, meta):
    """把 sidecar 信息合并进契约。

    - run / run.outcome / meta：浅合并（sidecar 优先，None 不覆盖已有值）
    - phases / events / history / cost / sourceEvidence / overrides：整体替换
    - worksLabel：{workId: {label, note}} 补丁
    - toolStageTotals / toolClaimStats：工具管线聚合口径（时间线没有三段拆分时用）
    """
    if not meta:
        return doc
    doc = copy.deepcopy(doc)
    for k in REPLACE_KEYS:
        if meta.get(k) is not None:
            doc[k] = meta[k]
    for k, v in (meta.get('run') or {}).items():
        if v is None:
            continue
        if k == 'outcome':
            doc['run']['outcome'] = {**(doc['run'].get('outcome') or {}),
                                     **{kk: vv for kk, vv in v.items() if vv is not None}}
        else:
            doc['run'][k] = v
    meta_updates = {k: v for k, v in (meta.get('meta') or {}).items() if v is not None}
    for k in ('toolStageTotals', 'toolClaimStats', 'phaseLabels'):
        if meta.get(k) is not None:
            meta_updates[k] = meta[k]
    if meta_updates:
        doc.setdefault('meta', {}).update(meta_updates)
    for wid, patch in (meta.get('worksLabel') or {}).items():
        for w in doc.get('works') or []:
            if w['id'] == wid:
                w.update({k: v for k, v in patch.items() if v is not None})
    for m in doc['members']:
        p = (meta.get('members') or {}).get(m['id'])
        if p:
            m.update({k: v for k, v in p.items() if v is not None})
    if meta.get('phases') is None and meta.get('phaseLabels'):
        for p in doc.get('phases') or []:
            key = '/'.join(p.get('kinds') or [])
            if key in meta['phaseLabels']:
                p['label'] = meta['phaseLabels'][key]
    # 时间线派生的审批统计并入 meta.derived（sidecar 可覆盖）
    tl = doc.pop('_timeline', {})
    wait = meta.get('approvalWaitSeconds')
    if wait is not None or tl:
        doc_meta = doc.setdefault('meta', {})
        derived = doc_meta['derived'] = doc_meta.get('derived') or {}
        if wait is not None:
            derived['approvalWaitSeconds'] = wait
        if tl:
            derived.setdefault('approvalsRequested', len(tl.get('approvals', [])))
    return doc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--in', dest='src', required=True, help='逐事件 markdown 时间线')
    ap.add_argument('--out', required=True, help='输出契约 JSON')
    ap.add_argument('--meta', help='sidecar JSON（run 元数据/历史/成本/证据/标签）')
    ap.add_argument('--date', help='run 日期 YYYY-MM-DD，用于还原绝对墙钟')
    ap.add_argument('--tz', default='+08:00')
    ap.add_argument('--indent', type=int, default=1)
    a = ap.parse_args()

    doc = build(a.src, date=a.date, tz=a.tz)
    meta = json.load(open(a.meta, encoding='utf-8')) if a.meta else None
    doc = merge_meta(doc, meta)
    doc.pop('_timeline', None)
    if not doc['run'].get('id'):
        m = re.search(r'run[ _-]?([0-9a-f]{6,})', a.src)
        doc['run']['id'] = m.group(1) if m else 'unknown'
    json.dump(doc, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=a.indent)
    n = lambda x: len(x) if x else 0
    print('✓ %s → %s' % (a.src, a.out))
    print('  members=%d works=%d phases=%d requests=%d tools=%d events=%s history=%s span=%.3fs clockDrift=%.3fs'
          % (n(doc['members']), n(doc['works']), n(doc['phases']), n(doc['requests']),
             n(doc['tools']), n(doc['events']), n(doc['history']),
             doc['run']['spanSeconds'], doc['meta']['derived'].get('clockDriftSeconds', 0)))
    miss = [k for k, v in (('phases', doc['phases']), ('requests', doc['requests']),
                           ('tools', doc['tools']), ('history', doc['history']),
                           ('events', doc['events'])) if not v]
    if miss:
        print('  降级：缺 %s（对应章节将跳过或由 metrics 自动生成）' % ', '.join(miss))


if __name__ == '__main__':
    main()
