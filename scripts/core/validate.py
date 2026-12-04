#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验器：契约 JSON 的结构校验 + 一致性交叉校验（渲染前的硬门禁）。

设计原则
--------
1. **第二实现**：本文件不复用 metrics.py 的聚合代码，所有交叉校验量（区间并集、
   分位数、分组求和）都在这里独立重算一遍，与 metrics 的结果对账。
   两边一致才说明「指标层没有算错」，这是模板可复用的底线。
2. **错误分级**：
   - error  → 数据自相矛盾或结构非法，**必须阻断渲染**（退出码 1）；
   - warn   → 口径可疑、缺披露、可能影响解读，允许渲染但必须出现在输出里。
3. **容差显式**：时间 0.05 s / 相对 0.5%，token 计数必须**精确相等**
   （token 是整数，任何差值都意味着漏算或重复计）。
4. 校验只看契约与 metrics 的产物，不看页面文案；文案由 rules 的阈值单测保证。

用法
----
    python3 core/validate.py example/input.f37d00ed.json
    python3 core/validate.py in.json --json report.json --quiet
    build.py 会在渲染前自动调用；有 error 时拒绝出图（--force 可跳过）。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCHEMA = os.path.join(_ROOT, 'schema', 'run-analysis.schema.json')

TOL_ABS = 0.05          # 秒：绝对容差
TOL_REL = 0.005         # 相对容差 0.5%
TOL_PHASE = 1.0         # 秒：阶段拼接允许的缝隙（阶段由聚类推断，端点可 snapping）
TOL_PCT = 0.05          # 百分点：比率类对账容差


# ------------------------------------------------------------------ 工具
def close(a, b, atol=TOL_ABS, rtol=TOL_REL):
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) <= max(atol, rtol * max(abs(float(a)), abs(float(b))))


def union(iv):
    """区间并集总长（独立实现，用于对账 metrics 的 coveredDuration）。"""
    seg = sorted([(a, b) for a, b in iv if a is not None and b is not None and b > a])
    tot, ce = 0.0, None
    for a, b in seg:
        if ce is None or a > ce:
            tot += b - a
            ce = b
        elif b > ce:
            tot += b - ce
            ce = b
    return tot


def pctl(vals, q):
    """最近秩法分位数（独立实现）。"""
    v = sorted(x for x in vals if x is not None)
    if not v:
        return None
    k = max(0, min(len(v) - 1, int(math.ceil(q * len(v))) - 1))
    return v[k]


def s(vals):
    """忽略 None 的求和。"""
    return sum(v for v in vals if v is not None)


def has(vals):
    return [v for v in vals if v is not None]


def iso_secs(a, b):
    """两个 ISO8601 时刻之差（秒）；解析失败返回 None。"""
    try:
        fa = datetime.fromisoformat(str(a).replace('Z', '+00:00'))
        fb = datetime.fromisoformat(str(b).replace('Z', '+00:00'))
        return (fb - fa).total_seconds()
    except Exception:
        return None


class Report:
    def __init__(self, path):
        self.path = path
        self.errors, self.warnings, self.notes = [], [], []

    def err(self, code, msg):
        self.errors.append({'code': code, 'msg': msg})

    def warn(self, code, msg):
        self.warnings.append({'code': code, 'msg': msg})

    def note(self, msg):
        self.notes.append(msg)

    @property
    def ok(self):
        return not self.errors

    def to_dict(self):
        return {'path': self.path, 'ok': self.ok, 'errors': self.errors,
                'warnings': self.warnings, 'notes': self.notes}


