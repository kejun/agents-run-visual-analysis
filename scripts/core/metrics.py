#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""指标层：契约 JSON → 全部聚合指标（M 字典）。

三条硬规则：
1. 缺数据一律给 None，绝不用 0 顶替——下游按 None 触发章节降级。
2. 所有区间量（忙碌时长、利用率）用「区间并集」coveredDuration 计算，
   不用求和，否则并发场景会算出 >100% 的利用率。
3. 本层只做算术，不下判断、不写文案；判断与措辞在 rules.py。

对外接口：
    M = compute(doc)          # doc 为契约 dict
    M['availability']         # 各章节是否可渲染 + 缺口清单
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict

BUCKET_EDGES = [200, 500, 1000]        # §05 档位错位：按单次输出 token 互斥分档
COLOR_EDGES = [200, 1000, 10000]       # §04 延迟点阵：输出档位配色（探测型 / 中 / 长 / 超长）
COLOR_NAMES = ['探测型', '中等生成', '长生成', '超长生成']
IDLE_NOTICE = 0.8                      # 秒：超过则记为一次可感知空闲
PHASE_TAIL_SNAP = 1.0                  # 秒：末阶段与 span 的差小于此值则吸附到 span


# ---------------------------------------------------------------- 基础工具

def union(intervals):
    """区间并集总长（coveredDuration）。intervals: [(start, end)]，忽略 None。"""
    iv = sorted((s, e) for s, e in intervals if s is not None and e is not None and e > s)
    tot, cs, ce = 0.0, None, None
    for s, e in iv:
        if cs is None:
            cs, ce = s, e
        elif s <= ce:
            ce = max(ce, e)
        else:
            tot += ce - cs
            cs, ce = s, e
    if cs is not None:
        tot += ce - cs
    return tot


def complement(intervals, lo, hi):
    """[lo, hi] 减去区间集，返回空闲段列表。"""
    iv = sorted((max(s, lo), min(e, hi)) for s, e in intervals
                if s is not None and e is not None and e > s)
    out, cur = [], lo
    for s, e in iv:
        if s > cur:
            out.append((cur, s))
        cur = max(cur, e)
    if cur < hi:
        out.append((cur, hi))
    return out


def _max_cr(mreqs):
    """该成员单次请求的最大命中量，及该次的命中率（用于判断命中量是否封顶）。"""
    cand = [x for x in mreqs if x.get('cacheRead') is not None]
    if not cand:
        return None
    b = max(cand, key=lambda x: x['cacheRead'])
    return dict(cr=b['cacheRead'], hitPct=pct(b['cacheRead'], b['input'], 0),
                input=b['input'])


def _tier(o):
    """输出 token 落在 COLOR_EDGES 的哪一档。"""
    for i, e in enumerate(COLOR_EDGES):
        if o is not None and o < e:
            return i
    return len(COLOR_EDGES)


def nearest_rank(sorted_vals, q):
    """最近秩法分位数：P_q = x[ceil(q*n)-1]。空列表返回 None。"""
    n = len(sorted_vals)
    if not n:
        return None
    k = max(1, min(n, math.ceil(q * n)))
    return sorted_vals[k - 1]


def r(x, nd=3):
    return None if x is None else round(x, nd)


def pct(part, whole, nd=6):
    """百分比。精度统一保留 6 位，展示层（fmt.pf）再按需要四舍五入，
    避免「先舍到 2 位、再舍到 1 位」产生与原始报告不一致的尾数。"""
    if part is None or not whole:
        return None
    return round(part / whole * 100, 6)      # nd 仅保留兼容性，精度统一 6 位


def safe_sum(vals):
    vs = [v for v in vals if v is not None]
    return sum(vs) if vs else None


# ---------------------------------------------------------------- 可用性判定

