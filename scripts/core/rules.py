#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""规则层：指标 → 结论、文案、浪费项、建议、缺口。

设计约束（决定这套模板能否稳定复用）：
1. 页面上的每一句结论都必须由本文件产出，charts/build 不得写死任何文案或数字。
2. 每条结论都由「具名阈值 + 判据 + 措辞模板」三件套构成，阈值集中在 TH，
   改判定口径只改 TH，不改文案；改文案只改模板，不改判定。
3. 触发不了的规则一律不出现（不留空话）；触发所需的字段缺失时，
   规则返回 None，并由 SKIPPED 记入页脚缺口清单。
4. 机制类解释（为什么会这样）必须挂 sourceEvidence 的 ref；
   没有 ref 的解释只能以「假设」措辞出现。
5. 人工口径覆盖（overrides.metrics）只做「并列披露」，不改本层算出的数字。
"""
from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fmt import (num, kfmt, secs, mmss, pf, spf, shortid, clock, daystamp, ratio)  # noqa: E402

# ---------------------------------------------------------------- 阈值（唯一判定口径来源）

TH = dict(
    serialGapSec=0.8,        # 阶段/工作之间超过此值的空档记为「可感知空闲」
    criticalPathPct=95.0,    # 关键路径占墙钟 ≥ 此值 → 判定为串行结构主导
    tailSharePct=20.0,       # 单次请求占墙钟 ≥ 此值 → 单点长尾
    probeSharePct=35.0,      # 探测型请求（输出 <200 tok）占比 ≥ 此值 → 探测过多
    topBucketOutputPct=70.0,  # 最高输出档产出占比 ≥ 此值
    topBucketRequestPct=30.0,  # 且请求占比 ≤ 此值 → 判定「档位错位」
    prepareSharePct=40.0,    # 工具准备段占 CLI 总时长 ≥ 此值 → 调度/审批主导
    coldStartN=3,            # 冷启动请求次数 ≥ 此值
    coldStartInputPct=10.0,  # 或冷启动全新输入占全价输入 ≥ 此值
    replayRatioPct=15.0,     # 审批重放次数 / 实际执行 ≥ 此值
    hitFloorPct=50.0,        # 缓存命中率低于此值 → 结构性问题
    hitDropPct=10.0,         # 命中率相对上一次 run 下降 ≥ 此值（百分点）
    plateauGrowth=3.0,       # 输入增长倍数 ≥ 此值
    plateauCap=0.5,          # 且命中量封顶 / 最大输入 < 此值 → 平台期
    failRatePct=5.0,         # 工具失败率 ≥ 此值
    memberUtilPct=60.0,      # 成员利用率低于此值 → 空转
    fleetUtilPct=50.0,       # 车队利用率（忙碌 / 墙钟×人数）低于此值 → 席位浪费
    inputOutputRatio=10.0,   # 输入输出比 ≥ 此值 → 上下文重发主导
    approvalWaitPct=1.0,     # 人工等待占墙钟 ≥ 此值
    imbalancePct=10.0,       # 最长 work 比同阶段均值高出 ≥ 此值 → 分片失衡
    wastedFetchN=1,          # 内置抓取失败次数 ≥ 此值 → 计为浪费项
)

# 章节顺序与稳定 id（build/charts/rules 三方共用，改动需同步 TEMPLATE.md）
SECTIONS = [
    ('gantt', '01'), ('phaseShares', '02'), ('workBars', '03'), ('latency', '04'),
    ('buckets', '05'), ('toolpipe', '06'), ('tokens', '07'), ('cache', '08'),
    ('history', '09'), ('timeline', '10'), ('waste', '11'), ('options', '12'),
]
FOUR_QUESTIONS = '时间花在哪、token 花在哪、缓存为什么低、先改哪一条'


def _hit(v):
    return v is not None


# ---------------------------------------------------------------- 上下文

def build_ctx(doc, M):
    """把 M 里的数字预格式化成文案片段，供各章节直接拼接。"""
    run, t, c, l, tl = M['run'], M['tokens'], M['concurrency'], M['latency'], M['tools']
    span = M['span']
    av = M['availability']
    ctx = {}
    ctx['runId'] = run.get('id') or '—'
    ctx['runTitle'] = run.get('title') or ''
    ctx['runName'] = run.get('name') or run.get('kind') or ''
    ctx['span'] = secs(span, 2)
    ctx['spanMMSS'] = mmss(span)
    ctx['startedDate'] = daystamp(run.get('startedAt'))
    ctx['startClock'] = clock(run.get('startedAt'))
    ctx['endClock'] = clock(run.get('endedAt'))
    ctx['nMembers'] = num(M['counts']['members'])
    ctx['nWorks'] = num(M['counts']['works'])
    ctx['nReqs'] = num(M['counts']['requests'])
    ctx['nTools'] = num(M['counts']['tools'])
    ctx['taskId'] = shortid(run.get('taskId'))
    ctx['roomId'] = shortid(run.get('roomId'))
    ctx['commit'] = (run.get('commit') or '—') + ('（dirty）' if run.get('dirty') else '')
    v = run.get('version') or {}
    ctx['version'] = ' / '.join([x for x in [v.get('execution'), v.get('tools'),
                                             ('m' + str(v['measurement'])) if v.get('measurement') else None]
                                 if x]) or '—'
    o = run.get('outcome') or {}
    st = o.get('status') or '未记录'
    ctx['outcome'] = st + ('' if o.get('checked') is None else
                           (' · 已核查' if o.get('checked') else ' · 无 checked'))
    ctx['checked'] = o.get('checked')
    ctx['deliveredChars'] = o.get('deliveredChars')
    ctx['source'] = (doc.get('meta') or {}).get('source') or '原始日志'
    ctx['parser'] = (doc.get('meta') or {}).get('parser') or '未标注'
    ctx['rawEvents'] = num((doc.get('meta') or {}).get('rawEventCount')) \
        if (doc.get('meta') or {}).get('rawEventCount') else None
    ctx['events'] = num((doc.get('meta') or {}).get('eventCount')) \
        if (doc.get('meta') or {}).get('eventCount') else None

    # 阶段
    ph = M['phases']
    ctx['nPhases'] = num(len(ph))
    ctx['phaseSeq'] = ' + '.join(f"{p['wall']:.1f}" for p in ph)
    ctx['phaseList'] = ' · '.join(
        '%s %s%s' % (p['index'] or '', p['label'],
                     ('（%d 个 work）' % sum(1 for w in M['works'] if w['phase'] == p['id']))
                     if sum(1 for w in M['works'] if w['phase'] == p['id']) > 1 else '')
        for p in ph)
    ctx['maxPhase'] = max(ph, key=lambda p: p['wall'] or 0) if ph else None
    if ctx['maxPhase']:
        mp = ctx['maxPhase']
        ctx['maxPhaseLabel'] = mp['label']
        ctx['maxPhaseWall'] = secs(mp['wall'])
        ctx['maxPhasePct'] = pf(mp['wallPct'])
        ctx['maxPhaseIdle'] = num(mp['idleMembers']) if mp['idleMembers'] else '0'
        ctx['maxPhaseConc'] = num(mp['concurrency'])
    ctx['maxConc'] = num(max([p['concurrency'] or 1 for p in ph])) if ph else '1'
    ctx['gaps'] = num(c['idleCount'])
    ctx['critPct'] = pf(c['criticalPathPctSpan'], 2)
    ctx['critPath'] = secs(c['criticalPath'])
    ctx['busyPct'] = pf(c['busyPctSpan'], 2)
    ctx['modelSum'] = secs(c['modelSum'])
    ctx['modelUnion'] = secs(c['modelUnion'])
    ctx['speedup'] = ('%.2f×' % c['speedup']) if c['speedup'] else '—'
    ctx['modelUnionPct'] = pf(c['modelUnionPctSpan'])
    ctx['fleetAlloc'] = num(c['fleetAlloc'])
    ctx['busyTotal'] = num(c['agentSecondsBusy'])
    ctx['fleetUtil'] = pf(c['fleetUtil'], 0)
    ctx['activeUtil'] = pf(c['globalUtil'])

    # 延迟 / 档位
    ctx['median'] = secs(l['median'], 2)
    ctx['mean'] = secs(l['mean'], 2)
    ctx['p90'] = secs(l['p90'], 2)
    ctx['p99'] = secs(l['p99'], 2)
    ctx['minDur'] = secs(l['min'], 1)
    ctx['maxDur'] = secs(l['max'], 1)
    ctx['outPerSec'] = ('%.1f tok/s' % l['outPerSec']) if l['outPerSec'] else '—'
    b = M['buckets']
    ctx['probe'] = b['rows'][0] if b['rows'] else None
    ctx['probePct'] = pf(ctx['probe']['nPct'], 0) if ctx['probe'] else '—'
    ts_ = b['topShare']
    ctx['topLabel'] = ts_['label'] if ts_ else '—'
    ctx['topReqPct'] = pf(ts_['nPct'], 0) if ts_ else '—'
    ctx['topOutPct'] = pf(ts_['outputPct'], 0) if ts_ else '—'
    ctx['topInPct'] = pf(ts_['inputPct'], 0) if ts_ else '—'

    # 工具
    st_ = tl['stage'] or {}
    ctx['toolDur'] = secs(tl['durSum'])
    ctx['cliCount'] = num(tl['cliCount'])
    ctx['cliDur'] = secs(tl['cliDur'])
    ctx['builtinCount'] = num(tl['builtinCount'])
    ctx['builtinDur'] = secs(tl['builtinDur'])
    ctx['prepare'] = secs(st_.get('prepare'))
    ctx['preparePct'] = pf((st_['prepare'] / st_['cliTotal'] * 100)
                           if st_.get('prepare') and st_.get('cliTotal') else None, 0)
    ctx['toolRun'] = secs(st_.get('run'))
    ctx['toolResult'] = secs(st_.get('result'))
    ctx['prepareMean'] = secs(st_.get('prepareMean'), 2)
    ctx['prepareP90'] = secs(st_.get('prepareP90'), 2)
    ctx['prepareMax'] = secs(st_.get('prepareMax'), 2)
    ctx['stageSource'] = st_.get('source')
    cl = tl.get('claims') or {}
    ctx['claims'] = num(cl.get('claims')) if cl else '—'
    ctx['prepares'] = num(cl.get('prepares')) if cl else '—'
    ctx['executed'] = num(cl.get('executed') or tl['cliCount'])
    ctx['ops'] = num(cl.get('operations')) if cl else '—'
    ctx['replayed'] = num((cl.get('claims') or 0) - (cl.get('operations') or 0)) if cl else '—'
    ctx['approvalWait'] = secs(tl['approvalWait'], 2)
    ctx['approvalPct'] = pf(tl['approvalWaitPctSpan'], 2)
    ctx['fails'] = num(tl['fails'])
    ctx['failDur'] = secs(tl['failDur'])
    ctx['failRate'] = pf((tl['fails'] / tl['n'] * 100) if tl['n'] else None)

    # token / 缓存
    ctx['input'] = num(t['input'])
    ctx['inputM'] = kfmt(t['input'])
    ctx['cacheRead'] = num(t['cacheRead'])
    ctx['fresh'] = num(t['fresh'])
    ctx['freshM'] = kfmt(t['fresh'])
    ctx['output'] = num(t['output'])
    ctx['ratio'] = ratio(t['input'], t['output'])
    ctx['hit'] = pf(t['hitPct'], 2)
    ctx['hit1'] = pf(t['hitPct'])
    ctx['outShare'] = pf(t['outputPctOfTotal'], 2)
    ctx['inputPerChar'] = num(t['inputPerChar'])
    ctx['spanPerChar'] = ('%.1f s' % (t['spanPerChar'] or 0)) if t['deliveredChars'] else '—'
    ctx['sens'] = t['sensitivity']
    ctx['sensText'] = '；'.join('k = %s → %s' % (s['k'], kfmt(s['billable']))
                                for s in t['sensitivity'] if s['billable'] is not None)
    ctx['outShareRange'] = ('%s–%s' % (pf(min(s['outputShare'] for s in t['sensitivity']
                                               if s['outputShare'] is not None), 1),
                                       pf(max(s['outputShare'] for s in t['sensitivity']
                                              if s['outputShare'] is not None), 1))) \
        if any(s['outputShare'] is not None for s in t['sensitivity']) else '—'
    cs = M['cache']['coldStarts']
    ctx['coldN'] = num(cs['n'])
    ctx['coldInput'] = num(cs['input'])
    ctx['coldCr'] = num(cs['cacheRead'])
    ctx['coldHit'] = pf((cs['cacheRead'] / cs['input'] * 100)
                        if cs['input'] and cs['cacheRead'] is not None else None)
    ctx['coldFreshPct'] = pf(((cs['input'] or 0) - (cs['cacheRead'] or 0)) / t['fresh'] * 100) \
        if (t['fresh'] and cs['input'] is not None) else '—'
    ctx['byModel'] = t['byModel']
    ctx['modelText'] = ' · '.join('%s（%s 次，命中 %s）' % (m['model'], num(m['n']), pf(m['hitPct']))
                                  for m in t['byModel'])
    pl = (M['cache'] or {}).get('plateau')
    ctx['plateau'] = pl
    if pl:
        pp = pl['panels'][0]
        ctx['plMember'] = pp['label']
        ctx['plModel'] = pp['model'] or ''
        ctx['plFirstIn'] = num(pp['series'][0][1])
        ctx['plMaxIn'] = num(pp['maxInput'])
        ctx['plCrMin'] = num(pp['minCr'])
        ctx['plCrMax'] = num(pp['maxCr'])
        ctx['plFirstHit'] = pf(pp['firstHitPct'], 0)
        ctx['plLastHit'] = pf(pp['lastHitPct'], 0)
        ctx['plCap'] = pf(pp['capRatio'] * 100 if pp['capRatio'] else None, 0)
        if len(pl['panels']) > 1:
            cp = pl['panels'][1]
            ctx['cpMember'] = cp['label']
            ctx['cpModel'] = cp['model'] or ''
            ctx['cpCrMin'] = num(cp['minCr'])
            ctx['cpCrMax'] = num(cp['maxCr'])
            ctx['cpHit'] = pf(cp['hitPct'], 0)
    ctx['byMember'] = M['cache']['byMember']
    ctx['hitLow'] = min((m for m in M['cache']['byMember'] if m['hitPct'] is not None),
                        key=lambda m: m['hitPct'], default=None)
    ctx['hitHigh'] = max((m for m in M['cache']['byMember'] if m['hitPct'] is not None),
                         key=lambda m: m['hitPct'], default=None)

    # 历史
    h = M['history']
    ctx['hist'] = h
    if h['deltas']:
        d = h['deltas']
        ctx['prevRun'] = d['prev']
        ctx['dWall'] = spf(d['wall']['pct'], 0)
        ctx['dWallFrom'] = num(h['previous']['wall'], 1)
        ctx['dFresh'] = spf(d['freshInput']['pct'], 0)
        ctx['dFreshFrom'] = num(h['previous'].get('freshInput'))
        ctx['dHit'] = spf(d['hitRate']['pct'] if d['hitRate'] else None, 1)
        ctx['dHitFrom'] = pf(h['previous'].get('hitRate'))
        ctx['nHist'] = num(len(h['rows']))
    ctx['ev'] = {e['id']: e for e in (doc.get('sourceEvidence') or [])}
    ctx['av'] = av
    ctx['works'] = M['works']
    ctx['members'] = M['members']
    return ctx


def _split_estimate(M, wall, n=2, merge=0.30):
    """并行化后的新关键路径估算：最长分片 = 现最长单次生成 / n，另加 merge 比例的合并成本。"""
    tail = M['latency']['tail'][0]['dur'] if M['latency']['tail'] else wall
    return tail / n + tail * merge


# ---------------------------------------------------------------- 结论条目

def F(id, section, severity, title, quant=None, impact=None, evidence=None,
      waste=None, option=None, weight=0):
    return dict(id=id, section=section, severity=severity, title=title, quant=quant,
                impact=impact, evidence=evidence or [], waste=waste, option=option,
                weight=weight)


def ev_text(ctx, eid):
    e = ctx['ev'].get(eid)
    return '%s：%s' % (e['ref'], e.get('text') or '') if e else None


# --- 时间结构 ---

def r_serial(M, ctx):
    c, out = M['concurrency'], []
    if c['criticalPathPctSpan'] is None:
        return out
    if c['criticalPathPctSpan'] >= TH['criticalPathPct']:
        gaps = '，'.join('%.0f ms' % ((b - a) * 1000) for a, b in c['idleSegments'][:4])
        out.append(F('serial-structure', 'gantt', 'warn',
                     '关键路径 ≈ 墙钟，串行结构主导',
                     quant='%s ≈ %s（%s）' % (ctx['critPath'], ctx['span'], ctx['critPct']),
                     impact='全局 >%.1f s 空闲 %s 处，忙碌占比 %s（模型区间 ∪ 工具区间 / 墙钟）'
                            ' —— 慢在串行结构，不是卡住'
                            % (TH['serialGapSec'], ctx['gaps'], ctx['busyPct'])))
    return out


def r_single_lane(M, ctx):
    out = []
    mp = ctx.get('maxPhase')
    if not mp or mp['wallPct'] is None:
        return out
    if (mp['concurrency'] or 0) <= 1 and mp['wallPct'] >= 30:
        idle_agent = (M['counts']['members'] - 1) * (mp['wall'] or 0)
        out.append(F('single-lane', 'gantt', 'warn',
                     '%s 段单 agent 独占 %s 墙钟' % (mp['label'], ctx['maxPhasePct']),
                     quant='%s，期间其余 %s 人空闲（≈%s agent·s）'
                           % (ctx['maxPhaseWall'], ctx['maxPhaseIdle'], num(idle_agent, 0)),
                     impact='并行能力在这一段完全没用上',
                     option=dict(id='parallelize-owner', weight=45,
                                 ti='让 %s 阶段并行化' % mp['label'],
                                 sv='该段 %s → 约 %s' % (
                                     ctx['maxPhaseWall'],
                                     secs(_split_estimate(M, mp['wall'] or 0))),
                                 do='拆成 2 个并行分片起草再拼接（估算口径：最长分片 = 现长尾 / 2，'
                                    '另加 30%% 合并成本）；会引入新的汇总成本，需先修缓存前缀'),
                     ))
    return out


def r_idle_member(M, ctx):
    out = []
    for m in M['members']:
        if m['util'] is None or m['util'] >= TH['memberUtilPct']:
            continue
        segs = '、'.join('%.1f–%.1f s' % (a, b) for a, b in (m['idle'] or [])[:3] if b - a > 1)
        out.append(F('idle-member:%s' % m['id'], 'gantt', 'ok',
                     '%s 全程在场但利用率仅 %s' % (m['label'], pf(m['util'])),
                     quant='在场 %s，忙碌 %s' % (secs(m['active']), secs(m['busy'])),
                     impact=('有任务的区间 %s' % segs) if segs else '只做单点调用，不持有 work'))
    # 同阶段内提前收工后的空转
    for m in M['members']:
        if m['last'] is None or m['util'] is not None and m['util'] < TH['memberUtilPct']:
            continue
        peers = [x for x in M['members'] if x['id'] != m['id'] and x['last'] is not None
                 and abs((x['first'] or 0) - (m['first'] or 0)) < 5]
        if not peers:
            continue
        pend = max(x['last'] for x in peers)
        gap = pend - m['last']
        if gap > 30:
            out.append(F('idle-after:%s' % m['id'], 'gantt', 'warn',
                         '%s 在 %s 收工后又空转 %s' % (m['label'], secs(m['last']), mmss(gap)),
                         quant='同批成员最晚 %s 收工' % secs(pend),
                         impact='分片粒度不均导致的尾部空转'))
    return out


def r_fleet_util(M, ctx):
    c = M['concurrency']
    if c['fleetUtil'] is None or c['fleetUtil'] >= TH['fleetUtilPct']:
        return []
    return [F('fleet-util', 'gantt', 'warn', '车队利用率 %s' % ctx['fleetUtil'],
              quant='%s 人 × %s = %s agent·s，真正忙碌 %s agent·s'
                    % (ctx['nMembers'], secs(M['span'], 2), ctx['fleetAlloc'], ctx['busyTotal']),
              impact='成员一旦拿到任务就接近满负荷（%s），空转来自「没任务」而非「执行慢」'
                     % ' / '.join('%s %s' % (m['label'], pf(m['util']))
                                  for m in sorted(M['members'], key=lambda z: -(z['util'] or 0))[:5]))]


def r_tail_request(M, ctx):
    l = M['latency']
    if not l['tail']:
        return []
    t0 = l['tail'][0]
    if (t0['pctSpan'] or 0) < TH['tailSharePct']:
        return []
    return [F('tail-request', 'latency', 'warn',
              '单次请求占墙钟 %s' % pf(t0['pctSpan']),
              quant='%s（%s %s，%s in / %s out）' % (secs(t0['dur']), t0['member'],
                                                     t0['attempt'], num(t0['input']), num(t0['output'])),
              impact='均值 %s 被这一次拉高，中位只有 %s' % (ctx['mean'], ctx['median']))]


def r_probe_share(M, ctx):
    b = M['buckets']
    if not b['rows'] or (b['rows'][0]['nPct'] or 0) < TH['probeSharePct']:
        return []
    p = b['rows'][0]
    return [F('probe-share', 'latency', 'warn',
              '%s 的请求是探测型' % ctx['probePct'],
              quant='%d 次输出 <%d token 的请求吃掉 %s 输入，只产出 %s 输出'
                    % (p['n'], b['edges'][0], pf(p['inputPct']), pf(p['outputPct'])),
              impact='延迟分布呈双峰：左侧探测团 + 右侧少数长生成')]


def r_bucket_mismatch(M, ctx):
    ts_ = M['buckets']['topShare']
    if not ts_ or (ts_['outputPct'] or 0) < TH['topBucketOutputPct'] \
            or (ts_['nPct'] or 100) > TH['topBucketRequestPct']:
        return []
    return [F('bucket-mismatch', 'buckets', 'warn',
              '%s 的请求产出 %s 的输出' % (ctx['topReqPct'], ctx['topOutPct']),
              quant='%s 档：%s 输入份额换 %s 输出份额'
                    % (ts_['label'], ctx['topInPct'], ctx['topOutPct']),
              impact='token 成本的主体不是「写」，而是反复带着上下文去问下一步做什么')]


def r_load_imbalance(M, ctx):
    """分片失衡只看并发 >= 2 的阶段：串行阶段不存在「切分」问题。"""
    par = [p for p in M['phases'] if (p['concurrency'] or 0) >= 2 and p['wall']]
    mp = max(par, key=lambda p: p['wall']) if par else None
    if not mp:
        return []
    ws = [w for w in M['works'] if w['phase'] == mp['id'] and w['wall']]
    if len(ws) < 2:
        return []
    n_workers = len({w['member'] for w in ws})
    if n_workers < 2:
        return []
    mean = sum(w['wall'] for w in ws) / n_workers          # 完全均衡时每人应承担的墙钟
    excess = (mp['wall'] or 0) - mean                       # 尾巴：实际段长 - 均衡段长
    if not mean or excess / mean * 100 < TH['imbalancePct']:
        return []
    per = {}
    for w in ws:
        per.setdefault(w['member'], []).append(w)
    detail = '；'.join('%s %d 个 work 合计 %s' % (m, len(v), secs(sum(x['wall'] for x in v)))
                       for m, v in sorted(per.items(), key=lambda kv: -sum(x['wall'] for x in kv[1])))
    return [F('load-imbalance', 'workBars', 'warn',
              '%s 段按份数切分失衡，尾巴比均衡多 %s' % (mp['label'], pf(excess / mean * 100)),
              quant='%s（按 %d 人平均应为 %s，实际段长 %s）'
                    % (detail, n_workers, secs(mean), secs(mp['wall'])),
              impact='真正决定时长的是单个 work 的重量，不是 work 的数量',
              option=dict(id='shard-by-weight', weight=50,
                          ti='%s 阶段按「单位重量」而非「份数」分片' % mp['label'],
                          sv='再省 ≈%s' % secs(excess),
                          do='把耗时相关量（输入体量、外部调用次数）列入切分成本'))]


# --- 工具管线 ---

def r_prepare_dominance(M, ctx):
    tl = M['tools']
    st = tl['stage'] or {}
    if not st.get('prepare') or not st.get('cliTotal'):
        return []
    share = st['prepare'] / st['cliTotal'] * 100
    if share < TH['prepareSharePct']:
        return []
    src = '逐工具三段实测' if st.get('source') == 'per-tool' else '按聚合三段耗时还原'
    return [F('prepare-dominance', 'toolpipe', 'warn',
              '%s 秒里有 %s 不是在执行' % (num(tl['durSum'], 0), pf(share, 0)),
              quant='准备段 %s（均值 %s、p90 %s、max %s）· 进程运行 %s · 结果回传 %s（%s）'
                    % (ctx['prepare'], ctx['prepareMean'], ctx['prepareP90'], ctx['prepareMax'],
                       ctx['toolRun'], ctx['toolResult'], src),
              impact='工具不是慢在执行，而是慢在 tool-start → processStarted 的调度 / 审批 / prepare')]


def r_approval_replay(M, ctx):
    cl = M['tools'].get('claims') or {}
    if not cl or not cl.get('claims') or not cl.get('operations'):
        return []
    replay = cl['claims'] - cl['operations']
    if replay <= 0 or replay / max(cl.get('executed') or 1, 1) * 100 < TH['replayRatioPct']:
        return []
    return [F('approval-replay', 'toolpipe', 'warn',
              '%s 次审批重放' % num(replay),
              quant='%s 个操作被领取 %s 次 → prepare %s 次 → 实际执行 %s 个进程'
                    % (ctx['ops'], ctx['claims'], ctx['prepares'], ctx['executed']),
              impact='这些操作经历了「claim → prepare → 待审批 → 重新 claim → 重新 prepare」',
              waste=dict(label='%s 次审批重放' % num(replay),
                         quant='%s 个操作被 claim %s 次 → prepare %s 次 → 实际执行 %s 个进程'
                               % (ctx['ops'], ctx['claims'], ctx['prepares'], ctx['executed']),
                         impact='%s 个操作经历 claim→prepare→待审批→重新 claim→重新 prepare；'
                                '人工等待 %s，占墙钟 %s'
                                % (num(replay), ctx['approvalWait'], ctx['approvalPct'])),
              option=dict(id='approval-debounce', weight=40, ti='审批重放去抖',
                          sv='去掉 %s 次重复 prepare 与对应事件' % num(replay),
                          do='把 approval 检查前移到 prepare 之前'))]


def r_approval_wait(M, ctx):
    tl = M['tools']
    if tl['approvalWait'] is None or (tl['approvalWaitPctSpan'] or 0) < TH['approvalWaitPct']:
        return []
    return [F('approval-wait', 'toolpipe', 'ok',
              '人工等待合计 %s' % ctx['approvalWait'],
              quant='占墙钟 %s' % ctx['approvalPct'],
              impact='人工审批不是本次的主要瓶颈')]


def r_tool_failures(M, ctx):
    tl = M['tools']
    if not tl['fails']:
        return []
    rate = tl['fails'] / tl['n'] * 100 if tl['n'] else 0
    cmds = '、'.join('`%s`' % (s['cmd'] or '').split(' → ')[0][:36]
                     for s in tl['failSamples'][:3])
    return [F('tool-failures', 'toolpipe', 'warn' if rate >= TH['failRatePct'] else 'ok',
              '%s 次工具调用失败' % ctx['fails'],
              quant='%s（失败率 %s）：%s' % (ctx['failDur'], pf(rate), cmds),
              impact='每次失败后都要再发一轮模型请求重新决策（探测型 1–4 s / 10–20 k token）',
              waste=dict(label='%s 次失败工具调用' % ctx['fails'],
                         quant='%s，%s' % (ctx['failDur'], cmds),
                         impact='每次失败后都要再发一轮模型请求重新决策'),
              option=dict(id='sandbox-guidance', weight=35,
                          ti='把环境能力边界前置写进 tool guidance',
                          sv='省 %s 次往返 + 相应模型请求' % ctx['fails'],
                          do='在工具指引里标注「本环境不可用，改走 X」'))]


def r_fetch_detour(M, doc):
    """内置抓取拿到的资源，随后又由 CLI 重新获取 → 绕路浪费。"""
    tools = doc.get('tools') or []
    fetches = [t for t in tools if t.get('kind') in ('http', 'builtin')
               and (t.get('cmd') or '').startswith('http')]
    if len(fetches) < TH['wastedFetchN']:
        return []
    cli_blob = ' '.join((t.get('cmd') or '') for t in tools if t.get('kind') == 'cli')
    hits = []
    for f in fetches:
        tok = f['cmd'].rstrip('/').split('/')[-1].split('?')[0]
        if len(tok) >= 8 and tok in cli_blob:
            hits.append(f)
    if not hits:
        return []
    dur = sum(t['dur'] or 0 for t in hits)
    hosts = sorted({(t['cmd'].split('/')[2] if len(t['cmd'].split('/')) > 2 else '?') for t in hits})
    return [F('fetch-detour', 'toolpipe', 'warn',
              '%d 次内置抓取打了需要鉴权的站点' % len(hits),
              quant='%s，目标 %s' % (secs(dur), '、'.join(hosts)),
              impact='抓取未拿到正文，同一资源随后改由 CLI 成功获取',
              waste=dict(label='%d 次 `%s` 打 %s 链接' % (len(hits), hits[0].get('tool') or 'web_fetch',
                                                         hosts[0]),
                         quant='%s，未取到正文' % secs(dur),
                         impact='纯浪费，随后全部改用 CLI 通道'),
              option=dict(id='no-fetch-detour', weight=30,
                          ti='鉴权站点不要再走通用抓取',
                          sv='省 %s + %d 轮调用' % (secs(dur), len(hits)),
                          do='在工具指引里把「站点 → 专用 CLI」写成硬映射'))]


# --- token 结构 ---

def r_input_ratio(M, ctx):
    t = M['tokens']
    if not t['ratio'] or t['ratio'] < TH['inputOutputRatio']:
        return []
    return [F('input-ratio', 'tokens', 'warn',
              '%s 的输入输出比' % ctx['ratio'],
              quant='%s in（命中 %s）/ %s out，输出只占总量 %s'
                    % (ctx['input'], ctx['cacheRead'], ctx['output'], ctx['outShare']),
              impact='成本结构由「把上下文反复送进去」主导，而不是「写」')]


def r_cold_start(M, ctx):
    cs = M['cache']['coldStarts']
    t = M['tokens']
    if not cs['n']:
        return []
    fresh_cs = (cs['input'] or 0) - (cs['cacheRead'] or 0)
    share = fresh_cs / t['fresh'] * 100 if t['fresh'] else None
    if cs['n'] < TH['coldStartN'] and (share or 0) < TH['coldStartInputPct']:
        return []
    return [F('cold-start', 'tokens', 'warn',
              '%s 次 work 冷启动' % ctx['coldN'],
              quant='输入 %s，命中仅 %s（%s）' % (ctx['coldInput'], ctx['coldCr'], ctx['coldHit']),
              impact='%s 全新输入 = 全部全价输入的 %s' % (kfmt(fresh_cs), ctx['coldFreshPct']),
              waste=dict(label='%s 次 work 冷启动（`__initial_reserved_request__`）' % ctx['coldN'],
                         quant='输入 %s，命中仅 %s（%s）' % (ctx['coldInput'], ctx['coldCr'], ctx['coldHit']),
                         impact='%s 全新输入 = 全部全价输入的 %s' % (kfmt(fresh_cs), ctx['coldFreshPct'])))]


def r_model_switch(M, doc):
    """换模型 → 前缀缓存归零。判据：与前一次请求模型不同且 cacheRead == 0。"""
    rs = sorted([x for x in (doc.get('requests') or []) if x.get('start') is not None],
                key=lambda z: z['start'])
    prev, out = None, []
    for x in rs:
        if prev and x.get('model') and prev.get('model') and x['model'] != prev['model'] \
                and not (x.get('cacheRead') or 0) and (x.get('input') or 0) > 50000:
            t = M['tokens']
            out.append(F('model-switch', 'tokens', 'warn',
                         '换模型即失去前缀缓存',
                         quant='%s 首请求 %s → %s：%s 输入、0 缓存、%s'
                               % (x.get('member'), prev['model'], x['model'],
                                  num(x.get('input')), secs(x.get('dur'))),
                         impact='占全部输入 %s（占全价输入 %s）'
                                % (pf((x['input'] or 0) / t['input'] * 100 if t['input'] else None),
                                   pf((x['input'] or 0) / t['fresh'] * 100 if t['fresh'] else None)),
                         waste=dict(label='%s 首请求（%s → %s 切换）'
                                    % (x.get('work') or x.get('member'), prev['model'], x['model']),
                                    quant='%s 输入、0 缓存、%s' % (num(x.get('input')), secs(x.get('dur'))),
                                    impact='换模型即失去前缀缓存')))
            break
        prev = x
    return out


def r_summary_reread(M, ctx):
    """汇总类 work：单次请求重读全部上游产出，且缓存命中为 0。"""
    for w in M['works']:
        if w['kind'] not in ('discussionSummary', 'summary', 'review') or w['nreq'] != 1:
            continue
        if (w['cacheRead'] or 0) > 0:
            continue
        span = M['span']
        return [F('summary-reread', 'workBars', 'warn',
                  '汇总请求一次性重读全部上游产出',
                  quant='%s 输入、0 缓存、%s 输出、%s' % (num(w['input']), num(w['output']),
                                                          secs(w['wall'])),
                  impact='单次占输出 %s、占墙钟 %s'
                         % (pf(w['output'] / M['tokens']['output'] * 100
                               if M['tokens']['output'] else None),
                            pf(w['wall'] / span * 100 if span else None)),
                  waste=dict(label='汇总请求（%s）' % w['shortId'],
                             quant='%s 输入、0 缓存、%s 输出、%s'
                                   % (num(w['input']), num(w['output']), secs(w['wall'])),
                             impact='单次把全部上游答案重读一遍'),
                  option=dict(id='summary-incremental', weight=70,
                              ti='汇总阶段改为增量 / 分段合成',
                              sv='最多省 %s 的大部分（%s 墙钟）'
                                 % (secs(w['wall']), pf(w['wall'] / span * 100 if span else None)),
                              do='按上游分片分块合成 + 复用稳定前缀，或让主笔直接消费分片卡片；'
                                 '净省量取决于合并方式，不能全额抵扣'))]
    return []


# --- 缓存 ---

def r_cache_prefix(M, ctx):
    """命中率低 + 平台期 → 前缀不稳定，输出 P1/P2 建议与提升空间估算。"""
    t = M['tokens']
    pl = (M['cache'] or {}).get('plateau')
    if t['hitPct'] is None:
        return []
    low = t['hitPct'] < TH['hitFloorPct']
    plateau = bool(pl and any(p['plateau'] for p in pl['panels']))
    if not (low or plateau):
        return []
    # 提升空间：低命中成员若达到 90% 前缀复用
    k = next((s['k'] for s in t['sensitivity'] if s['k'] and s['k'] > 0), 0.1)
    lowm = [m for m in M['members'] if (m['hitPct'] or 0) < TH['hitFloorPct'] and m['input']]
    est = None
    if lowm and t['fresh'] is not None:
        new_fresh = sum(m['input'] * 0.10 for m in lowm) + \
            sum((m['input'] - (m['cacheRead'] or 0)) for m in M['members']
                if m['input'] and (m['hitPct'] or 0) >= TH['hitFloorPct'])
        now = t['fresh'] + k * (t['cacheRead'] or 0)
        new = new_fresh + k * ((t['input'] or 0) - new_fresh)
        est = dict(nowBillable=now, newBillable=new, savePct=(now - new) / now * 100 if now else None,
                   newFresh=new_fresh, k=k, targetHit=90)
    pp = pl['panels'][0] if pl else None
    ev = [eid for eid in ctx['ev'] if 'cache' in eid or 'prefix' in eid or 'receipt' in eid]
    opts = [dict(id='cache-prefix', weight=100, ti='把易变内容移到消息尾部，保住前缀缓存',
                 sv='计费输入 ≈ −%s' % pf(est['savePct'], 0) if est else '显著下降',
                 do='固定 system + 上下文前缀，逐轮变化的观测/工具结果只追加不改写；'
                    + ('证据：%s' % '；'.join(ctx['ev'][e]['ref'] for e in ev[:2]) if ev else ''))]
    part = [e for e in ctx['ev'] if 'key' in e or 'partition' in e]
    if part:
        opts.append(dict(id='cache-partition', weight=95,
                         ti='给所有供应商固定缓存分区',
                         sv='与上一条叠加',
                         do='同一 work 内前缀保持字节稳定（时间戳、revision、清单摘要移出前缀）；'
                            '证据：%s' % ctx['ev'][part[0]]['ref']))
    out = [F('cache-prefix', 'cache', 'warn',
             '缓存命中率 %s%s' % (ctx['hit'], '，且命中量存在平台期' if plateau else ''),
             quant='命中 %s / 输入 %s，全价重发 %s' % (ctx['cacheRead'], ctx['input'], ctx['fresh']),
             impact=('命中量不随上下文增长而增长：%s 输入从 %s 涨到 %s，命中始终停在 %s–%s（%s → %s）'
                     % (ctx.get('plMember', '—'), ctx.get('plFirstIn', '—'), ctx.get('plMaxIn', '—'),
                        ctx.get('plCrMin', '—'), ctx.get('plCrMax', '—'),
                        ctx.get('plFirstHit', '—'), ctx.get('plLastHit', '—'))) if pp else
                    '分层命中率跨度大，说明前缀稳定性因成员而异',
             evidence=[ctx['ev'][e]['ref'] for e in ev],
             option=opts[0], weight=100)]
    out[0]['extra'] = dict(estimate=est)
    if len(opts) > 1:
        out.append(F('cache-partition', 'cache', 'warn', '缓存分区未对所有供应商生效',
                     quant=ev_text(ctx, part[0]) or '—', impact='与上一条叠加生效',
                     evidence=[ctx['ev'][part[0]]['ref']], option=opts[1], weight=95))
    return out


def r_hit_drop(M, ctx):
    d = M['history']['deltas']
    if not d or d['hitRate'] is None or d['hitRate']['abs'] is None:
        return []
    if d['hitRate']['abs'] > -TH['hitDropPct']:
        return []
    return [F('hit-drop', 'history', 'warn',
              '命中率比上一次 run 低 %s 个百分点' % num(abs(d['hitRate']['abs'])),
              quant='%s → %s（%s → %s）' % (ctx['prevRun'], ctx['runId'],
                                            ctx['dHitFrom'], ctx['hit1']),
              impact='抵消了总量下降的一部分')]


def r_speed_no_saving(M, ctx):
    d = M['history']['deltas']
    if not d or not d['wall'] or not d['freshInput']:
        return []
    if not (d['wall']['pct'] < 0 and d['freshInput']['pct'] > 0):
        return []
    return [F('speed-no-saving', 'history', 'warn',
              '墙钟 %s，但全价输入 %s' % (ctx['dWall'], ctx['dFresh']),
              quant='%s → %s s；全价输入 %s → %s'
                    % (ctx['dWallFrom'], num(M['history']['current']['wall'], 1),
                       ctx['dFreshFrom'], num(M['tokens']['fresh'])),
              impact='速度提升来自「少请求 / 少上下文 / 少阶段」，账单上的全价输入没有同步下降')]


def r_no_check(M, ctx):
    o = M['run'].get('outcome') or {}
    if o.get('checked') is not False:
        return []
    return [F('no-check', 'timeline', 'fail',
              '交付未经独立核查即发布',
              quant='outcome = %s，全程无 delivery.checked 事件' % (o.get('status') or '—'),
              impact='验收职责落在主笔自述上，无第三方复核',
              option=dict(id='require-check', weight=10,
                          ti='发布前强制一次独立核查',
                          sv='风险项，需产品侧裁决',
                          do='若当前版本有意省略 check 阶段，请在运行配置里显式声明并留下决策记录'))]


# ---------------------------------------------------------------- 装配

CN = '零一二三四五六七八九十'
RULES = [r_serial, r_single_lane, r_idle_member, r_fleet_util, r_tail_request, r_probe_share,
         r_bucket_mismatch, r_load_imbalance, r_prepare_dominance, r_approval_replay,
         r_approval_wait, r_tool_failures, r_fetch_detour, r_input_ratio, r_cold_start,
         r_model_switch, r_summary_reread, r_cache_prefix, r_hit_drop, r_speed_no_saving,
         r_no_check]
# 建议主线归类（决定 §12 导语与卡片分组）
LINE = dict(**{o: 'token' for o in ('cache-prefix', 'cache-partition')},
            **{o: 'time' for o in ('summary-incremental', 'shard-by-weight', 'parallelize-owner')},
            **{o: 'patch' for o in ('approval-debounce', 'sandbox-guidance', 'no-fetch-detour')},
            **{o: 'risk' for o in ('require-check',)})


def cn(n):
    if n is None:
        return '—'
    if n <= 10:
        return CN[n]
    if n < 20:
        return '十' + (CN[n - 10] if n > 10 else '')
    return str(n)


def run_rules(doc, M, ctx):
    """按签名注入参数执行全部规则；单条规则异常不得中断整份报告。"""
    import inspect
    out = []
    for fn in RULES:
        params = list(inspect.signature(fn).parameters)
        feed = {'M': M, 'doc': doc, 'ctx': ctx}
        try:
            res = fn(*[feed[p] for p in params]) or []
        except Exception as e:                      # noqa: BLE001
            res = [F('rule-error:%s' % fn.__name__, 'options', 'warn',
                     '规则 %s 执行失败：%s' % (fn.__name__, e),
                     impact='该条结论缺席，其余章节不受影响')]
        out.extend(res)
    return out


def build_options(findings, doc):
    """把带 option 的结论按 weight 降序排名为 P1..Pn，并合并人工补充建议。"""
    opts, seen = [], set()
    for f in sorted(findings, key=lambda z: -(z.get('weight') or 0)):
        o = f.get('option')
        if not o or o['id'] in seen:
            continue
        seen.add(o['id'])
        o = dict(o)
        o.setdefault('line', LINE.get(o['id'], 'patch'))
        o['from'] = f['id']
        o.setdefault('ev', f.get('impact') or '')
        opts.append(o)
    for m in (((doc.get('overrides') or {}).get('recommendations')) or []):
        m = dict(m)
        if m.get('id') in seen:
            continue
        m.setdefault('line', 'patch')
        m.setdefault('from', 'manual')
        m.setdefault('weight', 0)
        opts.append(m)
    opts.sort(key=lambda z: (-z.get('weight', 0), z.get('rk') or ''))
    for i, o in enumerate(opts):
        o.setdefault('rk', 'P%d' % (i + 1))
        o['p1'] = (i == 0)
    return opts


def build_waste(findings, doc):
    rows = [dict(f['waste'], id=f['id']) for f in findings if f.get('waste')]
    detail = (doc.get('meta') or {}).get('wasteDetail') or {}
    for r in rows:
        if r['id'] in detail:
            r['quant'] = '%s，%s' % (r['quant'], detail[r['id']])
    for w in ((doc.get('meta') or {}).get('wasteItems') or []):
        rows.append(dict(w, id=w.get('id', 'manual'), source='sidecar'))
    return rows


def rk_of(options, oid):
    o = next((x for x in options if x['id'] == oid), None)
    return o['rk'] if o else None


def ref(options, oid):
    k = rk_of(options, oid)
    return '见 §12 %s' % k if k else '见 §12'


def fnd(findings, fid):
    return next((f for f in findings if f['id'] == fid), None)


def fnds(findings, prefix):
    return [f for f in findings if f['id'].startswith(prefix)]


# --- §01 泳道甘特 ---

def sec_gantt(doc, M, ctx, findings, options):
    ph = M['phases']
    if not ph:
        return None
    c = M['concurrency']
    serial = (c['criticalPathPctSpan'] or 0) >= TH['criticalPathPct'] and not c['idleSegments']
    title = '泳道甘特：%s段严格串行，没有一段重叠' % cn(len(ph)) if serial else \
            '泳道甘特：%s 个阶段，%s' % (num(len(ph)), '存在阶段重叠' if not serial else '')
    par = max(ph, key=lambda p: p['concurrency'] or 1)
    mp = ctx.get('maxPhase')
    sub = ['阶段带 %s。' % ctx['phaseList']]
    if par is not mp and (par['concurrency'] or 1) > 1:
        sub.append('%s %s 路并行只用 %s，%s 单 agent 串行却占 %s —— %s 墙钟落在同一条泳道，'
                   '期间其余 %s 人全部空闲。'
                   % (par['index'], num(par['concurrency']), secs(par['wall']),
                      mp['index'], ctx['maxPhaseWall'], ctx['maxPhasePct'], ctx['maxPhaseIdle']))
    elif mp:
        sub.append('%s 段单 agent 串行，占 %s 墙钟（%s）。'
                   % (mp['label'], ctx['maxPhaseWall'], ctx['maxPhasePct']))
    for f in fnds(findings, 'idle-after:'):
        sub.append(f['title'] + '。')
    for f in fnds(findings, 'idle-member:'):
        sub.append('%s（%s）。' % (f['title'], f['quant']))
    notes = []
    f1 = fnd(findings, 'serial-structure')
    if f1:
        pg = M.get('phaseGaps') or []
        gap_txt = ('阶段切换间隔只有 %d–%d ms，调度开销可忽略' % (min(pg), max(pg))) if pg else \
            '阶段切换间隔均小于 %.1f s' % TH['serialGapSec']
        notes.append('关键路径 %s = %s ≈ 墙钟 %s，%s。%s。'
                     % (ctx['phaseSeq'], ctx['critPath'], ctx['span'], gap_txt, f1['impact']))
    f2 = fnd(findings, 'fleet-util')
    notes.append('模型时间累计 %s 而并集只有 %s，并行加速比 %s，模型并集已占墙钟 %s；%s'
                 % (ctx['modelSum'], ctx['modelUnion'], ctx['speedup'], ctx['modelUnionPct'],
                    f2['quant'] + '，' + f2['impact'] if f2 else
                    '%s 人 × %s 里忙碌 %s agent·s，利用率 %s'
                    % (ctx['nMembers'], ctx['span'], ctx['busyTotal'], ctx['activeUtil'])))
    hot = M['latency']['tail'][0] if M['latency']['tail'] else None
    marks = ['■实心墨条 一次模型请求，区间 = 请求发出 → 用量返回的实测时长',
             '▨斜纹条 一次工具执行，区间 = tool-start → tool-result（含审批与 prepare）',
             '▢浅底圆角块 一个 work item 的墙钟跨度（%s 个 work）' % ctx['nWorks'],
             '░淡斜纹区 该成员空闲：未持有任何 work，但仍在 run 生命周期内']
    if hot:
        marks.append('◆红色块 %s %s 单次生成 %s，占墙钟 %s'
                     % (hot['member'], hot['attempt'], secs(hot['dur']), pf(hot['pctSpan'])))
    return dict(title=title,
                tag='横轴 1 s ≈ {pxsec} px · 真实时间等比 · %s 名成员 × %s 个 work'
                    % (ctx['nMembers'], ctx['nWorks']),
                sub=''.join(sub), notes=notes, marks=marks)


# --- §02 阶段对照 ---

def sec_phases(doc, M, ctx, findings, options):
    ph = M['phases']
    if not ph:
        return None
    if not any(p['inputPct'] is not None for p in ph):
        return dict(title='阶段对照：墙钟份额',
                    tag='%s 阶段 · 墙钟占比（日志无 token，份额对比降级为单口径）' % ctx['nPhases'],
                    sub='日志未记录 token，只能比较各阶段墙钟份额。', notes=[], marks=[])

    def gap(p):
        return abs((p['wallPct'] or 0) - (p['inputPct'] or 0))

    mismatch = max(ph, key=gap)
    top_in = max(ph, key=lambda p: p['inputPct'] or 0)
    mp = ctx.get('maxPhase')
    title = '阶段对照：时间份额与 token 份额错位' if gap(mismatch) >= 15 else \
            '阶段对照：时间份额与 token 份额基本同步'
    sub = '同一批阶段在三个口径下的占比完全不同：%s用 %s 墙钟吃掉 %s 输入，%s用 %s 墙钟只吃 %s 输入、%s 输出。' % (
        top_in['label'], pf(top_in['wallPct']), pf(top_in['inputPct']),
        mp['label'], pf(mp['wallPct']), pf(mp['inputPct']), pf(mp['outputPct'])) \
        if mp is not top_in else \
        '%s 同时是时间与输入的最大头：%s 墙钟、%s 输入。' % (mp['label'], pf(mp['wallPct']),
                                                            pf(mp['inputPct']))
    notes = []
    if gap(mismatch) >= 15:
        notes.append('时间瓶颈与 token 瓶颈不在同一段，所以「砍时间」和「砍 token」要分别下手：'
                     '砍时间要拆 %s 的串行（%s），砍 token 要修 %s 的前缀缓存（%s）。'
                     % (mp['label'], ref(options, 'parallelize-owner'),
                        top_in['label'], ref(options, 'cache-prefix')))
    singles = [p for p in ph if p['nreq'] == 1 and p['wall']]
    if singles:
        s0 = max(singles, key=lambda p: p['wall'])
        notes.append('%s 段只有 %d 次请求，却占 %s 墙钟与 %s 输出，缓存命中 %s。'
                     % (s0['label'], s0['nreq'], pf(s0['wallPct']), pf(s0['outputPct']),
                        pf((s0['cacheRead'] or 0) / s0['input'] * 100 if s0['input'] else None, 0)))
    return dict(title=title,
                tag='%s 阶段 · 墙钟 / 输入 / 输出 各占百分比' % ctx['nPhases'],
                sub=sub, notes=notes, marks=[])


# --- §03 work 构成 ---

def sec_works(doc, M, ctx, findings, options):
    ws = M['works']
    if not ws:
        return None
    top = ws[0]
    imbal = fnd(findings, 'load-imbalance')
    model_share = [(w['model'] or 0) / w['wall'] for w in ws if w['wall'] and w['model'] is not None]
    dom = '模型时间主导' if model_share and sum(model_share) / len(model_share) > 0.6 else '工具与模型时间相当'
    title = 'work item 构成：%s%s' % (dom, '，负载按份数切分失衡' if imbal else '')
    toolrich = sorted([w for w in ws if w['tool'] and w['wall']],
                      key=lambda w: -(w['tool'] or 0))[:2]
    sub = '每个 work 的墙钟几乎都由模型时间主导：%s 的 %s 里 %s 是模型、%s 是工具' % (
        top['shortId'], secs(top['wall']), secs(top['model']), secs(top['tool']))
    if toolrich:
        sub += '；工具占比最高的是 %s。' % '、'.join(
            '%s（工具 %s / %s）' % (w['shortId'], secs(w['tool']), pf(w['tool'] / w['wall'] * 100, 0))
            for w in toolrich)
    notes = []
    if imbal:
        notes.append(imbal['quant'] + '。' + imbal['impact'] + '。')
    bt = M['tools'].get('byCmd') or []
    if bt:
        parts = []
        for b0 in bt[:2]:
            who = '、'.join('%s %s 次' % (m['id'], num(m['n'])) for m in b0['top'][:2])
            parts.append('`%s` 共 %d 次、%s（%s）' % (b0['cmd'], b0['n'], secs(b0['dur']), who))
        notes.append('真正的成本变量是调用量而不是 work 数量：%s。' % '；'.join(parts))
    util = sorted([m for m in M['members'] if m['util'] is not None], key=lambda z: -z['util'])
    if util:
        notes.append('成员一旦拿到任务就接近满负荷（%s，request → tool → request 间隙 < %s s）%s。'
                     % (' / '.join('%s %s' % (m['label'], pf(m['util'])) for m in util[:5]),
                        TH['serialGapSec'],
                        '，只有 %s' % ' / '.join('%s %s' % (m['label'], pf(m['util']))
                                                 for m in util if m['util'] < TH['memberUtilPct'])
                        if any(m['util'] < TH['memberUtilPct'] for m in util) else ''))
    return dict(title=title,
                tag='%s 个 work · 按墙钟降序 · 模型 / 工具 / 其它' % ctx['nWorks'],
                sub=sub, notes=notes, marks=[])


# --- §04 延迟分布 ---

def sec_latency(doc, M, ctx, findings, options):
    l = M['latency']
    if not l['n']:
        return None
    probe = fnd(findings, 'probe-share')
    shape = '双峰' if probe else '长尾'
    tails = [x for x in l['tail'] if x['dur'] and x['dur'] > 4 * (l['median'] or 1)]
    sub = '中位 %s、均值 %s%s。%s' % (
        ctx['median'], ctx['mean'],
        '，均值完全被末次 %s 拉高' % ctx['maxDur'] if l['max'] and l['median'] and
        l['max'] > 5 * l['median'] else '',
        '左侧密集的一团是探测型请求（读 help、试参数、短工具决策），右侧 %s 个孤立点是真正在「写东西」的长生成。'
        % num(len(tails)) if probe else '耗时集中在少数长生成上。')
    notes = []
    if l['tail']:
        det = '、'.join('%s（%s %s，%s in / %s out）' % (secs(t['dur']), t['member'], t['attempt'],
                                                        num(t['input']), num(t['output']))
                        for t in l['tail'])
        notes.append('%s条长尾：%s。最短 %s。输出速率 %s（模型时间口径）。'
                     % (cn(len(l['tail'])), det, ctx['minDur'], ctx['outPerSec']))
    ov = [m for m in ((doc.get('overrides') or {}).get('metrics') or [])
          if '分位' in (m.get('name') or '') or 'p90' in (m.get('name') or '').lower()]
    for m in ov:
        notes.append('口径提示：%s 的报告口径为 %s（%s）；本页图表与分位数采用 %s。'
                     % (m['name'], m['reportValue'], m.get('scope') or '取数范围未说明',
                        m['templateValue']))
    return dict(title='调用延迟分布：%s 次请求的%s' % (ctx['nReqs'], shape),
                tag='每点一次请求 · 横轴 √ 刻度 · 颜色 = 输出档位',
                sub=sub, notes=notes, marks=[])


# --- §05 档位错位 ---

def sec_buckets(doc, M, ctx, findings, options):
    b = M['buckets']
    if not b['rows'] or not b['n']:
        return None
    mis = fnd(findings, 'bucket-mismatch')
    title = '档位错位：%s 的请求产出 %s 的输出' % (ctx['topReqPct'], ctx['topOutPct']) if mis \
        else '档位分布：输入与输出份额对照'
    cum_in = [r for r in b['rows'][:-1]]
    lines = []
    acc_n = acc_in = acc_out = 0
    for r in cum_in:
        acc_n += r['n']
        acc_in += r['input'] or 0
        acc_out += r['output'] or 0
    tot_in = M['tokens']['input'] or 1
    tot_out = M['tokens']['output'] or 1
    if cum_in:
        lines.append('输出 <%s tok 的 %s 次（%s）吃掉 %s 输入只产 %s 输出；<%s tok 的 %s 次（%s）'
                     '吃掉 %s 输入、产 %s 输出；%s 的 %s 次（%s）产 %s 输出。'
                     % (num(b['edges'][0]), num(b['rows'][0]['n']), pf(b['rows'][0]['nPct'], 0),
                        pf(b['rows'][0]['inputPct']), pf(b['rows'][0]['outputPct']),
                        num(b['edges'][-1]), num(acc_n), pf(acc_n / b['n'] * 100, 0),
                        pf(acc_in / tot_in * 100), pf(acc_out / tot_out * 100),
                        b['rows'][-1]['label'], num(b['rows'][-1]['n']),
                        pf(b['rows'][-1]['nPct'], 0), pf(b['rows'][-1]['outputPct'])))
    if mis:
        lines.append(mis['impact'] + '。')
    return dict(title=title,
                tag='按单次输出 token 互斥分档 · 输入份额 vs 输出份额',
                sub='每一行左边标出该档的请求次数与占比，两个圆点分别是它占走的输入 token 份额'
                    '与产出的输出 token 份额，连线越长说明「吃得多、产得少」。',
                notes=[''.join(lines)] if lines else [], marks=[])


# --- §06 工具管线 ---

def sec_tools(doc, M, ctx, findings, options):
    tl = M['tools']
    if not tl['n']:
        return None
    st = tl['stage'] or {}
    names = ' / '.join(sorted({b['cmd'] for b in (tl.get('byCmd') or [])
                               if b['cmd'] not in ('bash', 'sh') and
                               any(t.get('kind') != 'cli' and (t.get('tool') == b['cmd'])
                                   for t in (doc.get('tools') or []))})[:3])
    title = '工具管线：%s 秒里有 %s 不是在执行' % (num(tl['durSum'], 0), ctx['preparePct']) \
        if st.get('prepare') and st.get('cliTotal') and \
        st['prepare'] / st['cliTotal'] * 100 >= TH['prepareSharePct'] else \
        '工具管线：%s 次调用共 %s' % (ctx['nTools'], ctx['toolDur'])
    sub = '把端到端时间按真实事件拆开：%s 次落本地进程的 CLI 占 %s，%s 次内置工具%s占 %s。' % (
        ctx['cliCount'], ctx['cliDur'], ctx['builtinCount'],
        '（%s）' % names if names else '', ctx['builtinDur'])
    notes = []
    f1 = fnd(findings, 'prepare-dominance')
    if f1:
        notes.append('工具不是慢在执行：%s。' % f1['quant'])
    f2 = fnd(findings, 'approval-replay')
    if f2:
        notes.append('叠加审批重放：%s —— %s。' % (f2['quant'], f2['impact']))
    f3 = fnd(findings, 'approval-wait')
    if f3:
        notes.append('%s（%s），%s。' % (f3['title'], f3['quant'], f3['impact']))
    if st.get('source') == 'aggregate':
        notes.append('口径提示：原始日志未保留逐工具的三段时刻，本图三段耗时来自聚合还原'
                     '（prepare %s / run %s / result %s），只保证总量正确，不保证逐次分布。'
                     % (ctx['prepare'], ctx['toolRun'], ctx['toolResult']))
    return dict(title=title,
                tag='%s 次调用 · tool-start → tool-result' % ctx['nTools'],
                sub=sub, notes=notes, marks=[])


# --- §07 token 结构 ---

def sec_tokens(doc, M, ctx, findings, options):
    t = M['tokens']
    if t['input'] is None:
        return None
    est = (fnd(findings, 'cache-prefix') or {}).get('extra', {}).get('estimate')
    cache_clause = ('，缓存命中占全部输入的 %s，剩下的 %s 是全价重发的上下文'
                    % (ctx['hit'], ctx['fresh'])) if t['cacheRead'] is not None else \
        '，日志未记录缓存命中，无法区分全价与命中部分'
    sub = '输出只占总量 %s%s' % (ctx['outShare'], cache_clause)
    notes = []
    if t['deliveredChars']:
        notes.append('单份 %s 字符交付消耗 %s 输入 = 每字符 %s 输入 token、%s 墙钟。'
                     % (num(t['deliveredChars']), ctx['inputM'], ctx['inputPerChar'],
                        ctx['spanPerChar']))
    if ctx['sens']:
        notes.append('本页不虚构金额：计费输入 = %s（全价）+ %s × k（缓存读折扣）。%s。'
                     '各假设下输出都只占 %s，成本敏感度几乎全在「输入 + 缓存折扣」。'
                     % (ctx['fresh'], ctx['cacheRead'], ctx['sensText'], ctx['outShareRange']))
    if est and est.get('savePct') is not None:
        notes.append('单看一条杠杆：把低命中成员的命中率拉到 %d%%，计费输入（k = %s）'
                     '可从 %s 降到 %s，约 −%s。'
                     % (est['targetHit'], est['k'], kfmt(est['nowBillable']),
                        kfmt(est['newBillable']), pf(est['savePct'], 0)))
    if ctx['byModel']:
        notes.append('分模型：%s。' % ctx['modelText'])
    return dict(title='token 结构：%s 的输入输出比' % ctx['ratio'],
                tag='%s in%s/ %s out' % (ctx['input'],
                                          '（命中 %s）' % ctx['cacheRead']
                                          if t['cacheRead'] is not None else '', ctx['output']),
                sub=sub + '。', notes=notes, marks=[])


# --- §08 缓存命中率 ---

def sec_cache(doc, M, ctx, findings, options):
    t = M['tokens']
    if t['cacheRead'] is None:
        return None
    pl = M['cache']['plateau']
    bm = M['cache']['byMember']
    lo, hi = ctx.get('hitLow'), ctx.get('hitHigh')
    sub = '分层看，命中率从 %s（%s）到 %s（%s）横跨全区间；%s' % (
        pf(lo['hitPct'], 0) if lo else '—', lo['label'] if lo else '—',
        pf(hi['hitPct'], 0) if hi else '—', hi['label'] if hi else '—',
        '逐请求看，命中量并不随对话变长而线性扩张，而是封顶在稳定前缀长度。'
        if pl and any(p['plateau'] for p in pl['panels']) else
        '逐请求看，命中量随上下文增长而增长，前缀基本稳定。')
    notes = []
    if pl:
        parts = []
        for p in pl['panels']:
            if p['plateau']:
                parts.append('%s 的输入从 %s 涨到 %s，命中量却始终停在 %s–%s，命中率因此从 %s 掉到 %s'
                             % (p['label'], num(p['series'][0][1]), num(p['maxInput']),
                                num(p['minCr']), num(p['maxCr']),
                                pf(p['firstHitPct'], 0), pf(p['lastHitPct'], 0)))
            else:
                parts.append('%s 的请求命中 %s–%s（复用上一轮输入的 %s）'
                             % (p['label'], num(p['minCr']), num(p['maxCr']), pf(p['hitPct'], 0)))
        others = [m for m in bm if m['maxCr'] and m['id'] not in [p['member'] for p in pl['panels']]]
        if others:
            parts.append('而 ' + '、'.join('%s 的命中量能长到 %s（%s）'
                                          % (m['label'], num(m['maxCr']['cr']),
                                             pf(m['maxCr']['hitPct'], 0)) for m in others[:3]))
        notes.append('；'.join(parts) + '。能不能长，取决于注入内容是否逐轮变化。')
    f = fnd(findings, 'cache-prefix')
    if f and f['evidence']:
        notes.append('机制（源码证据）：%s。' % '；'.join(
            ev_text(ctx, eid) or eid for eid in
            [k for k, v in ctx['ev'].items() if v.get('ref') in f['evidence']][:3]))
    est = (f or {}).get('extra', {}).get('estimate')
    if est and est.get('savePct') is not None:
        notes.append('提升空间（结构性估算）：若低命中成员达到 %d%% 前缀复用，全 run 全价输入 '
                     '%s → ≈%s，按 k = %s 计费输入 %s → ≈%s，即同等输出下计费输入下降约 %s。'
                     '前提是供应商缓存窗口与 TTL 支持长前缀。'
                     % (est['targetHit'], ctx['freshM'], kfmt(est['newFresh']), est['k'],
                        kfmt(est['nowBillable']), kfmt(est['newBillable']), pf(est['savePct'], 0)))
    return dict(title='缓存命中率：%s%s' % (ctx['hit'], '，且命中量有平台期'
                                            if pl and any(p['plateau'] for p in pl['panels']) else ''),
                tag='cacheRead / input · 分层 + 逐请求曲线', sub=sub, notes=notes, marks=[])


# --- §09 历史对比 ---

def sec_history(doc, M, ctx, findings, options):
    h = M['history']
    if len([x for x in h['rows'] if x.get('wall') is not None]) < 2:
        return None
    d = h['deltas']
    if d:
        title = '历史对比：墙钟 %s，全价输入 %s' % (ctx['dWall'], ctx['dFresh'])
        sub = '与上一次 run（%s）相比：墙钟 %s → %s s（%s），%s' % (
            ctx['prevRun'], ctx['dWallFrom'], num(h['current']['wall'], 1), ctx['dWall'],
            '但全价输入 %s → %s（%s）%s' % (ctx['dFreshFrom'], num(M['tokens']['fresh']),
                                            ctx['dFresh'],
                                            '，缓存命中率 %s → %s' % (ctx['dHitFrom'], ctx['hit1'])
                                            if d['hitRate'] else '')
            if d['freshInput'] else '' ) + '。'
    else:
        title = '历史对比：%s 次 run 趋势' % ctx['nHist']
        sub = '无可比的相邻 run，仅列趋势。'
    notes = []
    for fid in ('speed-no-saving', 'hit-drop'):
        f = fnd(findings, fid)
        if f:
            notes.append('%s：%s。' % (f['title'], f['impact']))
    if any(w['kind'] == 'check' for w in M['works']) is False and ctx.get('checked') is False:
        notes.append('本次无 check work、无 delivery.checked；墙钟差异里含这一段的结构性变化，'
                     '不能全部归因于效率改动。')
    notes.append('%s 次 run 的任务与模型配比不同，本图只能看趋势，不是改动前后的对照实验。'
                 % ctx['nHist'])
    return dict(title=title, tag='%s 次 run · 墙钟 / 命中率 / 全价输入' % ctx['nHist'],
                sub=sub, notes=notes, marks=[])


# --- §10 时间线 ---

def sec_timeline(doc, M, ctx, findings, options):
    ev = M['events']
    if not ev:
        return None
    auto = all(e.get('source') == 'auto' for e in ev)
    sub = '圆点语义：实心 = run / 阶段开始，灰边 = 正常完成，浅红 = 值得关注的成本或空闲事件，红 = 风险点。'
    if auto:
        sub = '本节时点由 run / 阶段 / work 边界与失败记录自动生成（原始日志未提供人工筛选的关键时点）。' + sub
    elif (doc.get('meta') or {}).get('source'):
        sub = '完整逐事件时间线见 %s。' % (doc['meta'].get('timelineRef') or doc['meta']['source']) + sub
    return dict(title='关键时点',
                tag='%s 个节点 · %s → %s' % (num(len(ev)), ctx['startClock'], ctx['endClock']),
                sub=sub, notes=[], marks=[])


# --- §11 / §12 ---

def sec_waste(doc, M, ctx, findings, options, waste):
    if not waste:
        return None
    return dict(title='可量化的浪费项',
                tag='%s 项 · 全部来自日志实测' % num(len(waste)),
                sub='每一项都能在原始日志里找到对应记录，不含推测值。',
                notes=[], marks=[])


def sec_options(doc, M, ctx, findings, options, waste):
    if not options:
        return None
    lines = {}
    for o in options:
        lines.setdefault(o.get('line', 'patch'), []).append(o['rk'])

    def span_rks(rks):
        return rks[0] if len(rks) == 1 else '%s–%s' % (rks[0], rks[-1])

    mains = []
    if 'token' in lines:
        mains.append('**把稳定前缀缓存起来**（token，%s）' % span_rks(lines['token']))
    if 'time' in lines:
        mains.append('**把串行段拆开**（时间，%s）' % span_rks(lines['time']))
    sub = ('%s主线：%s。' % ('两条' if len(mains) == 2 else '', '与'.join(mains))) \
        if mains else ''
    rest = [o['rk'] for o in options if o.get('line') == 'patch']
    risk = [o['rk'] for o in options if o.get('line') == 'risk']
    if rest:
        sub += '其余%s项是低改动成本的补丁%s。' % (cn(len(rest)), '（%s）' % '、'.join(rest)
                                                   if len(rest) <= 4 else '')
    if risk:
        sub += '%s 是必须由产品侧裁决的风险项。' % '、'.join(risk)
    return dict(title='建议：按预期收益排序',
                tag='%s–%s · 收益 / 证据 / 落点' % (options[0]['rk'], options[-1]['rk']),
                sub=sub.replace('**', ''), notes=[], marks=[])


# ---------------------------------------------------------------- 页头

def build_header(doc, M, ctx, findings, options):
    o = M['run'].get('outcome') or {}
    st, chk = o.get('status'), o.get('checked')
    if chk is False and st in ('published', 'delivered', 'submitted'):
        outcome_phrase = '交付成功、但**未经独立核查**'
    elif chk:
        outcome_phrase = '交付并完成独立核查'
    elif st in ('failed', 'error'):
        outcome_phrase = '未成功交付'
    else:
        outcome_phrase = '以 %s 结束' % (st or '未记录状态')
    deliver = ''
    if ctx['deliveredChars']:
        deliver = '，产出 %s 字符正文%s' % (num(ctx['deliveredChars']),
                                            '并直接发布' if chk is False else '')
    q = FOUR_QUESTIONS if M['tokens']['cacheRead'] is not None else \
        '时间花在哪、token 花在哪、瓶颈落在哪一段、先改哪一条'
    src = ctx['source']
    lede = ('一次%s的运行：**%s 个 work item、%s 次模型请求、%s 次工具调用**%s。'
            '本页把 %s 重算成图，回答四个问题：**%s**。所有数字均由日志逐条重新聚合，'
            '并与已有分析报告的口径交叉校验；日志缺失的部分明确标注为缺口，不做推测。'
            % (outcome_phrase, ctx['nWorks'], ctx['nReqs'], ctx['nTools'], deliver, src, q))

    meta = []
    if M['run'].get('taskId'):
        meta.append(('TASK', ctx['taskId']))
    if M['run'].get('roomId'):
        meta.append(('ROOM', ctx['roomId']))
    meta.append(('WINDOW', '%s → %s' % (ctx['startClock'], ctx['endClock'])))
    if M['run'].get('commit'):
        meta.append(('COMMIT', ctx['commit']))
    if ctx['version'] != '—':
        meta.append(('VERSION', ctx['version']))
    meta.append(('OUTCOME', ctx['outcome']))

    mp = ctx.get('maxPhase')
    stats = [dict(n=ctx['spanMMSS'], k='墙钟 %s' % ctx['span']),
             dict(n=ctx['nWorks'], k='work item'),
             dict(n=ctx['nReqs'], k='模型请求'),
             dict(n=ctx['nTools'], k='工具调用'),
             dict(n=ctx['speedup'], k='并行加速比'),
             dict(n=ctx['inputM'], k='输入 token')]
    if M['tokens']['cacheRead'] is not None:
        stats.append(dict(n=ctx['hit'], k='缓存命中率', key='hit'))
    else:
        stats.append(dict(n=pf(M['concurrency']['fleetUtil'], 0), k='车队利用率', key='fleet'))
    if mp:
        stats.append(dict(n=ctx['maxPhasePct'], k='%s独占墙钟' % mp['label'], key='lane'))
    focal = []
    if (M['tokens']['hitPct'] or 100) < TH['hitFloorPct']:
        focal.append('hit')
    if mp and (mp['wallPct'] or 0) >= 30:
        focal.append('lane')
    if not focal:
        focal = ['fleet']
    for s in stats:
        s['focal'] = s.get('key') in focal[:2]
    return dict(idRow='run analysis · **run:%s**%s' % (ctx['runId'],
                                                        ' · ' + ctx['runTitle'] if ctx['runTitle'] else ''),
                tsRow='%s %s → %s · %s · %s' % (ctx['startedDate'], ctx['startClock'],
                                                ctx['endClock'], ctx['span'],
                                                ctx['runName'] or ctx['runId']),
                lede=lede, meta=meta, stats=stats)


# ---------------------------------------------------------------- 页脚

def build_caliber(doc, M, ctx, findings, options):
    meta = doc.get('meta') or {}
    d = meta.get('derived') or {}
    items = [meta.get('pairingNote') or
             '模型请求按 (workId, attempt, requestId) 配对发出事件与用量事件；工具按同一 work 内 '
             'tool-start / tool-result 的出现顺序配对；首次预留请求标记为 __initial_reserved_request__。']
    items.append('计时统一用原始日志的事件时刻（%s）；本页所有区间均以「事件时刻 = 起点，'
                 '+ 实测耗时 = 终点」重算。' % (meta.get('clock') or 'web_events.at'))
    if d.get('clockDrift') is not None:
        items.append('日志自带的相对秒列与重算值最大偏差 %.3f s，在四舍五入误差内。' % d['clockDrift'])
    items.append('并发 / 利用率用 coveredDuration（区间并集）而非求和；'
                 '「全局忙碌」= 模型区间 ∪ 工具区间的并集。')
    if M['tokens']['cacheRead'] is not None:
        items.append('缓存口径 cacheRead / input，input 已含命中部分。')
    tot = []
    if M['counts']['requests']:
        tot.append('%s 次请求' % ctx['nReqs'])
    if M['tokens']['input'] is not None:
        tot.append('%s 输入' % ctx['input'])
    if M['tokens']['cacheRead'] is not None:
        tot.append('%s 命中' % ctx['cacheRead'])
    if M['tokens']['output'] is not None:
        tot.append('%s 输出' % ctx['output'])
    if M['tools']['n']:
        tot.append('%s 次工具 / %s' % (ctx['nTools'], ctx['toolDur']))
    if M['tools']['fails']:
        tot.append('%s 次失败 / %s' % (ctx['fails'], ctx['failDur']))
    if M['cache']['coldStarts']['n']:
        tot.append('%s 次冷启动 / %s 输入' % (ctx['coldN'], ctx['coldInput']))
    items.append('本页 %s 均由 %s 条规范化事件逐条重算%s。'
                 % ('、'.join(tot), ctx['events'] or num(d.get('eventCount')),
                    '，与已有分析报告交叉校验一致' if (doc.get('overrides') or {}).get('metrics')
                    or meta.get('crossChecked') else ''))
    for m in ((doc.get('overrides') or {}).get('metrics') or []):
        items.append('口径差异（%s）：报告口径 %s（%s）；本页采用 %s。%s'
                     % (m['name'], m['reportValue'], m.get('scope') or '未说明',
                        m['templateValue'], m.get('resolution') or ''))
    f = fnd(findings, 'no-check')
    if f:
        items.append('本次无 check work、无 delivery.checked：%s。%s' % (f['quant'], f['impact']))
    return items


def build_gaps(doc, M, ctx, findings, options, skipped=None):
    meta = doc.get('meta') or {}
    items = []
    # 图级可用性键 → 所属章节（plateau 是 §08 的附图，costMoney 是 §07 的口径）
    alias = dict(costMoney='tokens', plateau='cache', events='timeline', gantt='gantt')
    ixmap = {k: ix for k, ix in SECTIONS}
    dropped = {alias.get(s['section'], s['section']) for s in (skipped or [])}
    for g in M['availability']['gaps']:
        key = alias.get(g['section'], g['section'])
        if key in dropped:
            continue                      # 整节已跳过，页脚由「已跳过」那条声明，避免重复
        items.append('§%s 已降级：%s' % (ixmap.get(key, '—'), g['reason']))
    narr = (doc.get('overrides') or {}).get('narrative') or {}
    for key in narr:
        items.append('§%s 结论措辞含人工覆盖（overrides.narrative）；页面数字仍由日志重算，未做调整。'
                     % (ixmap.get(key, '—')))
    for t in M['availability']['trustBoundary']:
        items.append(t)
    if M['events'] and all(e.get('source') == 'auto' for e in M['events']):
        items.append('§10 时间线的时点由日志边界自动生成，非人工挑选，可能遗漏只存在于'
                     '原始日志正文中的语义节点。')
    if M['tools']['stage'] and M['tools']['stage'].get('source') == 'aggregate':
        items.append('§06 工具三段耗时来自聚合还原而非逐事件配对，逐次分布不可用。')
    if M['phases'] and (doc.get('meta') or {}).get('phasesInferred'):
        items.append('§02 阶段划分由 work 的 kind 聚类推断，非日志显式声明的阶段边界。')
    for r in (meta.get('risks') or []):
        items.append(r)
    return items


# ---------------------------------------------------------------- 入口

SEC_BUILDERS = dict(gantt=sec_gantt, phaseShares=sec_phases, workBars=sec_works,
                    latency=sec_latency, buckets=sec_buckets, toolpipe=sec_tools,
                    tokens=sec_tokens, cache=sec_cache, history=sec_history,
                    timeline=sec_timeline, waste=sec_waste, options=sec_options)


def derive(doc, M):
    """契约 + 指标 → 报告全部文案与结构。build.py 只负责渲染，不做任何判断。"""
    ctx = build_ctx(doc, M)
    findings = run_rules(doc, M, ctx)
    options = build_options(findings, doc)
    waste = build_waste(findings, doc)
    sections, skipped = {}, []
    order = (doc.get('overrides') or {}).get('sectionOrder') or [k for k, _ in SECTIONS]
    ix = dict(SECTIONS)
    for key in order:
        fn = SEC_BUILDERS.get(key)
        if not fn:
            continue
        avail = M['availability'].get(key, True) if key not in ('timeline', 'waste', 'options') else True
        body = None
        if avail:
            try:
                body = fn(doc, M, ctx, findings, options, waste) \
                    if key in ('waste', 'options') else fn(doc, M, ctx, findings, options)
            except Exception as e:                       # noqa: BLE001
                body = None
                skipped.append(dict(section=key, reason='文案生成失败：%s' % e))
        if body is None:
            reason = next((g['reason'] for g in M['availability']['gaps']
                           if g['section'] == key), '本节所需数据缺失，已跳过')
            skipped.append(dict(section=key, ix=ix.get(key), reason=reason))
            continue
        # 人工措辞覆盖（只改措辞，不改数字）
        nar = ((doc.get('overrides') or {}).get('narrative') or {}).get(key)
        if isinstance(nar, str) and nar:
            body['notes'] = list(body.get('notes') or []) + [nar]
        elif isinstance(nar, dict):
            for k2 in ('title', 'tag', 'sub'):
                if nar.get(k2):
                    body[k2] = nar[k2]
            if nar.get('note'):
                body['notes'] = list(body.get('notes') or []) + [nar['note']]
        body['ix'] = ix.get(key)
        body['key'] = key
        body.setdefault('marks', [])
        sections[key] = body
    R = dict(ctx=ctx, header=build_header(doc, M, ctx, findings, options),
             sections=sections, order=[k for k in order if k in sections],
             findings=findings, options=options, waste=waste,
             caliber=build_caliber(doc, M, ctx, findings, options),
             gaps=build_gaps(doc, M, ctx, findings, options, skipped) +
                  ['§%s 已跳过：%s' % (s.get('ix') or '—', s['reason']) for s in skipped],
             skipped=skipped)
    return R