# ------------------------------------------------------------------ 1 结构
def check_schema(doc, R, schema_path=_SCHEMA):
    if not os.path.exists(schema_path):
        R.warn('SCHEMA-MISSING', '找不到 schema 文件 %s，跳过结构校验' % schema_path)
        return
    try:
        import jsonschema
    except Exception:
        R.warn('SCHEMA-SKIP', '未安装 jsonschema，跳过 JSON Schema 结构校验'
                              '（pip install jsonschema 可启用）')
        return
    with open(schema_path, encoding='utf-8') as f:
        schema = json.load(f)
    v = jsonschema.Draft202012Validator(schema)
    errs = sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path))
    for e in errs[:40]:
        loc = '/'.join(str(p) for p in e.absolute_path) or '(root)'
        R.err('SCHEMA', '%s：%s' % (loc, e.message[:200]))
    if len(errs) > 40:
        R.err('SCHEMA', '另有 %d 条结构错误未列出' % (len(errs) - 40))
    if not errs:
        R.note('结构校验通过（JSON Schema draft 2020-12）')


# ------------------------------------------------------------------ 2 引用与取值域
def check_refs(doc, R):
    mids = {m.get('id') for m in (doc.get('members') or [])}
    wids = {w.get('id') for w in (doc.get('works') or [])}
    pids = {p.get('id') for p in (doc.get('phases') or [])}
    span = (doc.get('run') or {}).get('spanSeconds')

    if not mids:
        R.err('REF-MEMBERS', 'members 为空：至少需要一个执行者')
    if not wids:
        R.warn('REF-WORKS', 'works 为空：§03 / §10 将无内容可画')

    for i, r in enumerate(doc.get('requests') or []):
        if r.get('member') not in mids:
            R.err('REF-REQ-MEMBER', 'requests[%d].member=%r 不在 members 中' % (i, r.get('member')))
        if r.get('work') is not None and r['work'] not in wids:
            R.err('REF-REQ-WORK', 'requests[%d].work=%r 不在 works 中' % (i, r['work']))
    for i, t in enumerate(doc.get('tools') or []):
        if t.get('member') not in mids:
            R.err('REF-TOOL-MEMBER', 'tools[%d].member=%r 不在 members 中' % (i, t.get('member')))
        if t.get('work') is not None and t['work'] not in wids:
            R.err('REF-TOOL-WORK', 'tools[%d].work=%r 不在 works 中' % (i, t['work']))
    for i, w in enumerate(doc.get('works') or []):
        if w.get('member') not in mids:
            R.err('REF-WORK-MEMBER', 'works[%d].member=%r 不在 members 中' % (i, w.get('member')))
        if w.get('phase') is not None and pids and w['phase'] not in pids:
            R.err('REF-WORK-PHASE', 'works[%d].phase=%r 不在 phases 中' % (i, w.get('phase')))

    # 取值域：时间、token、比率
    def span_chk(kind, arr):
        for i, x in enumerate(arr):
            a, b = x.get('start'), x.get('end')
            if a is None and b is None and x.get('dur') is None:
                R.err('TIME-MISSING', '%s[%d] 既无 start/end 也无 dur，无法定位' % (kind, i))
                continue
            if a is not None and b is not None:
                if b < a - TOL_ABS:
                    R.err('TIME-NEG', '%s[%d] end(%s) < start(%s)' % (kind, i, b, a))
                if a < -TOL_ABS:
                    R.err('TIME-NEG-START', '%s[%d] start=%s < 0（时间必须是相对 run 起点的秒）'
                          % (kind, i, a))
                if span is not None and b > span + max(TOL_ABS, TOL_REL * span):
                    R.err('TIME-OVER', '%s[%d] end=%s 超出 run.spanSeconds=%s'
                          % (kind, i, b, span))
    for kind in ('requests', 'tools', 'works', 'phases'):
        span_chk(kind, doc.get(kind) or [])

    for i, r in enumerate(doc.get('requests') or []):
        inp, cr, out = r.get('input'), r.get('cacheRead'), r.get('output')
        if inp is not None and cr is not None and cr > inp:
            R.err('TOK-CR-GT-IN', 'requests[%d] cacheRead(%s) > input(%s)：'
                                  'input 应已包含命中部分' % (i, cr, inp))
        for nm, v in (('input', inp), ('cacheRead', cr), ('output', out)):
            if v is not None and (v < 0 or float(v) != int(v)):
                R.err('TOK-INT', 'requests[%d].%s=%r 必须是非负整数' % (i, nm, v))

    run = doc.get('run') or {}
    d = iso_secs(run.get('startedAt'), run.get('endedAt'))
    if d is not None and run.get('spanSeconds') is not None and not close(d, run['spanSeconds'], 0.2, 0.002):
        R.warn('RUN-SPAN', 'run.spanSeconds=%s 与 startedAt/endedAt 之差 %s 不一致'
               % (run['spanSeconds'], round(d, 3)))

    # work 区间应包住其请求 / 工具（口径提示，不阻断）
    wmap = {w['id']: w for w in (doc.get('works') or [])}
    out_of = 0
    for arr in ('requests', 'tools'):
        for x in (doc.get(arr) or []):
            w = wmap.get(x.get('work'))
            if not w or x.get('start') is None or w.get('start') is None:
                continue
            if x['start'] < w['start'] - 0.5 or (x.get('end') or x['start']) > (w.get('end') or 0) + 0.5:
                out_of += 1
    if out_of:
        R.warn('CONTAIN', '%d 条请求/工具的时间落在其 work 区间之外 >0.5 s，'
                          '请确认 work 的 start/end 是否按事件时刻重算' % out_of)