def availability(doc, have):
    """按字段存在性判定每节是否可渲染，并给出缺口原因。"""
    reqs = doc.get('requests') or []
    tools = doc.get('tools') or []
    works = doc.get('works') or []
    hist = doc.get('history') or []
    av, gaps = {}, []

    def need(key, ok, section, reason):
        av[key] = bool(ok)
        if not ok:
            gaps.append(dict(section=section, reason=reason))

    need('gantt', works or reqs or tools, 'gantt',
         '缺 works / requests / tools，无法画泳道')
    need('phaseShares', bool(doc.get('phases')), 'phaseShares',
         '缺 phases 且无法从 works 推断（works 为空或无 kind）')
    need('workBars', bool(works) and (bool(reqs) or bool(tools)), 'workBars',
         '缺 works 或请求/工具明细，无法拆分 work 构成')
    need('latency', have['dur'], 'latency', '请求无耗时字段（dur/end 均缺）')
    need('buckets', have['out'] and have['inp'], 'buckets',
         '请求缺 input/output token，无法做档位错位分析')
    need('toolpipe', have['toolDur'], 'toolpipe', '缺工具调用或工具无耗时')
    need('tokens', have['inp'] and have['out'], 'tokens', '缺 token 计数')
    need('cache', have['cache'], 'cache',
         '日志未记录 cacheRead，缓存命中率与平台期分析整体跳过')
    need('plateau', have['cache'] and have['series'], 'plateau',
         '缺 cacheRead，或没有任何成员有 >=5 次请求可画逐请求曲线')
    need('history', len([h for h in hist if h.get('wall') is not None]) >= 2, 'history',
         '历史 run 少于 2 条（或无墙钟值），趋势对比跳过')
    need('events', True, 'events', '')
    need('costMoney', bool((doc.get('cost') or {}).get('unitPrices')), 'costMoney',
         '缺模型单价，页面不输出任何金额，只给 token 结构与折扣敏感性')
    if gaps:
        gaps = [g for g in gaps if g['reason']]
    av['gaps'] = gaps
    av['multiMember'] = len(doc.get('members') or []) > 1
    av['trustBoundary'] = list((doc.get('meta') or {}).get('trustBoundary') or [])
    return av


# ---------------------------------------------------------------- 主计算