# ------------------------------------------------------------------ 3 阶段拼接
def check_phases(doc, R):
    ph = [p for p in (doc.get('phases') or []) if p.get('start') is not None]
    span = (doc.get('run') or {}).get('spanSeconds')
    if not ph:
        R.warn('PHASE-EMPTY', '没有 phases：§02 与阶段维度的所有结论将降级')
        return
    ph.sort(key=lambda p: p['start'])
    for a, b in zip(ph, ph[1:]):
        gap = b['start'] - (a.get('end') or 0)
        if gap > TOL_PHASE:
            R.warn('PHASE-GAP', '阶段 %s 与 %s 之间有 %s s 空档（>%s s）'
                   % (a.get('id'), b.get('id'), round(gap, 3), TOL_PHASE))
        if gap < -TOL_PHASE:
            R.err('PHASE-OVERLAP', '阶段 %s 与 %s 重叠 %s s' % (a.get('id'), b.get('id'),
                                                                 round(-gap, 3)))
    if span is not None:
        wall = s([(p.get('end') or 0) - (p.get('start') or 0) for p in ph])
        if not close(wall, span, TOL_PHASE, TOL_REL):
            R.err('PHASE-SUM', 'Σ 阶段墙钟 %s ≠ run.spanSeconds %s（差 %s s）'
                  % (round(wall, 3), span, round(wall - span, 3)))
        if abs(ph[0]['start']) > TOL_PHASE:
            R.warn('PHASE-HEAD', '首个阶段从 %s s 开始，未覆盖 run 起点' % ph[0]['start'])
        if abs((ph[-1].get('end') or 0) - span) > TOL_PHASE:
            R.warn('PHASE-TAIL', '末个阶段止于 %s s，与 run.spanSeconds %s 相差 %s s'
                  % (ph[-1].get('end'), span, round(span - (ph[-1].get('end') or 0), 3)))
    ids = [p.get('id') for p in (doc.get('phases') or [])]
    if len(set(ids)) != len(ids):
        R.err('PHASE-DUP', 'phases 存在重复 id')


# ------------------------------------------------------------------ 4 与 metrics 对账
def check_metrics(doc, M, R):
    span = M.get('span')
    reqs = doc.get('requests') or []
    tools = doc.get('tools') or []
    n_req, n_tool = len(reqs), len(tools)

    # 4.1 计数
    if M['counts']['requests'] != n_req:
        R.err('CNT-REQ', "metrics 请求数 %s ≠ 契约条数 %d" % (M['counts']['requests'], n_req))
    if M['counts']['tools'] != n_tool:
        R.err('CNT-TOOL', "metrics 工具数 %s ≠ 契约条数 %d" % (M['counts']['tools'], n_tool))
    if M['counts']['works'] != len(doc.get('works') or []):
        R.err('CNT-WORK', "metrics work 数 %s ≠ 契约条数 %d"
              % (M['counts']['works'], len(doc.get('works') or [])))
    if M['counts']['members'] != len(doc.get('members') or []):
        R.err('CNT-MEMBER', "metrics 成员数 %s ≠ 契约条数 %d"
              % (M['counts']['members'], len(doc.get('members') or [])))

    # 4.2 token 总量（独立重算）
    ti = s([r.get('input') for r in reqs])
    tc = s([r.get('cacheRead') for r in reqs])
    to = s([r.get('output') for r in reqs])
    for nm, mine, their in (('input', ti, M['tokens']['input']),
                            ('cacheRead', tc, M['tokens']['cacheRead']),
                            ('output', to, M['tokens']['output'])):
        if their is not None and mine != their:
            R.err('TOK-TOTAL', 'tokens.%s=%s 与逐条求和 %s 不符' % (nm, their, mine))
    if M['tokens'].get('fresh') is not None and ti is not None:
        if M['tokens']['fresh'] != ti - tc:
            R.err('TOK-FRESH', "fresh=%s ≠ input−cacheRead=%s"
                  % (M['tokens']['fresh'], ti - tc))
    if M['tokens'].get('hitPct') is not None and ti:
        if abs(M['tokens']['hitPct'] - 100.0 * tc / ti) > TOL_PCT:
            R.err('TOK-HIT', "hitPct=%s ≠ cacheRead/input=%s"
                  % (M['tokens']['hitPct'], round(100.0 * tc / ti, 4)))

    # 4.3 阶段维度必须与总量精确对账（防重复计数 / 漏计）
    ph = M.get('phases') or []
    if ph:
        for nm, key in (('input', 'input'), ('cacheRead', 'cacheRead'), ('output', 'output')):
            tot = M['tokens'].get(key)
            if tot is None:
                continue
            got = s([p.get(nm) for p in ph])
            if got != tot:
                R.err('PHASE-TOK', 'Σ 阶段 %s=%s ≠ 全 run %s（阶段归属存在重复或遗漏）'
                      % (nm, got, tot))
        if s([p.get('nreq') for p in ph]) != M['counts']['requests']:
            R.err('PHASE-NREQ', 'Σ 阶段请求数 %s ≠ %s'
                  % (s([p.get('nreq') for p in ph]), M['counts']['requests']))
        if s([p.get('ntool') for p in ph]) != M['counts']['tools']:
            R.err('PHASE-NTOOL', 'Σ 阶段工具数 %s ≠ %s'
                  % (s([p.get('ntool') for p in ph]), M['counts']['tools']))
        if span is not None and not close(s([p.get('wall') for p in ph]), span, TOL_PHASE, TOL_REL):
            R.err('PHASE-WALL', 'Σ 阶段墙钟 %s ≠ span %s'
                  % (round(s([p.get('wall') for p in ph]), 3), span))
        for p in ph:
            for k in ('wallPct', 'inputPct', 'outputPct'):
                if p.get(k) is not None and not (-TOL_PCT <= p[k] <= 100 + TOL_PCT):
                    R.err('PCT-RANGE', '阶段 %s 的 %s=%s 超出 0–100' % (p.get('id'), k, p[k]))

    # 4.4 成员维度对账
    mem = M.get('members') or []
    if mem:
        if s([m.get('input') for m in mem]) != (M['tokens'].get('input') or 0):
            R.err('MEM-TOK', 'Σ 成员 input=%s ≠ 全 run %s'
                  % (s([m.get('input') for m in mem]), M['tokens'].get('input')))
        if s([m.get('nreq') for m in mem]) != M['counts']['requests']:
            R.err('MEM-NREQ', 'Σ 成员请求数 %s ≠ %s'
                  % (s([m.get('nreq') for m in mem]), M['counts']['requests']))
        for m in mem:
            if m.get('util') is not None and not (-TOL_PCT <= m['util'] <= 100 + TOL_PCT):
                R.err('MEM-UTIL', '成员 %s 利用率 %s 超出 0–100' % (m.get('id'), m['util']))
            if span is not None and m.get('busy') is not None and m['busy'] > span + TOL_ABS:
                R.err('MEM-BUSY', '成员 %s 忙碌 %s s > span %s s' % (m.get('id'), m['busy'], span))
            iv = [(a, b) for a, b in (m.get('idle') or [])]
            if iv and span is not None and s([b - a for a, b in iv]) > span + TOL_ABS:
                R.err('MEM-IDLE', '成员 %s 空闲合计 %s s > span %s s'
                      % (m.get('id'), round(s([b - a for a, b in iv]), 3), span))

    # 4.5 并发 / 利用率（独立重算区间并集）
    c = M.get('concurrency') or {}
    m_iv = [(r.get('start'), r.get('end')) for r in reqs if r.get('start') is not None]
    t_iv = [(t.get('start'), t.get('end')) for t in tools if t.get('start') is not None]
    my_union = union(m_iv)
    my_busy = union(m_iv + t_iv)
    my_sum = s([(r.get('end') or 0) - (r.get('start') or 0) for r in reqs
                if r.get('start') is not None])
    if c.get('modelUnion') is not None and not close(my_union, c['modelUnion'], 0.2, TOL_REL):
        R.err('UNI-MODEL', 'concurrency.modelUnion=%s 与独立重算 %s 不符'
              % (round(c['modelUnion'], 3), round(my_union, 3)))
    if c.get('busyUnion') is not None and not close(my_busy, c['busyUnion'], 0.2, TOL_REL):
        R.err('UNI-BUSY', 'concurrency.busyUnion=%s 与独立重算 %s 不符'
              % (round(c['busyUnion'], 3), round(my_busy, 3)))
    if c.get('modelSum') is not None and not close(my_sum, c['modelSum'], 0.2, TOL_REL):
        R.err('SUM-MODEL', 'concurrency.modelSum=%s 与独立重算 %s 不符'
              % (round(c['modelSum'], 3), round(my_sum, 3)))
    if c.get('modelUnion') is not None and c.get('modelSum') is not None:
        if c['modelUnion'] > c['modelSum'] + TOL_ABS:
            R.err('UNI-GT-SUM', '并集 %s > 求和 %s：区间并集不可能大于求和'
                  % (c['modelUnion'], c['modelSum']))
        if c.get('speedup') is not None and c['modelUnion'] > 0:
            exp = c['modelSum'] / c['modelUnion']
            if not close(exp, c['speedup'], 0.01, TOL_REL):
                R.err('SPEEDUP', 'speedup=%s ≠ modelSum/modelUnion=%s'
                      % (round(c['speedup'], 4), round(exp, 4)))
    if span is not None:
        for k in ('busyUnion', 'criticalPath', 'modelUnion', 'toolUnion'):
            if c.get(k) is not None and c[k] > span + max(TOL_ABS, TOL_REL * span):
                R.err('UNI-OVER-SPAN', '%s=%s > span=%s' % (k, round(c[k], 3), span))
        for k in ('busyPctSpan', 'modelUnionPctSpan', 'criticalPathPctSpan', 'globalUtil',
                  'fleetUtil'):
            if c.get(k) is not None and not (-TOL_PCT <= c[k] <= 100 + TOL_PCT):
                R.err('PCT-RANGE', 'concurrency.%s=%s 超出 0–100' % (k, c[k]))
        if c.get('criticalPath') is not None and c['criticalPath'] < my_busy - 0.2:
            R.warn('CRIT-PATH', 'criticalPath=%s 小于全局忙碌并集 %s，请确认口径'
                   % (round(c['criticalPath'], 3), round(my_busy, 3)))

    # 4.6 延迟分位（独立重算，最近秩法）
    lat = M.get('latency') or {}
    durs = [r.get('dur') for r in reqs if r.get('dur') is not None]
    if durs and lat.get('n') is not None:
        if lat['n'] != len(durs):
            R.err('LAT-N', 'latency.n=%s ≠ 有 dur 的请求数 %d' % (lat['n'], len(durs)))
        for nm, q in (('p90', 0.90), ('p99', 0.99), ('median', 0.50)):
            if lat.get(nm) is None:
                continue
            exp = pctl(durs, q)
            if not close(exp, lat[nm], 1e-6, 1e-9):
                R.err('LAT-PCTL', 'latency.%s=%s ≠ 最近秩法重算 %s（口径必须一致）'
                      % (nm, lat[nm], exp))
        if lat.get('max') is not None and not close(max(durs), lat['max'], 1e-6, 1e-9):
            R.err('LAT-MAX', 'latency.max=%s ≠ %s' % (lat['max'], max(durs)))
        if lat.get('mean') is not None and not close(sum(durs) / len(durs), lat['mean'], 0.006, 0):
            R.err('LAT-MEAN', 'latency.mean=%s ≠ %s（mean 允许四舍五入到 2 位小数）'
                  % (lat['mean'], round(sum(durs) / len(durs), 6)))

    # 4.7 输出分档：计数与 token 必须精确对账
    bk = M.get('buckets') or {}
    rows = bk.get('rows') or []
    if rows:
        if s([r.get('n') for r in rows]) != len(reqs):
            R.err('BUCKET-N', 'Σ 分档请求数 %s ≠ %d（分档必须互斥且穷尽）'
                  % (s([r.get('n') for r in rows]), len(reqs)))
        if bk.get('n') is not None and bk['n'] != len(reqs):
            R.err('BUCKET-TOTAL', 'buckets.n=%s ≠ %d' % (bk['n'], len(reqs)))
        for nm in ('input', 'output'):
            tot = s([r.get(nm) for r in rows])
            ref = M['tokens'].get(nm)
            if ref is not None and tot is not None and tot != ref:
                R.err('BUCKET-TOK', 'Σ 分档 %s=%s ≠ 全 run %s' % (nm, tot, ref))

    # 4.8 工具三段管线
    tl = M.get('tools') or {}
    st = tl.get('stage') or {}
    if st.get('prepare') is not None:
        parts = s([st.get('prepare'), st.get('run'), st.get('result')])
        tot = st.get('cliTotal')
        if tot and not close(parts, tot, max(0.5, 0.01 * tot), 0.01):
            R.err('TOOL-STAGE', '三段合计 %s ≠ CLI 总时长 %s' % (round(parts, 3), round(tot, 3)))
        if st.get('cliCount') is not None and tl.get('cliCount') is not None \
                and st['cliCount'] != tl['cliCount']:
            R.err('TOOL-STAGE-N', 'stage.cliCount=%s ≠ tools.cliCount=%s'
                  % (st['cliCount'], tl['cliCount']))
    if tl.get('durSum') is not None:
        my = s([(t.get('end') or 0) - (t.get('start') or 0) for t in tools
                if t.get('start') is not None]) or s([t.get('dur') for t in tools])
        if not close(my, tl['durSum'], 0.5, TOL_REL):
            R.err('TOOL-DUR', 'tools.durSum=%s 与独立重算 %s 不符'
                  % (round(tl['durSum'], 3), round(my, 3)))
    if tl.get('union') is not None:
        myu = union(t_iv)
        if not close(myu, tl['union'], 0.5, TOL_REL):
            R.err('TOOL-UNI', 'tools.union=%s 与独立重算 %s 不符'
                  % (round(tl['union'], 3), round(myu, 3)))
    fails = len([t for t in tools if t.get('ok') is False])
    if tl.get('fails') is not None and tl['fails'] != fails:
        R.err('TOOL-FAIL', 'tools.fails=%s ≠ 契约中 ok=false 的条数 %d' % (tl['fails'], fails))

    # 4.9 历史对照：本次 run 那一行必须与本页数字一致
    hist = M.get('history') or {}
    rows_h = hist.get('rows') or []
    cur = [r for r in rows_h if r.get('current')]
    if rows_h:
        if len(cur) != 1:
            R.err('HIST-CURRENT', 'history 中 current=true 的行数为 %d，必须恰好 1 行' % len(cur))
        ids = [r.get('run') for r in rows_h]
        if len(set(ids)) != len(ids):
            R.err('HIST-DUP', 'history 存在重复 run id')
        if len(cur) == 1:
            r0 = cur[0]
            pairs = [('wall', span, 0.5, TOL_REL), ('requests', n_req, 0, 0),
                     ('input', M['tokens'].get('input'), 0, 0),
                     ('output', M['tokens'].get('output'), 0, 0),
                     ('freshInput', M['tokens'].get('fresh'), 0, 0),
                     ('hitRate', M['cache'].get('overallPct') if M.get('cache') else None,
                      TOL_PCT, 0)]
            for nm, exp, atol, rtol in pairs:
                got = r0.get(nm)
                if got is None or exp is None:
                    continue
                if not close(got, exp, atol, rtol):
                    R.err('HIST-CUR-%s' % nm.upper(),
                          'history 本次 run 的 %s=%s 与本页重算 %s 不一致' % (nm, got, exp))
            if r0.get('tools') is not None and n_tool and r0['tools'] != n_tool:
                disclosed = any('工具' in str(o.get('name', ''))
                                for o in ((doc.get('overrides') or {}).get('metrics') or []))
                msg = ('history 本次 run 的工具数 %s ≠ 端到端 %d'
                       '（若报告口径只算 CLI，请在 overrides 里披露）' % (r0['tools'], n_tool))
                if disclosed:
                    R.note('工具数口径差异已在 overrides.metrics 披露：' + msg)
                else:
                    R.warn('HIST-CUR-TOOLS', msg)

    # 4.10 可用性开关必须与真实缺项一致
    av = M.get('availability') or {}
    need = {'cache': M['tokens'].get('cacheRead'), 'tokens': M['tokens'].get('input'),
            'latency': lat.get('n'), 'toolpipe': tl.get('n'), 'history': len(rows_h) or None,
            'events': len(M.get('events') or []) or None,
            'gantt': len(mem) or None, 'buckets': len(rows) or None}
    for k, v in need.items():
        if av.get(k) and v in (None, 0):
            R.err('AVAIL-%s' % k.upper(), 'availability.%s=True 但对应数据为空' % k)
        if (k in av) and (not av[k]) and v not in (None, 0):
            R.warn('AVAIL-%s' % k.upper(), 'availability.%s=False 但数据似乎存在（%s），'
                                           '请检查降级判据' % (k, v))
    for g in (av.get('gaps') or []):
        if not g.get('reason'):
            R.err('AVAIL-GAP', '缺口项缺少 reason 字段：%r' % (g,))