def compute(doc):
    run = doc.get('run') or {}
    span = run.get('spanSeconds')
    reqs_all = doc.get('requests') or []
    tools_all = doc.get('tools') or []
    works_all = doc.get('works') or []
    members_def = doc.get('members') or []

    # ---- 请求/工具规范化：end 优先，其次 start+dur
    reqs = []
    for i, q in enumerate(reqs_all):
        st = q.get('start')
        en = q.get('end')
        dur = q.get('dur')
        if en is None and st is not None and dur is not None:
            en = st + dur
        if dur is None and st is not None and en is not None:
            dur = en - st
        reqs.append(dict(idx=i, seq=q.get('seq'), member=q.get('member'), work=q.get('work'),
                         attempt=q.get('attempt'), model=q.get('model'), provider=q.get('provider'),
                         start=st, end=en, dur=dur, input=q.get('input'),
                         cacheRead=q.get('cacheRead'), output=q.get('output'),
                         coldStart=q.get('coldStart'), ok=q.get('ok'), note=q.get('note')))
    tools = []
    for i, t in enumerate(tools_all):
        st, en, dur = t.get('start'), t.get('end'), t.get('dur')
        if en is None and st is not None and dur is not None:
            en = st + dur
        if dur is None and st is not None and en is not None:
            dur = en - st
        tools.append(dict(idx=i, seq=t.get('seq'), member=t.get('member'), work=t.get('work'),
                          kind=t.get('kind'), tool=t.get('tool'), cmd=t.get('cmd'),
                          target=t.get('target'), start=st, end=en, dur=dur,
                          stage=t.get('stage'), claims=t.get('claims'), prepares=t.get('prepares'),
                          approvalWait=t.get('approvalWait'), ok=t.get('ok'), note=t.get('note')))

    have = dict(
        dur=any(x['dur'] is not None for x in reqs),
        inp=any(x['input'] is not None for x in reqs),
        out=any(x['output'] is not None for x in reqs),
        cache=any(x['cacheRead'] is not None for x in reqs),
        toolDur=any(x['dur'] is not None for x in tools),
        series=False,
    )

    if span is None:
        cands = [x['end'] for x in reqs + tools if x.get('end') is not None] + \
                [w['end'] for w in works_all if w.get('end') is not None]
        span = round(max(cands), 3) if cands else None

    M = dict(run=run, span=span, counts=dict(requests=len(reqs), tools=len(tools),
                                             works=len(works_all), members=len(members_def)))

    # ---- 成员
    order = {m['id']: (m.get('order') if m.get('order') is not None else 999) for m in members_def}
    first_seen = {}
    for x in reqs + tools:
        if x['member'] is not None and x['start'] is not None:
            first_seen[x['member']] = min(first_seen.get(x['member'], 1e18), x['start'])
    for w in works_all:
        if w.get('member') and w.get('start') is not None:
            first_seen[w['member']] = min(first_seen.get(w['member'], 1e18), w['start'])
    ids = [m['id'] for m in members_def] or sorted(first_seen)
    ids = sorted(ids, key=lambda m: (order.get(m, 999), first_seen.get(m, 1e18), m))

    members = []
    for mid in ids:
        d = next((m for m in members_def if m['id'] == mid), {})
        mr = [x for x in reqs if x['member'] == mid]
        mt = [x for x in tools if x['member'] == mid]
        mw = [w for w in works_all if w.get('member') == mid]
        iv = [(x['start'], x['end']) for x in mr + mt if x['start'] is not None and x['end'] is not None]
        first = min([s for s, _ in iv], default=None)
        last = max([e for _, e in iv], default=None)
        busy = union(iv)
        members.append(dict(
            id=mid, label=d.get('label') or mid, role=d.get('role'), model=d.get('model'),
            kind=d.get('kind', 'agent'),
            first=r(first), last=r(last), active=r(last - first) if first is not None else None,
            busy=r(busy), util=pct(busy, last - first, 1) if first is not None and last > first else None,
            modelSec=r(safe_sum([x['dur'] for x in mr])), toolSec=r(safe_sum([x['dur'] for x in mt])),
            nreq=len(mr), ntool=len(mt), nwork=len(mw),
            input=safe_sum([x['input'] for x in mr]), cacheRead=safe_sum([x['cacheRead'] for x in mr]),
            output=safe_sum([x['output'] for x in mr]),
            hitPct=pct(safe_sum([x['cacheRead'] for x in mr]), safe_sum([x['input'] for x in mr]), 1),
            idle=[[r(a), r(b)] for a, b in complement([(w.get('start'), w.get('end')) for w in mw],
                                                      0, span or 0)] if mw else None,
            works=[w['id'] for w in mw],
            modelMarks=[[r(x['start']), r(x['end']), x['attempt'], x['work'], r(x['dur'])]
                        for x in sorted(mr, key=lambda z: z['start'] or 0) if x['start'] is not None],
            toolMarks=[[r(x['start']), r(x['end']), x['ok'], x['kind']]
                       for x in sorted(mt, key=lambda z: z['start'] or 0) if x['start'] is not None],
        ))
    M['members'] = members

    # ---- 并发与关键路径
    miv = [(x['start'], x['end']) for x in reqs if x['start'] is not None and x['end'] is not None]
    tiv = [(x['start'], x['end']) for x in tools if x['start'] is not None and x['end'] is not None]
    model_sum = safe_sum([x['dur'] for x in reqs if x['dur'] is not None])
    model_union = union(miv) if miv else None
    busy_union = union(miv + tiv) if (miv or tiv) else None
    # 关键路径：把 work 区间做并集（串行结构下 ≈ 墙钟）
    wiv = [(w['start'], w['end']) for w in works_all if w.get('start') is not None and w.get('end') is not None]
    crit = union(wiv) if wiv else None
    # 全局可感知空闲：work 并集的补集
    idle_segs = [(a, b) for a, b in complement(wiv, 0, span or 0)] if (wiv and span) else []
    alloc = safe_sum([m['active'] for m in members])
    busy_total = safe_sum([m['busy'] for m in members])
    M['concurrency'] = dict(
        modelSum=r(model_sum, 1), modelUnion=r(model_union, 1),
        speedup=r(model_sum / model_union, 2) if model_sum and model_union else None,
        modelUnionPctSpan=pct(model_union, span, 1),
        busyUnion=r(busy_union, 1), busyPctSpan=pct(busy_union, span, 2),
        criticalPath=r(crit, 1), criticalPathPctSpan=pct(crit, span, 2),
        agentSecondsAlloc=r(alloc, 0), agentSecondsBusy=r(busy_total, 0),
        globalUtil=pct(busy_total, alloc, 1),
        fleetUtil=pct(busy_total, (span or 0) * len(ids), 1) if ids and span else None,
        fleetAlloc=r((span or 0) * len(ids), 0),
        idleSegments=[[r(a, 1), r(b, 1)] for a, b in idle_segs if b - a > IDLE_NOTICE],
        idleCount=sum(1 for a, b in idle_segs if b - a > IDLE_NOTICE),
        toolUnion=r(union(tiv), 1) if tiv else None,
    )

    # ---- 阶段
    def _nearest_phase(t, iv):
        """把时刻 t 唯一归属到一个阶段：落在区间内优先，否则取边界最近的一个。

        阶段边界与事件时刻之间存在毫秒级抖动（阶段由 work 边界推断，请求由事件时间戳给出），
        用「容差窗口」会让边界附近的请求同时落进两个阶段并被重复计数；
        这里改成唯一归属，保证 Σ阶段 == 全 run。
        """
        best, bd = None, None
        for i, (a, b) in enumerate(iv):
            d = 0.0 if a <= t < b else min(abs(t - a), abs(t - b))
            if bd is None or d < bd - 1e-12:
                bd, best = d, i
        return best

    raw_ph = [(p.get('start'), p.get('end')) for p in (doc.get('phases') or [])
              if p.get('start') is not None and p.get('end') is not None]
    req_ph = [_nearest_phase(x['start'], raw_ph) if x['start'] is not None else None
              for x in reqs]
    tool_ph = [_nearest_phase(x['start'], raw_ph) if x['start'] is not None else None
               for x in tools]
    phases = []
    for pi, p in enumerate(doc.get('phases') or []):
        a, b = p.get('start'), p.get('end')
        if a is None or b is None:
            continue
        pr = [x for i, x in enumerate(reqs) if req_ph[i] == pi]
        pt = [x for i, x in enumerate(tools) if tool_ph[i] == pi]
        phases.append(dict(
            id=p.get('id'), label=p['label'], index=p.get('index'), start=a, end=b,
            wall=r(b - a, 1), wallPct=pct(b - a, span, 1), concurrency=p.get('concurrency'),
            idleMembers=(len(ids) - p['concurrency']) if p.get('concurrency') else None,
            nreq=len(pr), ntool=len(pt),
            input=safe_sum([x['input'] for x in pr]), cacheRead=safe_sum([x['cacheRead'] for x in pr]),
            output=safe_sum([x['output'] for x in pr]),
            kinds=p.get('kinds'),
        ))
    # 末阶段吸附到 span（收尾事件通常晚于最后一个 work 几十毫秒）
    if phases and span and 0 < span - phases[-1]['end'] <= PHASE_TAIL_SNAP:
        phases[-1]['end'] = span
        phases[-1]['wall'] = r(span - phases[-1]['start'], 1)
        phases[-1]['wallPct'] = pct(span - phases[-1]['start'], span, 1)
    tin = safe_sum([p['input'] for p in phases])
    tout = safe_sum([p['output'] for p in phases])
    for p in phases:
        p['inputPct'] = pct(p['input'], tin, 1)
        p['outputPct'] = pct(p['output'], tout, 1)
    # 阶段之间的真实切换间隔（毫秒），用于说明调度开销
    pgaps = [round((phases[i]['start'] - phases[i - 1]['end']) * 1000)
             for i in range(1, len(phases))]
    M['phases'] = phases
    M['phaseGaps'] = pgaps

    # ---- work 构成
    works = []
    for w in works_all:
        a, b = w.get('start'), w.get('end')
        wid = w['id']
        wr = [x for x in reqs if x['work'] == wid]
        wt = [x for x in tools if x['work'] == wid]
        wall = (b - a) if (a is not None and b is not None) else None
        ms = safe_sum([x['dur'] for x in wr if x['dur'] is not None])
        ts = safe_sum([x['dur'] for x in wt if x['dur'] is not None])
        inp = safe_sum([x['input'] for x in wr])
        cr = safe_sum([x['cacheRead'] for x in wr])
        works.append(dict(
            id=wid, shortId=w.get('shortId') or (wid.split(':', 1)[1] if ':' in wid else wid),
            label=w.get('label'), note=w.get('note'), kind=w.get('kind'), member=w.get('member'),
            phase=w.get('phase'), start=a, end=b, wall=r(wall, 1),
            model=r(ms, 1), tool=r(ts, 1),
            other=r(wall - (ms or 0) - (ts or 0), 1) if wall is not None else None,
            nreq=len(wr), ntool=len(wt), input=inp, cacheRead=cr,
            output=safe_sum([x['output'] for x in wr]),
            hitPct=pct(cr, inp, 0), accepted=w.get('accepted'),
        ))
    M['works'] = sorted(works, key=lambda x: -(x['wall'] or 0))

    # ---- 延迟分布
    durs = sorted([x['dur'] for x in reqs if x['dur'] is not None])
    tail = sorted([x for x in reqs if x['dur'] is not None], key=lambda z: -z['dur'])[:4]
    outs = safe_sum([x['output'] for x in reqs])
    M['latency'] = dict(
        n=len(durs), min=r(durs[0], 1) if durs else None, max=r(durs[-1], 1) if durs else None,
        mean=r(sum(durs) / len(durs), 2) if durs else None,
        median=r(nearest_rank(durs, .5), 2), p90=r(nearest_rank(durs, .9), 2),
        p99=r(nearest_rank(durs, .99), 2),
        outPerSec=r(outs / model_sum, 1) if (outs is not None and model_sum) else None,
        points=[[r(x['start'], 2), r(x['dur'], 2), x['output'], x['member'], x['attempt'],
                 x['input'], x['work']] for x in reqs if x['dur'] is not None],
        tail=[dict(dur=r(x['dur'], 1), member=x['member'], attempt=x['attempt'],
                   input=x['input'], output=x['output'], work=x['work'],
                   pctSpan=pct(x['dur'], span, 1), model=x['model']) for x in tail],
    )

    # ---- 档位分布（互斥 + 累计）
    edges = BUCKET_EDGES
    labels = []
    for i in range(len(edges) + 1):
        if i == 0:
            labels.append('输出 < %s tok' % f'{edges[0]:,}')
        elif i == len(edges):
            labels.append('≥ %s tok' % f'{edges[-1]:,}')
        else:
            labels.append('%s – %s tok' % (f'{edges[i - 1]:,}', f'{edges[i] - 1:,}'))

    def bidx(o):
        for i, e in enumerate(edges):
            if o < e:
                return i
        return len(edges)

    tot_in = safe_sum([x['input'] for x in reqs])
    tot_out = outs
    brows = []
    without = [x for x in reqs if x['output'] is not None]
    for i, lab in enumerate(labels):
        grp = [x for x in without if bidx(x['output']) == i]
        cum = [x for x in without
               if (bidx(x['output']) <= i)]
        gi = safe_sum([x['input'] for x in grp])
        go = safe_sum([x['output'] for x in grp])
        brows.append(dict(label=lab, n=len(grp), nPct=pct(len(grp), len(without), 1),
                          input=gi, output=go, inputPct=pct(gi, tot_in, 1), outputPct=pct(go, tot_out, 1),
                          cumN=len(cum), cumNPct=pct(len(cum), len(without), 1),
                          cumInputPct=pct(safe_sum([x['input'] for x in cum]), tot_in, 1),
                          cumOutputPct=pct(safe_sum([x['output'] for x in cum]), tot_out, 1)))
    # §04 配色档位（互斥计数，用于图例与点阵着色）
    tiers = []
    for i in range(len(COLOR_EDGES) + 1):
        if i == 0:
            lab = '输出 < %s tok · %s' % (f'{COLOR_EDGES[0]:,}', COLOR_NAMES[0])
        elif i == len(COLOR_EDGES):
            lab = '≥ %s tok · %s' % (f'{COLOR_EDGES[-1]:,}', COLOR_NAMES[-1])
        else:
            lab = '%s – %s tok · %s' % (f'{COLOR_EDGES[i - 1]:,}',
                                        f'{COLOR_EDGES[i] - 1:,}', COLOR_NAMES[i])
        grp = [x for x in without if _tier(x['output']) == i]
        tiers.append(dict(label=lab, n=len(grp), nPct=pct(len(grp), len(without), 0)))
    # 最高档「吃得多产得少」的头条数字：从顶累计的请求份额与输出份额
    top = brows[-1] if brows else None
    top_share = None
    if top and len(without):
        top_share = dict(nPct=pct(top['n'], len(without), 1),
                         outputPct=top['outputPct'], inputPct=top['inputPct'],
                         label=top['label'])
    M['buckets'] = dict(edges=edges, rows=brows, n=len(without), colorEdges=COLOR_EDGES,
                        colorTiers=tiers, topShare=top_share)

    # ---- 工具管线
    stg = [t['stage'] for t in tools if t.get('stage')]
    stage = None
    if stg:
        stage = dict(prepare=r(safe_sum([s.get('prepare') for s in stg]), 1),
                     run=r(safe_sum([s.get('run') for s in stg]), 1),
                     result=r(safe_sum([s.get('result') for s in stg]), 1),
                     source='per-tool')
    elif (doc.get('meta') or {}).get('toolStageTotals'):
        d = doc['meta']['toolStageTotals']
        stage = dict(prepare=d.get('prepare'), run=d.get('run'), result=d.get('result'),
                     cliTotal=d.get('cliTotal'), builtinTotal=d.get('builtinTotal'),
                     cliCount=d.get('cliCount'), builtinCount=d.get('builtinCount'),
                     prepareMean=d.get('prepareMean'), prepareP90=d.get('prepareP90'),
                     prepareMax=d.get('prepareMax'), source='aggregate')
    if stage and stage.get('prepare') is not None:
        preps = [s.get('prepare') for s in stg if s.get('prepare') is not None]
        if preps:
            stage.setdefault('prepareMean', r(sum(preps) / len(preps), 2))
            stage.setdefault('prepareP90', r(nearest_rank(sorted(preps), .9), 2))
            stage.setdefault('prepareMax', r(max(preps), 2))
    bykind = Counter(t['kind'] or 'unknown' for t in tools)
    kind_dur = {k: r(safe_sum([t['dur'] for t in tools if (t['kind'] or 'unknown') == k]), 1)
                for k in bykind}
    fails = [t for t in tools if t['ok'] is False]
    cli = [t for t in tools if t['kind'] == 'cli']
    noncli = [t for t in tools if t['kind'] and t['kind'] != 'cli']
    d2 = (doc.get('meta') or {}).get('derived') or {}
    claims = (doc.get('meta') or {}).get('toolClaimStats') or {}
    aw = safe_sum([t['approvalWait'] for t in tools])
    if aw is None:
        aw = d2.get('approvalWaitSeconds')
    # 按命令首词聚合（tesseract / yuque / node …），用于负载归因与工具画像
    bycmd = defaultdict(lambda: dict(n=0, dur=0.0, members=Counter(), fails=0, kind='builtin'))
    for t in tools:
        if t['kind'] == 'cli':
            head = ((t['cmd'] or 'unknown').strip().split() or ['unknown'])[0].split('/')[-1]
        else:
            head = t['tool'] or (t['kind'] or 'builtin')
        bycmd[head]['kind'] = t['kind'] or 'builtin'
        bycmd[head]['n'] += 1
        bycmd[head]['dur'] += t['dur'] or 0
        bycmd[head]['members'][t['member'] or '?'] += 1
        if t['ok'] is False:
            bycmd[head]['fails'] += 1
    by_cmd = [dict(cmd=k, n=v['n'], dur=r(v['dur'], 1), fails=v['fails'], kind=v['kind'],
                    top=[dict(id=m, n=n) for m, n in v['members'].most_common(3)])
              for k, v in sorted(bycmd.items(), key=lambda kv: -kv[1]['dur'])]
    # 非 CLI（内置 / http）工具的逐条画像，供 §06 下半条使用
    builtin_cmds = [c for c in by_cmd if c['kind'] != 'cli'][:6]

    M['tools'] = dict(
        byCmd=by_cmd[:8],
        n=len(tools), durSum=r(safe_sum([t['dur'] for t in tools]), 1),
        union=r(union(tiv), 1) if tiv else None,
        cliCount=len(cli), cliDur=r(safe_sum([t['dur'] for t in cli]), 1),
        builtinCount=len(noncli), builtinDur=r(safe_sum([t['dur'] for t in noncli]), 1),
        byKind=dict(bykind), kindDur=kind_dur, stage=stage, builtinCmds=builtin_cmds,
        fails=len(fails), failDur=r(safe_sum([t['dur'] for t in fails]), 1),
        failSamples=[dict(cmd=(t['cmd'] or '')[:60], member=t['member'], dur=r(t['dur'], 1),
                          work=t['work']) for t in fails[:8]],
        approvalWait=r(aw, 2) if aw is not None else None,
        approvalWaitPctSpan=pct(aw, span, 2) if aw is not None else None,
        approvalsRequested=d2.get('approvalsRequested'), approvalsDecided=d2.get('approvalsDecided'),
        claims=claims or None,
    )

    # ---- token 结构
    tin2 = safe_sum([x['input'] for x in reqs])
    tcr = safe_sum([x['cacheRead'] for x in reqs])
    tout2 = outs
    fresh = (tin2 - tcr) if (tin2 is not None and tcr is not None) else None
    cost = doc.get('cost') or {}
    ks = cost.get('cacheReadFactor') or [0, 0.1, 0.25]
    sens = [dict(k=k, billable=(fresh + k * tcr) if (fresh is not None and tcr is not None) else None,
                 outputShare=pct(tout2, (fresh + k * tcr + tout2)
                                 if (fresh is not None and tcr is not None and tout2 is not None) else None, 1))
            for k in ks]
    bymodel = defaultdict(lambda: dict(n=0, input=0, cr=0, out=0, dur=0.0))
    for x in reqs:
        m = x['model'] or 'unknown'
        bymodel[m]['n'] += 1
        bymodel[m]['input'] += x['input'] or 0
        bymodel[m]['cr'] += x['cacheRead'] or 0
        bymodel[m]['out'] += x['output'] or 0
        bymodel[m]['dur'] += x['dur'] or 0
    dchars = (run.get('outcome') or {}).get('deliveredChars')
    M['tokens'] = dict(
        input=tin2, cacheRead=tcr, fresh=fresh, output=tout2,
        total=(tin2 + tout2) if (tin2 is not None and tout2 is not None) else None,
        hitPct=pct(tcr, tin2, 2), ratio=r(tin2 / tout2, 1) if tin2 and tout2 else None,
        outputPctOfTotal=pct(tout2, (tin2 + tout2) if (tin2 is not None and tout2 is not None) else None, 2),
        freshPctOfTotal=pct(fresh, (tin2 + tcr + tout2) if None not in (tin2, tcr, tout2) else None, 1),
        byMember=[dict(id=m['id'], label=m['label'], input=m['input'], cacheRead=m['cacheRead'],
                       fresh=(m['input'] - m['cacheRead']) if None not in (m['input'], m['cacheRead']) else None,
                       output=m['output'], hitPct=m['hitPct'], n=m['nreq'],
                       inputPct=pct(m['input'], tin2, 1), outputPct=pct(m['output'], tout2, 1))
                  for m in members if m['input']],
        byModel=[dict(model=k, n=v['n'], input=v['input'], cacheRead=v['cr'], output=v['out'],
                      dur=r(v['dur'], 1), hitPct=pct(v['cr'], v['input'], 1),
                      inputPct=pct(v['input'], tin2, 1))
                 for k, v in sorted(bymodel.items(), key=lambda kv: -kv[1]['input'])],
        sensitivity=sens, deliveredChars=dchars,
        inputPerChar=r(tin2 / dchars, 1) if (tin2 and dchars) else None,
        spanPerChar=r(span / dchars, 3) if (span and dchars) else None,
    )

    # ---- 缓存命中率分层 + 平台期
    series = {}
    for m in members:
        mr = sorted([x for x in reqs if x['member'] == m['id'] and x['start'] is not None],
                    key=lambda z: z['start'])
        if len(mr) >= 5 and any(x['cacheRead'] is not None for x in mr):
            series[m['id']] = [[i + 1, x['input'], x['cacheRead'],
                                pct(x['cacheRead'], x['input'], 0), x['attempt']]
                               for i, x in enumerate(mr)]
    have['series'] = bool(series)
    plateau = None
    if series:
        overall = M['tokens']['hitPct'] or 0
        cands = [(mid, s) for mid, s in series.items()]
        prob = None
        for mid, s in cands:
            mm = next((m for m in members if m['id'] == mid), {})
            if (mm.get('hitPct') or 0) < overall and len(s) >= 5:
                if prob is None or len(s) > len(prob[1]):
                    prob = (mid, s)
        best = max(cands, key=lambda kv: max((x[3] or 0) for x in kv[1]))
        sel = [prob] if prob else []
        if best[0] not in [s[0] for s in sel]:
            sel.append(best)
        panels = []
        for mid, s in sel:
            mm = next((m for m in members if m['id'] == mid), {})
            ins = [x[1] for x in s if x[1] is not None]
            crs = [x[2] for x in s if x[2] is not None]
            grow = (max(ins) / min(ins)) if ins and min(ins) else None
            cap = (max(crs) / max(ins)) if ins and crs and max(ins) else None
            panels.append(dict(member=mid, label=mm.get('label') or mid, model=mm.get('model'),
                               series=s, n=len(s), maxInput=max(ins) if ins else None,
                               maxCr=max(crs) if crs else None, minCr=min(crs) if crs else None,
                               growth=r(grow, 1), capRatio=r(cap, 2),
                               plateau=bool(grow and cap and grow >= 3 and cap < 0.5),
                               firstHitPct=s[0][3], lastHitPct=s[-1][3],
                               hitPct=mm.get('hitPct')))
        plateau = dict(panels=panels, overallPct=M['tokens']['hitPct'])
    M['cache'] = dict(
        overallPct=M['tokens']['hitPct'], plateau=plateau,
        byMember=[dict(id=m['id'], label=m['label'], n=m['nreq'], input=m['input'],
                       cacheRead=m['cacheRead'], hitPct=m['hitPct'],
                       maxCr=_max_cr([x for x in reqs if x['member'] == m['id']]),
                       maxInput=max([x['input'] for x in reqs
                                     if x['member'] == m['id'] and x['input'] is not None],
                                    default=None))
                  for m in members if m['input']],
        byModel=M['tokens']['byModel'],
        coldStarts=dict(n=sum(1 for x in reqs if x['coldStart']),
                        input=safe_sum([x['input'] for x in reqs if x['coldStart']]),
                        cacheRead=safe_sum([x['cacheRead'] for x in reqs if x['coldStart']]),
                        members=sorted({x['member'] for x in reqs if x['coldStart']})),
    )

    # ---- 历史
    hist = []
    for h in (doc.get('history') or []):
        cur = h.get('current')
        if cur is None:
            cur = (h.get('run') == run.get('id'))
        row = dict(h)
        row['current'] = bool(cur)
        hist.append(row)
    cur_h = next((h for h in hist if h['current']), None)
    prev_h = None
    if cur_h:
        before = [h for h in hist if not h['current'] and h.get('wall') is not None]
        if before:
            prev_h = before[-1]
    deltas = None
    if cur_h and prev_h:
        def d(k, nd=1):
            a, b = cur_h.get(k), prev_h.get(k)
            if a is None or b is None:
                return None
            return dict(abs=r(a - b, nd), pct=r((a - b) / b * 100, nd) if b else None)
        deltas = dict(wall=d('wall'), freshInput=d('freshInput', 0), input=d('input', 0),
                      hitRate=d('hitRate'), requests=d('requests', 0), output=d('output', 0),
                      prev=prev_h['run'], cur=cur_h['run'])
    M['history'] = dict(rows=hist, current=cur_h, previous=prev_h, deltas=deltas)

    # ---- 供 rules 使用的量化事实
    dup = Counter()
    for t in tools:
        key = (t['member'], (t['cmd'] or '')[:120])
        if key[1]:
            dup[key] += 1
    dups = [dict(member=k[0], cmd=k[1][:70], n=v) for k, v in dup.items() if v > 1]
    fetch_fail = [t for t in tools if t['ok'] is False and t['kind'] in ('builtin', 'http')]
    M['quantities'] = dict(
        coldStarts=M['cache']['coldStarts'],
        failedTools=dict(n=M['tools']['fails'], dur=M['tools']['failDur'],
                         samples=M['tools']['failSamples']),
        wastedFetches=[dict(member=t['member'], cmd=(t['cmd'] or '')[:60], dur=r(t['dur'], 1),
                            tool=t['tool']) for t in fetch_fail],
        duplicateCalls=dups[:8],
        approval=dict(wait=M['tools']['approvalWait'], requested=M['tools']['approvalsRequested'],
                      decided=M['tools']['approvalsDecided'], claims=M['tools']['claims']),
        longestRequest=M['latency']['tail'][0] if M['latency']['tail'] else None,
        idleTotal=r(sum(b - a for a, b in M['concurrency']['idleSegments']), 1),
        noCheck=(run.get('outcome') or {}).get('checked') is False,
        deliveredChars=dchars,
    )
    # ---- 事件时间线（契约没有则自动生成）
    M['events'] = doc.get('events') or auto_events(doc, M, reqs, tools)
    M['availability'] = availability(doc, have)
    M['_have'] = have
    return M