# ------------------------------------------------------------------ 5 披露完整性
def check_disclosure(doc, M, R):
    meta = doc.get('meta') or {}
    reqs = doc.get('requests') or []
    # 混合口径必须披露：部分请求有 cacheRead、部分没有
    cr = [r.get('cacheRead') for r in reqs]
    if cr and any(x is None for x in cr) and any(x is not None for x in cr):
        R.warn('MIXED-CACHE', '%d/%d 条请求缺 cacheRead：命中率口径不完整，'
                              '必须在 meta 或 overrides 中说明' % (len([x for x in cr if x is None]),
                                                                    len(cr)))
    dur = [r.get('dur') for r in reqs]
    if dur and any(x is None for x in dur):
        R.warn('MIXED-DUR', '%d 条请求缺 dur：延迟分位与并发并集只覆盖有 dur 的子集'
               % len([x for x in dur if x is None]))
    if meta.get('crossChecked') and not (meta.get('clock') and meta.get('pairingNote')):
        R.warn('META-CROSS', 'meta.crossChecked=true 但未给出 clock / pairingNote，'
                             '「已交叉核对」的主张缺乏可复核依据')
    if not meta.get('trustBoundary'):
        R.warn('META-TRUST', 'meta.trustBoundary 缺失：页面无法声明哪些数字来自实测、'
                             '哪些来自推断')
    for i, o in enumerate((doc.get('overrides') or {}).get('metrics') or []):
        miss = [k for k in ('name', 'templateValue', 'reportValue', 'scope', 'resolution')
                if not o.get(k)]
        if miss:
            R.warn('OVERRIDE-FIELD', 'overrides.metrics[%d] 缺字段 %s' % (i, '、'.join(miss)))
    for i, e in enumerate(doc.get('sourceEvidence') or []):
        miss = [k for k in ('id', 'kind', 'ref') if not e.get(k)]
        if miss:
            R.warn('EVIDENCE-FIELD', 'sourceEvidence[%d] 缺字段 %s' % (i, '、'.join(miss)))
    ev_ids = {e.get('id') for e in (doc.get('sourceEvidence') or [])}
    for i, r_ in enumerate((doc.get('meta') or {}).get('risks') or []):
        if isinstance(r_, dict) and r_.get('evidence') and r_['evidence'] not in ev_ids:
            R.warn('EVIDENCE-REF', 'meta.risks[%d] 引用了不存在的 sourceEvidence id=%s'
                   % (i, r_['evidence']))
    cost = doc.get('cost') or {}
    if not cost.get('unitPrices'):
        R.note('未提供模型单价：页面不输出任何金额（这是预期降级，不是错误）')
    if cost.get('currency') and not cost.get('unitPrices'):
        R.warn('COST-PARTIAL', 'cost.currency 有值但 unitPrices 为空，金额无法计算')


# ------------------------------------------------------------------ 入口
def validate(doc, schema_path=_SCHEMA, with_metrics=True):
    R = Report('<doc>')
    check_schema(doc, R, schema_path)
    check_refs(doc, R)
    check_phases(doc, R)
    M = None
    if with_metrics and R.ok:
        try:
            import metrics
            M = metrics.compute(doc)
            check_metrics(doc, M, R)
        except Exception as e:                      # 指标层崩溃 = 数据不可用
            R.err('METRICS-CRASH', 'metrics.compute 抛异常：%s: %s' % (type(e).__name__, e))
    elif with_metrics:
        R.warn('METRICS-SKIP', '结构校验未通过，跳过一致性对账')
    check_disclosure(doc, M, R)
    return R.to_dict() | {'metrics': M}


def validate_file(path, schema_path=_SCHEMA, with_metrics=True):
    with open(path, encoding='utf-8') as f:
        doc = json.load(f)
    out = validate(doc, schema_path, with_metrics)
    out['path'] = path
    return out


def main():
    ap = argparse.ArgumentParser(description='run 分析契约校验器（渲染前硬门禁）')
    ap.add_argument('input', help='契约 JSON')
    ap.add_argument('--schema', default=_SCHEMA, help='JSON Schema 路径')
    ap.add_argument('--no-metrics', action='store_true', help='只做结构校验，不做一致性对账')
    ap.add_argument('--json', dest='json_out', default=None, help='把完整结果写入 JSON')
    ap.add_argument('--quiet', action='store_true', help='只在失败时输出')
    a = ap.parse_args()
    r = validate_file(a.input, a.schema, with_metrics=not a.no_metrics)
    if a.json_out:
        with open(a.json_out, 'w', encoding='utf-8') as f:
            json.dump({k: v for k, v in r.items() if k != 'metrics'}, f,
                      ensure_ascii=False, indent=1)
    if r['ok'] and a.quiet:
        return 0
    print('%s %s' % ('PASS' if r['ok'] else 'FAIL', r['path']))
    print('  error %d · warning %d' % (len(r['errors']), len(r['warnings'])))
    for e in r['errors']:
        print('  [E] %-16s %s' % (e['code'], e['msg']))
    for w in r['warnings']:
        print('  [W] %-16s %s' % (w['code'], w['msg']))
    for n in r['notes']:
        print('  [i] %s' % n)
    return 0 if r['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