# ---------------------------------------------------------------- 事件自动生成

def auto_events(doc, M, reqs=None, tools=None):
    """契约无 events 时，从 run/phase/work/tool/delivery 自动生成关键时点（<=24 条）。

    规则（顺序即优先级，超量时从中间截断，首尾必留）：
      run 开始 → 每个阶段起点 → 墙钟最长的 3 个 work 完成 → 首个失败工具 →
      首个冷启动请求 → 最长单次请求 → delivery.* → 未核查告警 → run 结束
    """
    reqs = reqs or []
    tools = tools or []
    run = M['run']
    span = M['span'] or 0
    out = []

    def clock(at):
        s0 = run.get('startedAt')
        if not s0 or at is None:
            return None
        try:
            from datetime import datetime, timedelta
            base = datetime.fromisoformat(s0)
            t = base + timedelta(seconds=at)
            return t.strftime('%H:%M:%S.') + '%03d' % (t.microsecond // 1000)
        except ValueError:
            return None

    def add(at, kind, text, detail=None):
        out.append(dict(at=r(at, 1), clock=clock(at), kind=kind, text=text, detail=detail,
                        source='auto'))

    add(0, 'milestone', 'run 开始', run.get('title') or run.get('id') or None)
    for p in M['phases'][1:]:
        add(p['start'], 'milestone', '%s %s 开始' % (p['index'] or '', p['label']),
            '%.1f s · 并发 %s' % (p['wall'] or 0, p['concurrency'] if p['concurrency'] else '?'))
    for w in sorted([x for x in M['works'] if x['wall']], key=lambda x: -x['wall'])[:3]:
        add(w['end'], 'ok', '%s 完成' % w['shortId'],
            '%.1f s · %s · %d req' % (w['wall'], w['member'], w['nreq']))
    q = M['quantities']
    ft = [t for t in tools if t['ok'] is False and t['start'] is not None]
    if ft:
        f = min(ft, key=lambda t: t['start'])
        add(f['start'], 'warn', '%d 次工具失败 / %.1f s' % (q['failedTools']['n'],
                                                            q['failedTools']['dur'] or 0),
            (f['cmd'] or f['tool'] or '')[:70])
    cs = [x for x in reqs if x.get('coldStart') and x['start'] is not None]
    if cs:
        c0 = min(cs, key=lambda x: x['start'])
        add(c0['start'], 'warn', '%d 次冷启动请求，重发 %s 输入 token'
            % (q['coldStarts']['n'], f"{q['coldStarts']['input'] or 0:,}"),
            '%s %s' % (c0['member'], c0['attempt'] or ''))
    lr = q['longestRequest']
    lrx = next((x for x in reqs if x['dur'] is not None and
                abs(x['dur'] - lr['dur']) < 1e-6 and x['member'] == lr['member']), None)
    if lr:
        add((lrx['start'] if lrx else 0), 'warn',
            '最长单次请求 %.1f s（占墙钟 %.1f%%）' % (lr['dur'], lr['pctSpan'] or 0),
            '%s %s' % (lr['member'], lr['attempt']))
    for d in (((doc.get('meta') or {}).get('derived') or {}).get('deliveries') or []):
        add(d.get('at'), 'fail' if d.get('kind') == 'failed' else 'ok',
            'delivery.%s' % d.get('kind'), d.get('member'))
    if q['noCheck']:
        add(span, 'fail', '未出现 delivery.checked：交付未经独立核查即发布')
    add(span, 'milestone', 'run 结束', '墙钟 %.1f s' % span)

    out.sort(key=lambda e: (e['at'] if e['at'] is not None else 1e9))
    if len(out) > 24:
        head, tail = out[:1], out[-1:]
        mid = [e for e in out[1:-1] if e['kind'] in ('fail', 'warn')] + \
              [e for e in out[1:-1] if e['kind'] not in ('fail', 'warn')]
        out = head + mid[:22] + tail
    return out
