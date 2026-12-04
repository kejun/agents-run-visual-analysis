# -*- coding: utf-8 -*-
"""十张图的数据驱动绘制层。

约定
----
1. 每个 chart_* 函数签名统一为 ``(M, RU, doc) -> (svg_html, facts)``：
   - M  = core/metrics.compute() 的结果（只有派生指标，没有文案）
   - RU = core/rules.derive() 的结果（只有文案，没有几何）；命名为 RU 以免遮住 lib.R() 矩形基元
   - doc= 契约 JSON 原件，仅在需要逐条明细（如逐请求序列）时读取
   - facts = 供 build.py 回填到文案里的占位符（如 §01 tag 的 {pxsec}）
2. 函数体内**不得**出现任何具体数字或具体结论文案；所有文本由 M / R 计算得到。
3. 缺项降级：调用方（build.py）已按 M['availability'] 决定是否渲染；
   函数内部再对可选字段（cacheRead / stage / tokens）做一次判空。
4. 几何约束：viewBox 宽恒为 lib.W = 1440；高按行数动态计算；
   字号恒 >= 16；每张图 ACCENT 焦点 <= 2 处。
"""
import math

from lib import *          # noqa: F401,F403  设计令牌 + 绘制基元
import fmt

# 每张图的 a11y slug（同时用作 SVG 内 id 前缀，必须全页唯一）
SLUG = dict(gantt='gantt', phaseShares='phases', workBars='works', latency='latency',
            buckets='buckets', toolpipe='toolpipe', tokens='tokens',
            hitrates='hitrates', plateau='plateau', history='history')

# 延迟散点的四档配色（按输出 token 档位由浅到深）；档数不足时取前 n 个
TIER_STYLE = [(SOFT, .45), (MUTED, .72), (INK, .88), (INK, 1.0), (INK, 1.0)]


def _label_of(members, mid):
    for m in members:
        if m['id'] == mid:
            return m['label']
    return mid or '?'


# ============================================================ §01 泳道甘特
def chart_gantt(M, RU, doc):
    mem = M['members']
    works = sorted(M['works'], key=lambda w: w['start'])
    phases = M['phases']
    span = M['span'] or 0.0
    n = max(1, len(mem))

    x0, x1 = 140, W - 32
    k = (x1 - x0) / span if span else 1.0
    PX = lambda t: x0 + (t or 0.0) * k

    lane_y0, lane_h, bar_h = 64, 52, 24
    H = lane_y0 + n * lane_h + 76
    s = []

    # ---- 顶部阶段带
    focal_i = max(range(len(phases)), key=lambda i: phases[i]['wallPct']) if phases else -1
    for i, p in enumerate(phases):
        a, b = PX(p['start']), PX(p['end'])
        cx = (a + b) / 2.0
        first = (i == 0)
        lab = '%s %s %s · %s' % (p['index'], p['label'], fmt.secs(p['wall']), fmt.pf(p['wallPct'], 1))
        s.append(T(0 if first else cx, 18, lab, mono=True, fill=MUTED,
                   anchor='start' if first else 'middle'))
        if first:
            s.append(L(0, 22, b - 2, 22, RULE))
        focal = (i == focal_i)
        s.append(R(a, 26, b - a, 26, fill=ACC8 if focal else PANEL,
                   stroke=ACC30 if focal else RULE, sw=1))
        if b - a > 90:
            s.append(T(cx, 44, fmt.secs(p['wall']), mono=True,
                       fill=ACCENT if focal else SOFT, anchor='middle'))

    # ---- 网格与阶段分界
    tk = ticks(0, span, 9)
    lanes_bottom = lane_y0 + n * lane_h
    for t in tk:
        s.append(L(PX(t), lane_y0, PX(t), lanes_bottom, GRID))
    for p in phases[1:]:
        s.append(L(PX(p['start']), 52, PX(p['start']), lanes_bottom + 4, RULE2, dash='3,3'))

    defs = HATCH('g-tool', SOFT, 5, 1.1, .6) + HATCH('g-idle', SOFT, 6, 1, .22)

    # ---- 泳道
    hot_dur = 0.25 * span
    longest = (M['quantities'] or {}).get('longestRequest') or {}
    for li, m in enumerate(mem):
        ly = lane_y0 + li * lane_h
        by = ly + 8
        s.append(T(x0 - 12, ly + 22, m['label'], mono=True, weight=500, fill=INK, anchor='end'))
        if m.get('util') is not None:
            s.append(T(x0 - 12, ly + 41, '%s 忙' % fmt.pf(m['util'], 0), fill=SOFT, anchor='end'))
        mine = [w for w in works if w['member'] == m['id']]
        for a, b in (m.get('idle') or []):
            if (b - a) * k < 2:                      # 太窄的空闲不画，避免噪点
                continue
            s.append(R(PX(a), by, PX(b) - PX(a), bar_h, fill='url(#g-idle)'))
        for w in mine:                               # work 墙钟底块
            s.append(R(PX(w['start']), by, max(PX(w['end']) - PX(w['start']), 1.5), bar_h,
                       fill=PANEL, stroke=RULE, rx=3))
        for a, b, att, wid, dur in (m.get('modelMarks') or []):
            hot = (dur is not None and dur > hot_dur)
            s.append(R(PX(a), by + 5, max(PX(b) - PX(a), 1.4), 14,
                       fill=ACCENT if hot else INK, op=1 if hot else .84, rx=1))
            if hot:
                txt = '%s · %s · 占墙钟 %s' % (att, fmt.secs(dur),
                                               fmt.pf(100.0 * dur / span, 1) if span else '—')
                if (PX(b) - PX(a)) > est_w(txt) + 24:
                    s.append(T(PX(a) + 12, by + 17, txt, mono=True, fill=PAPER))
        for a, b, ok, kind in (m.get('toolMarks') or []):
            s.append(R(PX(a), by + 5, max(PX(b) - PX(a), 1.4), 14, fill='url(#g-tool)',
                       stroke=RULE2, sw=.6, rx=1))

    # ---- 闲置注解（由数据推导，带纸底遮罩）
    def mask_note(x, y, txt):
        w = est_w(txt) + 14
        x = fit_x(x, txt, W - 40)
        return [R(x - 7, y - 15, w, 22, PAPER, op=.92), T(x, y, txt, mono=True, fill=MUTED)]

    ann = []
    if phases:
        p = phases[focal_i]
        if p['concurrency'] == 1 and len(mem) > 1:
            idle_agents = (p.get('idleMembers') or (len(mem) - 1))
            txt = ('%s段 %s × %d 人无任务 ≈ %s agent·s 闲置'
                   % (p['label'], fmt.secs(p['wall']), idle_agents,
                      fmt.num(p['wall'] * idle_agents)))
            lane = next((i for i, m in enumerate(mem)
                         if any(a >= p['start'] - .5 and b <= p['end'] + .5
                                for a, b in (m.get('idle') or []))), n - 1)
            ann.append((PX(p['start'] + .06 * p['wall']), lane_y0 + lane * lane_h + 26, txt))
    lead = max(mem, key=lambda m: (m.get('idle') or [[0, 0]])[0][1]
               if (m.get('idle') and m['idle'][0][0] <= 0.05 * span) else 0, default=None)
    if lead is not None:
        iv = lead['idle'][0]
        if iv[1] > 0.05 * span:
            txt = '%s 前 %s 未接单' % (lead['label'], fmt.secs(iv[1]))
            ann.append((PX(iv[1] * .12), lane_y0 + mem.index(lead) * lane_h + 26, txt))
    for x, y, txt in ann:
        s += mask_note(x, y, txt)

    # ---- 时间轴
    ay = lanes_bottom + 4
    s.append(L(x0, ay, x1, ay, RULE2))
    for t in tk:
        s.append(L(PX(t), ay, PX(t), ay + 5, RULE2))
        s.append(T(PX(t), ay + 22, tick_label(t), mono=True, fill=SOFT, anchor='middle'))
    s.append(T(x0, ay + 44, '单位：秒 · run 首事件 %s = 0' % fmt.clock(M['run'].get('startedAt')),
               mono=True, fill=SOFT))

    svg = fig(SLUG['gantt'], W, int(H), '%s 泳道甘特' % (M['run'].get('id') or 'run'),
              '%d 名成员在 %s 内的 work 跨度、模型请求区间、工具执行区间与空闲区，顶部为 %d 个阶段带。'
              % (len(mem), fmt.secs(span), len(phases)), s, defs)
    return svg, dict(pxsec=('%.2f' % k))


# ============================================================ §02 阶段份额
def chart_phase_shares(M, RU, doc):
    ph = M['phases']
    n = max(1, len(ph))
    has_tok = (M['_have']['inp'] and any(p.get('inputPct') is not None for p in ph))
    W_, H = W, 56 + n * 68 + 20
    x0, bw, row_h, y0 = 252, 980, 68, 56
    s = []

    series = [('墙钟份额', INK, .82, 'wallPct')]
    if has_tok:
        series += [('输入 token 份额', ACCENT, 1, 'inputPct'),
                   ('输出 token 份额', SOFT, .5, 'outputPct')]
    lx = x0
    for name, col, op, _ in series:
        s.append(R(lx, 12, 22, 11, col, op=op, rx=1))
        s.append(T(lx + 30, 22, name, fill=MUTED))
        lx += 30 + est_w(name, 16, mono=False) + 40

    for p in range(0, 101, 20):
        gx = x0 + bw * p / 100.0
        s.append(L(gx, y0 - 12, gx, y0 + n * row_h - 16, GRID))
        s.append(T(gx, y0 + n * row_h + 4, '%d%%' % p, mono=True, fill=SOFT, anchor='middle'))

    for i, p in enumerate(ph):
        y = y0 + i * row_h
        s.append(T(0, y + 16, '%s %s' % (p['index'], p['label']), weight=500))
        sub = '%s · %d req' % (fmt.secs(p['wall']), p.get('nreq') or 0)
        if p.get('ntool'):
            sub += ' · %d tool' % p['ntool']
        s.append(T(0, y + 38, sub, mono=True, fill=SOFT))
        for j, (_, col, op, key) in enumerate(series):
            v = p.get(key)
            if v is None:
                continue
            by = y + j * 16
            w = max(bw * v / 100.0, 1.5)
            s.append(R(x0, by, w, 11, col, op=op, rx=1))
            s.append(T(x0 + w + 9, by + 11, fmt.pf(v, 1), mono=True,
                       fill=col if col is not SOFT else MUTED))
        if i < n - 1:
            s.append(L(0, y + row_h - 12, W_ - 32, y + row_h - 12, RULE))

    svg = fig(SLUG['phaseShares'], W_, int(H), '%d 个阶段的墙钟与 token 份额对照' % len(ph),
              '各阶段分别占墙钟%s的百分比。' % ('、输入 token、输出 token' if has_tok else ''), s)
    return svg, {}


# ============================================================ §03 work 构成
def _work_tail(w, has_tok):
    """§03 条形图右侧的事实标注：有什么写什么，缺项自动省略。"""
    tail = '%d req' % (w.get('nreq') or 0)
    if has_tok and w.get('input') is not None:
        tail += ' · %s in' % fmt.kfmt(w['input'])
        if w.get('hitPct') is not None:
            tail += ' · 命中 %s' % fmt.pf(w['hitPct'], 0)
    if w.get('ntool'):
        tail += ' · %d tool' % w['ntool']
    return tail


def chart_work_bars(M, RU, doc):
    rows = sorted(M['works'], key=lambda w: -w['wall'])
    n = max(1, len(rows))
    maxwall = max((w['wall'] or 0) for w in rows) or 1.0
    x0, row_h, y0 = 336, 40, 44
    has_tok = M['_have']['inp']
    tails = [_work_tail(w, has_tok) for w in rows]
    # 右侧标注区按最宽的一条动态留白，任何数据都不会把文字挤出画布
    reserve = 80 + max(est_w(t) for t in tails) + 16
    sc = (W - 32 - x0 - reserve) / maxwall
    H = y0 + n * row_h + 56
    s = []
    defs = HATCH('w-tool', SOFT, 5, 1.1, .6)
    lg = [('模型时间', INK, .82, None), ('工具时间', None, 1, 'url(#w-tool)'),
          ('其它（调度/间隙）', RULE2, .6, None)]
    lx = x0
    for name, col, op, fl in lg:
        s.append(R(lx, 10, 22, 11, fl or col, op=op if not fl else 1,
                   stroke=RULE2 if fl else None, sw=.6 if fl else 1, rx=1))
        s.append(T(lx + 30, 20, name, fill=MUTED))
        lx += 30 + est_w(name, 16, mono=False) + 38

    for i, w in enumerate(rows):
        y = y0 + i * row_h
        s.append(T(0, y + 16, w['shortId'], mono=True, weight=500))
        s.append(T(214, y + 16, _label_of(M['members'], w['member']), mono=True, fill=SOFT))
        if w.get('label'):
            s.append(T(0, y + 35, w['label'], fill=SOFT))
        segs = [((w.get('model') or 0), INK, .82, None),
                ((w.get('tool') or 0), None, 1, 'url(#w-tool)'),
                (max(w.get('other') or 0, 0), RULE2, .6, None)]
        cx = x0
        for val, col, op, fl in segs:
            pw = val * sc
            if pw < 0.6:
                continue
            s.append(R(cx, y + 4, max(pw, 1), 17, fl or col, op=op if not fl else 1,
                       stroke=RULE2 if fl else None, sw=.6 if fl else 1))
            cx += pw
        s.append(T(cx + 10, y + 18, fmt.secs(w['wall']), mono=True, weight=500))
        tail = tails[i]
        s.append(T(cx + 80, y + 18, tail, mono=True, fill=SOFT))
        if i < n - 1:
            s.append(L(0, y + row_h - 3, W - 32, y + row_h - 3, RULE))

    ay = y0 + n * row_h - 3
    tk = ticks(0, maxwall, 8)
    for t in tk:
        gx = x0 + t * sc
        s.append(L(gx, y0 - 8, gx, ay, GRID))
        s.append(T(gx, ay + 22, tick_label(t), mono=True, fill=SOFT, anchor='middle'))
    # 轴单位放在最后一个刻度之后，且必须留在画布内
    unit = '墙钟秒'
    ux = min(x0 + tk[-1] * sc + 20, W - 32 - est_w(unit, 16))
    s.append(T(ux, ay + 22, unit, mono=True, fill=SOFT))

    svg = fig(SLUG['workBars'], W, int(H), '%d 个 work item 的墙钟构成' % len(rows),
              '每个 work 的墙钟按模型时间、工具时间与其它间隙分段，按墙钟降序排列。', s, defs)
    return svg, {}


def _fnd(RU, fid):
    for f in (RU.get('findings') or []):
        if f.get('id') == fid:
            return f
    return None


def _att(a):
    """attempt 名的显示化：冷启动请求统一写作 cold。"""
    return 'cold' if a == '__initial_reserved_request__' else (a or '')


# ============================================================ §04 延迟分布
def chart_latency(M, RU, doc):
    la = M['latency']
    pts = sorted(la['points'], key=lambda p: p[1])
    n = len(pts)
    has_out = M['_have']['out'] and all(p[2] is not None for p in pts)
    has_in = M['_have']['inp']
    dmax = max((p[1] or 0) for p in pts) or 1.0

    x0, bw = 96, W - 96 - 32 - 2 * 24
    bw = 1264
    base, H = 336, 404
    X = lambda d: x0 + bw * math.sqrt(max(d, 0.0) / dmax)
    s = []

    # ---- 图例（输出 token 档位）
    tiers = (M['buckets'] or {}).get('colorTiers') or []
    if has_out and tiers:
        lx = x0
        for i, t in enumerate(tiers):
            col, op = TIER_STYLE[min(i, len(TIER_STYLE) - 1)]
            s.append(C(lx + 5, 18, 5, col, op=op))
            s.append(T(lx + 16, 23, t['label'], fill=MUTED))
            lx += 16 + est_w(t['label'], 16, mono=False) + 34
    s.append(T(W - 32, 23, '%d 次请求 · 每点一次 · 横轴 √ 刻度' % n,
               mono=True, fill=SOFT, anchor='end'))

    # ---- 网格 + 轴（√ 空间取整刻度，末位补上真实最大值）
    sq = [t * t for t in ticks(0, math.sqrt(dmax), 7)]
    if sq[-1] < dmax * .98:
        sq.append(dmax)
    for t in sq:
        s.append(L(X(t), 40, X(t), base, GRID))
    s.append(L(x0, base, x0 + bw, base, RULE2))
    for t in sq:
        s.append(L(X(t), base, X(t), base + 5, RULE2))
        lab = ('%.1f' % t) if abs(t - dmax) < 1e-9 else tick_label(t)
        s.append(T(X(t), base + 24, lab, mono=True, fill=SOFT, anchor='middle'))
    s.append(T(x0 + bw, base + 50, '单次模型请求耗时（秒）', mono=True, fill=SOFT, anchor='end'))
    stat = []
    for k, lab in (('median', '中位'), ('mean', '均值'), ('p90', 'p90'), ('p99', 'p99')):
        if la.get(k) is not None:
            stat.append('%s %s' % (lab, fmt.secs(la[k], 2)))
    if stat:
        s.append(T(x0, base + 50, ' · '.join(stat) +
                   ('（全 %d 次口径，最近秩法）' % n), mono=True, fill=MUTED))

    # ---- 点阵：同一 x 桶内向上堆叠，桶宽自适应以保证不顶到图例
    avail = base - 46
    step = 11
    for bp in (11, 14, 18, 24, 32, 44, 64, 96):
        lv = {}
        for p in pts:
            b = int(X(p[1]) / bp)
            lv[b] = lv.get(b, 0) + 1
        if lv and max(lv.values()) * step <= avail:
            break
    pos = {}
    for p in pts:
        bx = int(X(p[1]) / bp)
        l = lv.get(bx, 0)
        lv[bx] = l + 1
        y = base - 6 - l * step
        x = X(p[1])
        hot = abs(p[1] - dmax) < 1e-9
        if has_out and tiers:
            j = next((i for i, e in enumerate((M['buckets'] or {}).get('colorEdges') or [])
                      if p[2] < e), len(tiers) - 1)
            col, op = TIER_STYLE[min(j, len(TIER_STYLE) - 1)]
        else:
            col, op = INK, .85
        s.append(C(x, y, 5, ACCENT if hot else col, op=1 if hot else op))
        pos[(p[1], p[3], p[4])] = (x, y)

    # ---- 长尾标注（阶梯错开，最多 4 条）
    for i, t in enumerate((la.get('tail') or [])[:4]):
        xy = pos.get((t['dur'], t['member'], t['attempt']))
        if not xy:
            continue
        x, y = xy
        ly = 96 + i * 28
        lab = '%s · %s %s' % (fmt.secs(t['dur']), t['member'], _att(t['attempt']))
        if has_in and t.get('input') is not None and t.get('output') is not None:
            lab += ' · %s in / %s out' % (fmt.num(t['input']), fmt.num(t['output']))
        s.append(L(x, y - 7, x, ly + 6, ACCENT if i == 0 else RULE2, dash='3,3'))
        s.append(T(fit_x(x - 8, lab, W - 40, anchor='end'), ly, lab, mono=True,
                   fill=ACCENT if i == 0 else MUTED, anchor='end'))

    svg = fig(SLUG['latency'], W, H, '%d 次模型请求的耗时分布' % n,
              '每个点是一次模型请求，横轴为耗时的平方根刻度%s；最长一次 %s。'
              % ('，颜色表示输出 token 档位' if (has_out and tiers) else '', fmt.secs(dmax)), s)
    return svg, {}


# ============================================================ §05 档位哑铃
def chart_buckets(M, RU, doc):
    bk = M['buckets']
    rows = bk['rows']
    n = max(1, len(rows))
    x0, bw = 268, 900
    y0, row_h = 62, 62
    H = y0 + n * row_h + 52
    s = []

    s.append(C(x0, 18, 6, INK, op=.85))
    s.append(T(x0 + 14, 23, '占请求次数 / 占输入 token', fill=MUTED))
    s.append(C(x0 + 320, 18, 6, ACCENT))
    s.append(T(x0 + 334, 23, '占输出 token', fill=MUTED))
    s.append(T(W - 32, 23, '互斥分档（累计口径见下方注）', mono=True, fill=SOFT, anchor='end'))

    for p in range(0, 101, 20):
        gx = x0 + bw * p / 100.0
        s.append(L(gx, y0 - 14, gx, y0 + n * row_h - 22, GRID))
        s.append(T(gx, y0 + n * row_h + 2, '%d%%' % p, mono=True, fill=SOFT, anchor='middle'))

    top = (bk.get('topShare') or {}).get('label')
    for i, r in enumerate(rows):
        y = y0 + i * row_h
        focal = (r['label'] == top)
        s.append(T(0, y + 14, r['label'], mono=True, weight=500,
                   fill=ACCENT if focal else INK))
        s.append(T(0, y + 34, '%d 次 · 占请求 %s' % (r['n'], fmt.pf(r['nPct'], 0)), fill=SOFT))
        pi, po = r['inputPct'], r['outputPct']
        if pi is None or po is None:            # 空档位（0 次请求）：无份额可画
            s.append(T(x0, y + 21, '该档无请求', fill=SOFT))
            if i < n - 1:
                s.append(L(0, y + row_h - 12, W - 32, y + row_h - 12, RULE))
            continue
        xi, xo = x0 + bw * pi / 100.0, x0 + bw * po / 100.0
        s.append(L(min(xi, xo), y + 15, max(xi, xo), y + 15, RULE2, sw=1))
        s.append(C(xi, y + 15, 6.5, INK, op=.85))
        s.append(C(xo, y + 15, 6.5, ACCENT if focal else INK, op=1 if focal else .55))
        s.append(T(max(xi, xo) + 14, y + 11, '输入 %s' % fmt.pf(pi, 1), mono=True, fill=MUTED))
        s.append(T(max(xi, xo) + 14, y + 31, '输出 %s' % fmt.pf(po, 1), mono=True,
                   fill=ACCENT if focal else MUTED))
        if i < n - 1:
            s.append(L(0, y + row_h - 12, W - 32, y + row_h - 12, RULE))

    svg = fig(SLUG['buckets'], W, int(H), '请求档位：输入份额与输出份额的错位',
              '按单次请求输出 token 分成 %d 个互斥档位，每行显示该档占请求次数、占输入 token 与'
              '占输出 token 的百分比，两点连线越长说明吃得多产得少。' % len(rows), s)
    return svg, {}


# ============================================================ §06 工具管线
def chart_toolpipe(M, RU, doc):
    tl = M['tools']
    TOT = tl['durSum'] or 0.0
    x0, bw = 120, 1200
    sc = bw / TOT if TOT else 1.0
    stage = tl.get('stage')
    claims = tl.get('claims') or {}
    H = 296
    s = []

    s.append(T(0, 22, '%d 次工具调用 · 端到端 %s（tool-start → tool-result%s）'
               % (tl['n'], fmt.secs(TOT), '，含审批与 prepare' if stage else ''),
               mono=True, fill=MUTED))

    # ---- CLI 行（三段管线）
    y1 = 66
    s.append(T(0, y1 + 14, '%s 次 CLI 进程' % fmt.num(tl['cliCount']), weight=500))
    s.append(T(0, y1 + 34, fmt.secs(tl['cliDur']), mono=True, fill=SOFT))
    if stage and stage.get('prepare') is not None:
        segs = [('调度 / 审批 / prepare', stage['prepare'], ACCENT, 1,
                 'tool-start → processStarted'),
                ('进程真正运行', stage['run'], INK, .82, 'processStarted → processFinished'),
                ('结果回传', stage['result'], SOFT, .55, 'processFinished → tool-result')]
    else:
        segs = [('端到端（原始日志未保留三段时刻）', tl['cliDur'], INK, .82,
                'tool-start → tool-result')]
    cx = x0
    for name, val, col, op, sub in segs:
        w = (val or 0) * sc
        s.append(R(cx, y1, max(w, 1.5), 30, col, op=op))
        if w > 70:
            s.append(T(cx + w / 2, y1 + 20, fmt.secs(val), mono=True, fill=PAPER, anchor='middle'))
        cx += w
    lab_y, prev_end = y1 + 52, 0
    off = 0
    for name, val, col, op, sub in segs:
        lx = x0 + off + 2
        off += (val or 0) * sc
        txt = '%s  %s（%s）' % (name, fmt.secs(val), fmt.pf(100.0 * (val or 0) / TOT, 0) if TOT else '—')
        lx = max(lx, prev_end + 14)
        wmax = max(est_w(txt), est_w(sub))       # 两行都要收进画布，取更宽的一行
        anchor = 'start'
        if lx + wmax > W - 32:
            lx, anchor = W - 32, 'end'
        s.append(L(x0 + off - (val or 0) * sc + 2, y1 + 32, x0 + off - (val or 0) * sc + 2,
                   lab_y - 12, col, op=.5, dash='2,3'))
        s.append(T(lx, lab_y, txt, mono=True, fill=ACCENT if col is ACCENT else MUTED, anchor=anchor))
        s.append(T(lx, lab_y + 20, sub, fill=SOFT, anchor=anchor))
        prev_end = lx + wmax

    # ---- 内置工具行
    inner = tl.get('builtinCmds') or []
    if tl.get('builtinCount'):
        y2 = 176
        s.append(T(0, y2 + 14, '%s 次内置工具' % fmt.num(tl['builtinCount']), weight=500))
        s.append(T(0, y2 + 34, fmt.secs(tl['builtinDur']), mono=True, fill=SOFT))
        cx = x0
        for i, c in enumerate(inner):
            w = max((c['dur'] or 0) * sc, 1.5)
            s.append(R(cx, y2, w, 30, MUTED if i % 2 == 0 else SOFT, op=.55 if i % 2 == 0 else .5))
            cx += w
        fd = _fnd(RU, 'fetch-detour')
        if fd:
            s.append(T(min(cx + 14, W - 32 - est_w(fd['title'] + fd['quant']) - 8), y2 + 20,
                       '%s：%s' % (fd['title'], fd['quant']), mono=True, fill=ACCENT))
        elif inner:
            c = inner[0]
            s.append(T(cx + 14, y2 + 20, '%s ×%d = %s' % (c['cmd'], c['n'], fmt.secs(c['dur'])),
                       mono=True, fill=MUTED))

    # ---- 底部事实条（有什么写什么）
    facts = []
    if stage and stage.get('prepareMean') is not None:
        facts.append('prepare 段：均值 %s · p90 %s · max %s'
                     % (fmt.secs(stage['prepareMean'], 2), fmt.secs(stage['prepareP90'], 2),
                        fmt.secs(stage['prepareMax'], 2)))
    if tl.get('approvalWait') is not None:
        facts.append('人工审批等待 %s = 墙钟 %s'
                     % (fmt.secs(tl['approvalWait'], 2), fmt.pf(tl['approvalWaitPctSpan'], 2)))
    line2 = []
    if tl.get('fails'):
        line2.append('失败 %d 次 / %s（失败率 %s）'
                     % (tl['fails'], fmt.secs(tl['failDur']),
                        fmt.pf(100.0 * tl['fails'] / tl['n'], 1) if tl['n'] else '—'))
    if claims:
        line2.append('%s 次 claim → %s 次 prepare → 真正执行 %s 个进程'
                     % (fmt.num(claims.get('claims')), fmt.num(claims.get('prepares')),
                        fmt.num(claims.get('executed'))))
    if tl.get('union') is not None:
        line2.append('去重后占用 %s（与模型时间重叠）' % fmt.secs(tl['union']))
    s.append(L(0, H - 72, W - 32, H - 72, RULE))
    if facts:
        s.append(T(0, H - 48, '　　'.join(facts), mono=True, fill=MUTED))
    if line2:
        s.append(T(0, H - 24, '　　'.join(line2), mono=True, fill=SOFT))

    svg = fig(SLUG['toolpipe'], W, H, '工具调用 %s 的管线分解' % fmt.secs(TOT, 0),
              '把 %d 次工具调用的端到端时间拆成调度审批准备、进程运行、结果回传三段，'
              '并单列 %s 次不落本地进程的内置工具。' % (tl['n'], fmt.num(tl.get('builtinCount') or 0)), s)
    return svg, {}


def _pp(v, nd=1):
    """百分点差值：+3.2 pp / −30.1 pp。"""
    if v is None:
        return '—'
    sign = '+' if v > 0 else ('−' if v < 0 else '')
    return '%s%s pp' % (sign, ('%.*f' % (nd, abs(v))))


def _short_work(wid):
    return (wid or '').split(':', 1)[-1]


# ============================================================ §07 token 结构
def chart_tokens(M, RU, doc):
    tk = M['tokens']
    mem = tk['byMember']
    n = max(1, len(mem))
    has_cache = M['_have']['cache'] and tk.get('cacheRead') is not None
    x0, bw = 120, 1200
    yA = 42
    yb = 176
    ry = yb + 22
    H = ry + n * 40 + 48
    s = []
    defs = HATCH('t-cache', SOFT, 5, 1.1, .5)

    TOT = tk['total'] or 0
    head = 'A · 本次运行 token 总量 %s' % fmt.num(TOT)
    if tk.get('ratio') is not None:
        head += '（输入 %s + 输出 %s = %s）' % (fmt.num(tk['input']), fmt.num(tk['output']),
                                            fmt.ratio(tk['input'], tk['output']))
    s.append(T(0, 22, head, mono=True, fill=MUTED))

    segs = []
    if has_cache:
        segs.append(('缓存命中输入 cacheRead', tk['cacheRead'], 'url(#t-cache)', RULE2, 1))
    segs.append(('全价输入 fresh' if has_cache else '输入', tk['fresh'] if has_cache else tk['input'],
                 INK, None, .84))
    segs.append(('输出', tk['output'], ACCENT, None, 1))
    cx, marks = x0, []
    for name, val, fl, col, op in segs:
        w = (val or 0) / TOT * bw if TOT else 0
        s.append(R(cx, yA, max(w, 2), 34, fl if str(fl).startswith('url') else col, op=op,
                   stroke=col if str(fl).startswith('url') else None, sw=.8))
        marks.append((cx, w, name, val))
        cx += w
    for sx, w, name, val in marks:
        if w > est_w('%s %s（100.0%%）' % (name, fmt.num(val))) + 16:
            s.append(T(sx + w / 2, yA + 22, '%s %s（%s）'
                       % (name, fmt.num(val), fmt.pf(100.0 * val / TOT, 1) if TOT else '—'),
                       mono=True, fill=INK if name.startswith('全价') else MUTED, anchor='middle'))
    # 输出段引出标注
    ox = x0 + (TOT - (tk['output'] or 0)) / TOT * bw if TOT else x0
    s.append(L(ox + 12, yA + 34, ox + 12, yA + 66, ACCENT, dash='2,3'))
    right = '输出 %s = %s' % (fmt.num(tk['output']), fmt.pf(tk['outputPctOfTotal'], 2))
    if tk.get('freshPctOfTotal') is not None:
        right += '　→　%s 的 token 花在「把上下文反复送进去」' % fmt.pf(100 - tk['outputPctOfTotal'], 0)
    s.append(T(W - 32, yA + 78, right, mono=True, fill=ACCENT, anchor='end'))
    if has_cache:
        s.append(T(x0, yA + 78, '等价全价输入 %s' % fmt.num(tk['fresh']), mono=True, fill=SOFT))

    # ---- 分成员
    s.append(T(0, yb, 'B · 分成员输入构成%s'
               % ('（斜纹 = 缓存命中，实心 = 全价重发）' if has_cache else '（实心 = 输入）'),
               mono=True, fill=MUTED))
    maxin = max((m['input'] or 0) for m in mem) or 1
    bx0, bsc = 268, 560.0 / maxin
    for i, m in enumerate(mem):
        y2 = ry + i * 40
        s.append(T(0, y2 + 16, m['label'], mono=True, weight=500))
        s.append(T(150, y2 + 16, '%d req' % (m.get('n') or 0), mono=True, fill=SOFT))
        if has_cache:
            s.append(R(bx0, y2 + 3, (m['cacheRead'] or 0) * bsc, 18, 'url(#t-cache)',
                       stroke=RULE2, sw=.8))
            s.append(R(bx0 + (m['cacheRead'] or 0) * bsc, y2 + 3, (m['fresh'] or 0) * bsc, 18,
                       INK, op=.84))
        else:
            s.append(R(bx0, y2 + 3, (m['input'] or 0) * bsc, 18, INK, op=.84))
        tx = bx0 + (m['input'] or 0) * bsc + 12
        s.append(T(tx, y2 + 17, fmt.num(m['input']), mono=True, weight=500))
        if has_cache:
            low = (m['hitPct'] or 0) < 30
            s.append(T(tx + 106, y2 + 17, '命中 %s' % fmt.pf(m['hitPct'], 1), mono=True,
                       fill=ACCENT if low else SOFT))
            s.append(T(tx + 214, y2 + 17, '全价 %s' % fmt.kfmt(m['fresh']), mono=True, fill=SOFT))
            s.append(T(tx + 324, y2 + 17, '输出 %s' % fmt.num(m['output']), mono=True, fill=SOFT))
        else:
            s.append(T(tx + 106, y2 + 17, '输出 %s' % fmt.num(m['output']), mono=True, fill=SOFT))
        if i < n - 1:
            s.append(L(0, y2 + 32, W - 32, y2 + 32, RULE))

    # ---- 底部两行事实
    yl = ry + n * 40 + 6
    s.append(L(0, yl - 14, W - 32, yl - 14, RULE))
    top = max(mem, key=lambda m: m.get('inputPct') or 0)
    line1 = '%s 占输入 %s（%d 次请求%s）' % (top['label'], fmt.pf(top.get('inputPct'), 1),
                                          top.get('n') or 0,
                                          '，命中 %s' % fmt.pf(top['hitPct'], 1) if has_cache else '')
    pl = ((M['cache'] or {}).get('plateau') or {}).get('panels') or []
    pan = next((p for p in pl if p['member'] == top['id']), None)
    if pan and pan.get('growth') and pan['growth'] >= 2:
        line1 += '：输入从 %s 涨到 %s，命中量停在 %s' % (
            fmt.kfmt(pan['series'][0][1], 1), fmt.kfmt(pan['maxInput'], 1), fmt.kfmt(pan['maxCr'], 1))
    s.append(T(0, yl + 6, line1, fill=MUTED))
    bymodel = tk.get('byModel') or []
    if bymodel:
        parts = []
        for bm in bymodel[:3]:
            sp = (bm['output'] / bm['dur']) if (bm.get('dur') and bm.get('output') is not None) else None
            parts.append('%s %d req / %s in%s / %s tok·s⁻¹'
                         % (bm['model'], bm['n'], fmt.num(bm['input']),
                            ' / 命中 %s' % fmt.pf(bm['hitPct'], 1) if has_cache else '',
                            ('%.1f' % sp) if sp else '—'))
        s.append(T(0, yl + 30, '分模型：' + '　　'.join(parts), mono=True, fill=SOFT))

    svg = fig(SLUG['tokens'], W, int(H), 'token 总量与分成员构成',
              '上半部是本次运行 %s token 的构成，分为%s与输出；下半部是 %d 名成员各自的输入构成%s。'
              % (fmt.num(TOT), '缓存命中输入、全价输入' if has_cache else '输入', len(mem),
                 '与命中率' if has_cache else ''), s, defs)
    return svg, {}


# ============================================================ §08a 命中率分层
def chart_hitrates(M, RU, doc):
    ca = M['cache']
    rows = [('全 run', ca['overallPct'], '', True)]
    for p in M['phases']:
        if p.get('input') and p.get('cacheRead') is not None:
            v = 100.0 * p['cacheRead'] / p['input']
            sub = '%d 次请求%s' % (p.get('nreq') or 0, '，零命中' if v < .05 else '')
            rows.append(('%s %s' % (p['index'], p['label']), v, sub, False))
    for bm in (ca.get('byModel') or []):
        rows.append((bm['model'], bm['hitPct'], '%d req' % bm['n'], True))

    hist = ((doc.get('meta') or {}).get('modelHistory')) or []
    x0, bw = 272, 828
    y0, row_h = 56, 36
    n = max(1, len(rows))
    H = y0 + n * row_h + 54
    s = []
    s.append(T(0, 22, 'cacheRead / input（input 已含命中部分）', mono=True, fill=SOFT))
    for p in range(0, 101, 20):
        gx = x0 + bw * p / 100.0
        s.append(L(gx, y0 - 12, gx, y0 + n * row_h - 12, GRID))
        s.append(T(gx, y0 + n * row_h + 8, '%d%%' % p, mono=True, fill=SOFT, anchor='middle'))

    for i, (lab, v, sub, strong) in enumerate(rows):
        y = y0 + i * row_h
        v = v or 0.0
        s.append(T(0, y + 15, lab, mono=True, weight=500 if strong else 400,
                   fill=INK if strong else MUTED))
        if sub:
            s.append(T(x0 + bw + 16, y + 15, sub, fill=SOFT))
        w = bw * v / 100.0
        zero = v < .05
        s.append(R(x0, y + 2, max(w, 2), 15, ACCENT if zero else INK,
                   op=1 if (zero or i == 0) else (.84 if strong else .62)))
        # 百分比标注：优先画在条外右侧；条太长（右侧要给 sub 让位）则画进条内右端
        pct = fmt.pf(v, 2 if i == 0 else 1)
        px_out = x0 + (10 if zero else max(w, 2) + 10)
        room = (x0 + bw + 4) if sub else (W - 32)
        room -= est_w(pct)
        if px_out <= room:
            s.append(T(px_out, y + 15, pct, mono=True, fill=ACCENT if zero else MUTED))
        elif w >= est_w(pct) + 20:
            s.append(T(x0 + w - 10, y + 15, pct, mono=True, anchor='end', fill=PAPER, op=.92))
        else:
            s.append(T(max(x0, room), y + 15, pct, mono=True, fill=ACCENT if zero else MUTED))
        prev = next((h for h in hist if h.get('model') == lab), None)
        if prev and prev.get('prevHitPct') is not None:
            hx = x0 + bw * prev['prevHitPct'] / 100.0
            s.append(L(hx, y - 2, hx, y + 21, MUTED, dash='2,2'))
            s.append(T(hx + 6, y - 4, '上一 run（%s）%s' % (prev.get('prevRun') or '?',
                                                            fmt.pf(prev['prevHitPct'], 1)),
                       mono=True, fill=MUTED))

    # 全 run 平均参考线
    if ca.get('overallPct') is not None:
        ax = x0 + bw * ca['overallPct'] / 100.0
        s.append(L(ax, y0 - 16, ax, y0 + n * row_h - 12, ACCENT, dash='4,3'))
        s.append(T(ax - 8, y0 - 22, '全 run %s' % fmt.pf(ca['overallPct'], 2),
                   mono=True, fill=ACCENT, anchor='end'))

    svg = fig(SLUG['hitrates'], W, int(H), '缓存命中率分层对照',
              '全 run、%d 个阶段与 %d 个模型各自的 cacheRead 占 input 比例，虚线为全 run 平均值。'
              % (len(M['phases']), len(ca.get('byModel') or [])), s)
    return svg, {}


# ============================================================ §08b 命中量平台期
def chart_plateau(M, RU, doc):
    pl = ((M['cache'] or {}).get('plateau')) or {}
    panels = (pl.get('panels') or [])[:2]
    if not panels:
        return '', {}
    reqs = doc.get('requests') or []
    np_ = len(panels)
    H, ly0, ly1 = 400, 96, 320
    geo = [(92, 872, 940)] if np_ == 1 else [(92, 872, 940), (1000, 1396, None)]
    s = []

    for idx, p in enumerate(panels):
        lx0, lx1, divider = geo[idx]
        ser = p['series']                       # [n, input, cr, crPct, attempt]
        npts = max(1, len(ser))
        ymax = ticks(0, p['maxInput'] or 1, 6)[-1] or 1
        PX = lambda i: lx0 + (i - 1) * (lx1 - lx0) / float(max(1, npts - 1))
        PY = lambda v: ly1 - (ly1 - ly0) * (v or 0) / float(ymax)

        # 同模型、命中量更高的成员做对照
        ol = None
        for bm in (M['cache'] or {}).get('byMember', []):
            if bm['id'] == p['member'] or not (bm.get('maxCr') or {}).get('cr'):
                continue
            if bm['maxCr']['cr'] > (p.get('maxCr') or 0):
                same = [r for r in reqs if r.get('member') == bm['id']
                        and r.get('model') == p.get('model') and r.get('cacheRead') is not None]
                if same and (ol is None or bm['maxCr']['cr'] > ol[1]):
                    ol = (sorted(same, key=lambda r: r['start']), bm['maxCr']['cr'], bm['label'])
        if divider:
            s.append(L(divider, 30, divider, ly1 + 30, RULE))

        works = {_short_work(r.get('work')) for r in reqs if r.get('member') == p['member']}
        s.append(T(lx0, 40, '%s · %s · %d 次请求（%s）'
                   % (p['label'], ' / '.join(sorted(w for w in works if w)[:2]) or '—',
                      p['n'], p.get('model') or '未知模型'), mono=True, weight=500))
        if ol:
            s.append(T(lx0, 64, '%s · %d 次请求（同一模型，命中量能长到 %s）'
                       % (ol[2], len(ol[0]), fmt.num(ol[1])), mono=True, fill=SOFT))
        else:
            s.append(T(lx0, 64, '%s · 命中率 %s → %s'
                       % (p.get('model') or '', fmt.pf(p.get('firstHitPct'), 0),
                          fmt.pf(p.get('lastHitPct'), 0)), mono=True, fill=SOFT))

        for v in ticks(0, ymax, 6):
            s.append(L(lx0, PY(v), lx1, PY(v), GRID))
            s.append(T(lx0 - 10, PY(v) + 5, fmt.kfmt(v, 1), mono=True, fill=SOFT, anchor='end'))

        # 平台区
        if p.get('plateau'):
            crs = [x[2] for x in (ser[1:] if len(ser) > 1 else ser) if x[2]]
            lo = min(crs) if crs else 0
            s.append(R(lx0, PY(p['maxCr']), lx1 - lx0, PY(lo) - PY(p['maxCr']), ACC8))
            s.append(L(lx0, PY(p['maxCr']), lx1, PY(p['maxCr']), ACC30, dash='4,3'))
            lab = '%s 的命中量封顶区 %s – %s' % (p['label'], fmt.kfmt(lo, 1), fmt.kfmt(p['maxCr'], 1))
            s.append(T(fit_x(lx1 - 6, lab, lx1, anchor='end'), PY(p['maxCr']) - 8, lab,
                       mono=True, fill=ACCENT, anchor='end'))

        st = max(1, int(math.ceil(npts / 14.0)))
        for i in range(1, npts + 1, st):
            s.append(L(PX(i), ly1, PX(i), ly1 + 4, RULE2))
            s.append(T(PX(i), ly1 + 22, '%d' % i, mono=True, fill=SOFT, anchor='middle'))

        pts_in = [(PX(x[0]), PY(x[1])) for x in ser]
        pts_cr = [(PX(x[0]), PY(x[2])) for x in ser]
        s.append(P(pts_in, stroke=SOFT, sw=1.4, dash='4,3', op=.85))
        s.append(P(pts_cr, stroke=INK, sw=1.8))
        for x, y in pts_in:
            s.append(C(x, y, 2.6, SOFT, op=.9))
        for i, (x, y) in enumerate(pts_cr):
            s.append(C(x, y, 3.4 if npts <= 8 else 3.0, INK))
            if npts <= 8:
                # 命中率为 0 的点落在轴线上，标注改画到点上方，避免压住横轴刻度
                ly_ = y + 24 if y + 24 <= ly1 + 8 else y - 12
                ptxt = '%s' % fmt.pf(ser[i][3], 0)
                # 首末点朝面板内侧靠，避免压到 Y 轴刻度或画出面板右缘
                if i == 0:
                    px_, panc = x + 10, 'start'
                elif i == npts - 1:
                    px_, panc = x - 10, 'end'
                else:
                    px_, panc = x, 'middle'
                s.append(T(px_, ly_, ptxt, mono=True, fill=MUTED, anchor=panc))
        if ol:
            on = len(ol[0])
            OX = lambda i: lx0 + (i - 1) * (lx1 - lx0) / float(max(1, on - 1))
            oline = [(OX(i + 1), PY(r['cacheRead'])) for i, r in enumerate(ol[0])]
            s.append(P(oline, stroke=MUTED, sw=1.6, dash='7,3'))
            for x, y in oline:
                s.append(C(x, y, 2.8, PAPER, stroke=MUTED, sw=1.4))
            j = max(range(on), key=lambda i: ol[0][i]['cacheRead'] or 0)
            best = ol[0][j]
            blab = '%s（%s）' % (fmt.num(best['cacheRead']),
                                 fmt.pf(100.0 * best['cacheRead'] / (best['input'] or 1), 0))
            s.append(T(fit_x(oline[j][0] + 8, blab, lx1), oline[j][1] - 8, blab,
                       mono=True, fill=MUTED))
        # 末点标注只画在最左侧的「明细面板」，避免与右侧面板的首请求标注重叠
        if idx == 0:
            s.append(T(fit_x(pts_in[-1][0] + 6, '输入 %s' % fmt.num(ser[-1][1]), lx1, anchor='end'),
                       pts_in[-1][1] - 10, '输入 %s' % fmt.num(ser[-1][1]),
                       mono=True, fill=SOFT, anchor='end'))
            s.append(T(fit_x(pts_cr[-1][0] + 6, '命中 %s（%s）' % (fmt.num(ser[-1][2]),
                                                                   fmt.pf(ser[-1][3], 0)), lx1,
                           anchor='end'), pts_cr[-1][1] + 22,
                       '命中 %s（%s）' % (fmt.num(ser[-1][2]), fmt.pf(ser[-1][3], 0)),
                       mono=True, fill=INK, anchor='end'))
        if ser[0][2] == 0 and _fnd(RU, 'model-switch'):
            lab = '首请求 %s in / 0 命中（换模型即失去前缀）' % fmt.num(ser[0][1])
            s.append(T(fit_x(lx1, lab, lx1, anchor='end'), pts_in[0][1] - 12, lab,
                       mono=True, fill=ACCENT, anchor='end'))

    s.append(T(geo[0][0], ly1 + 48, '横轴 = 该成员第 n 次请求　纵轴 = token', mono=True, fill=SOFT))
    lgx = geo[-1][0]
    s.append(L(lgx, ly1 + 42, lgx + 26, ly1 + 42, INK, sw=1.8))
    s.append(T(lgx + 34, ly1 + 48, 'cacheRead 命中量', fill=MUTED))
    s.append(L(lgx + 196, ly1 + 42, lgx + 222, ly1 + 42, SOFT, sw=1.4, dash='4,3'))
    s.append(T(lgx + 230, ly1 + 48, 'input 总输入', fill=MUTED))

    desc = '；'.join('%s 的 %d 次请求，输入最高 %s、命中量最高 %s%s'
                    % (p['label'], p['n'], fmt.kfmt(p['maxInput'], 1), fmt.kfmt(p['maxCr'], 1),
                       '（存在平台期）' if p.get('plateau') else '') for p in panels)
    svg = fig(SLUG['plateau'], W, H, '缓存命中量的平台期与对照', desc + '。', s)
    return svg, {}


# ============================================================ §09 历史对比
def chart_history(M, RU, doc):
    h = M['history']
    rows = h['rows']
    nr = max(2, len(rows))
    d = h.get('deltas') or {}
    W_, H = W, 384
    y0, y1 = 104, 312

    def has(f):
        return any(r.get(f) is not None for r in rows)

    panels = []
    if has('wall'):
        panels.append(('墙钟（s）', lambda r: r.get('wall'), 1, '%.0f', '%.1f', d.get('wall'), 's'))
    if has('hitRate'):
        panels.append(('缓存命中率（%）', lambda r: r.get('hitRate'), 1, '%.0f', '%.1f',
                       d.get('hitRate'), '%'))
    if has('freshInput'):
        panels.append(('全价输入（M token）', lambda r: (r['freshInput'] / 1e6)
                       if r.get('freshInput') is not None else None, 1e6, '%.1f', '%.2f',
                       d.get('freshInput'), 'M'))
    elif has('input'):
        panels.append(('输入（M token）', lambda r: (r['input'] / 1e6)
                       if r.get('input') is not None else None, 1e6, '%.1f', '%.2f',
                       d.get('input'), 'M'))
    if not panels:
        return '', {}

    p = len(panels)
    pw = (W - 32 - 60 - (p - 1) * 84) / float(p)
    s = [T(0, 26, '%d 次 run 顺序对比（任务不同，仅看趋势，不是改动前后的对照实验）' % nr,
           mono=True, fill=MUTED)]
    for pi, (title, get, _, tfmt, vfmt, dlt, unit) in enumerate(panels):
        px0 = 60 + pi * (pw + 84)
        px1 = px0 + pw
        raw = [get(r) for r in rows]
        vals = [v for v in raw if v is not None]
        mx = max(vals) if vals else 1
        tk_ = ticks(0, mx, 6)
        stp = (tk_[1] - tk_[0]) if len(tk_) > 1 else (mx or 1)
        while tk_[-1] < mx - 1e-9:            # 值轴必须覆盖最大值，否则点会被判为超刻度
            tk_.append(round(tk_[-1] + stp, 6))
        vmax = tk_[-1] or 1
        Y = lambda v: y1 - (y1 - y0) * (v - 0) / float(vmax)
        X = lambda i: px0 + i * pw / float(nr - 1)
        s.append(T(px0, 54, title, mono=True, weight=500))
        if dlt:
            if unit == '%':
                dtxt = '%s　%s → %s' % (_pp(dlt.get('abs')), fmt.pf(rows[-2].get('hitRate'), 1)
                                        if len(rows) > 1 else '—', fmt.pf(rows[-1].get('hitRate'), 1))
            elif unit == 's':
                dtxt = '%s　%s → %s' % (fmt.spf(dlt.get('pct'), 0),
                                        fmt.num(rows[-2].get('wall'), 1) if len(rows) > 1 else '—',
                                        fmt.num(rows[-1].get('wall'), 1))
            else:
                dtxt = '%s　%.2f → %.2f M' % (fmt.spf(dlt.get('pct'), 0),
                                              (rows[-2].get('freshInput') or 0) / 1e6
                                              if len(rows) > 1 else 0,
                                              (rows[-1].get('freshInput') or 0) / 1e6)
            s.append(T(fit_x(px1, dtxt, px1, anchor='end'), 78, dtxt, mono=True,
                       fill=ACCENT, anchor='end'))
        for v in tk_:
            s.append(L(px0, Y(v), px1, Y(v), GRID))
            s.append(T(px0 - 10, Y(v) + 5, tfmt % v, mono=True, fill=SOFT, anchor='end'))
        val = [x if (x is not None and 0 <= x <= vmax + 1e-9) else None for x in raw]
        for i, x in enumerate(raw):
            if val[i] is not None:
                continue
            if x is None:
                s.append(L(X(i), y0, X(i), y1, RULE, dash='3,3'))
                s.append(T(X(i) + 10, Y(vmax * .35), '未上报', mono=True, fill=SOFT))
            else:
                s.append(T(X(i), y0 - 14, '▲', fill=SOFT, anchor='middle'))
                s.append(T(X(i) + 14, y0 - 14, '%s 超刻度' % (vfmt % x), mono=True, fill=SOFT))
        seg = []
        for i, x in enumerate(val + [None]):
            if x is None:
                if len(seg) > 1:
                    s.append(P(seg, stroke=MUTED, sw=1.6, op=.85))
                seg = []
            else:
                seg.append((X(i), Y(x)))
        for i, x in enumerate(val):
            if x is None:
                continue
            hot = rows[i].get('current')
            s.append(C(X(i), Y(x), 5.5 if hot else 4.5, ACCENT if hot else INK,
                       stroke=PAPER if hot else None, sw=1.5 if hot else 1, op=1 if hot else .82))
            # 首末点的数值标注朝内侧靠，避免压到 Y 轴刻度或画出面板
            vtxt = vfmt % x
            if i == 0:
                vx, vanc = px0 + 10, 'start'
            elif i == nr - 1:
                vx, vanc = px1 - 10, 'end'
            else:
                vx, vanc = X(i), 'middle'
            s.append(T(vx, Y(x) - 14, vtxt, mono=True, fill=ACCENT if hot else MUTED,
                       anchor=vanc, weight=500 if hot else 400))
        for i, r in enumerate(rows):
            hot = r.get('current')
            # 端点标签必须收进面板内：中间锚定的文字左右各溢出半个字宽
            def _lx(txt, yy, fill, weight=400):
                w_ = est_w(txt, 16)
                x_ = min(max(X(i), px0 - 18 + w_ / 2), px1 + 18 - w_ / 2)
                s.append(T(x_, yy, txt, mono=True, fill=fill, anchor='middle', weight=weight))
            _lx(r['run'][:8], y1 + 26, ACCENT if hot else SOFT, 500 if hot else 400)
            if r.get('commit'):
                _lx(r['commit'], y1 + 46, SOFT)
        if pi > 0:
            s.append(L(px0 - 42, 40, px0 - 42, y1 + 52, RULE))
    s.append(L(0, H - 26, W - 32, H - 26, RULE))
    s.append(T(0, H - 6, 'run 名 / commit 见各面板下方；完整指标见下表。', mono=True, fill=SOFT))

    svg = fig(SLUG['history'], W_, H, '%d 次 run 的%s对比'
              % (nr, '、'.join(t for t, *_ in panels)),
              '按时间顺序画出 %s 各次运行的 %s，末次为本次 run。'
              % ('、'.join(r['run'][:8] for r in rows), '、'.join(t for t, *_ in panels)), s)
    return svg, {}


# ============================================================ 注册表
CHARTS = {
    'gantt': [('gantt', chart_gantt)],
    'phaseShares': [('phaseShares', chart_phase_shares)],
    'workBars': [('workBars', chart_work_bars)],
    'latency': [('latency', chart_latency)],
    'buckets': [('buckets', chart_buckets)],
    'toolpipe': [('toolpipe', chart_toolpipe)],
    'tokens': [('tokens', chart_tokens)],
    'cache': [('hitrates', chart_hitrates), ('plateau', chart_plateau)],
    'history': [('history', chart_history)],
}


# 图名 → M['availability'] 的键（hitrates 与 plateau 同属 §08，但各自独立降级）
AVAIL = {'gantt': 'gantt', 'phaseShares': 'phaseShares', 'workBars': 'workBars',
         'latency': 'latency', 'buckets': 'buckets', 'toolpipe': 'toolpipe',
         'tokens': 'tokens', 'hitrates': 'cache', 'plateau': 'plateau',
         'history': 'history'}


def render(section_key, M, RU, doc):
    """渲染某一节的所有图，返回 (html, facts)。无图的节返回 ('', {})。"""
    out, facts = [], {}
    av = M.get('availability') or {}
    for name, fn in CHARTS.get(section_key, []):
        if not av.get(AVAIL.get(name, name), True):
            continue                      # 数据缺项 → 该图整张不画，由页脚缺口清单声明
        svg, f = fn(M, RU, doc)
        if svg:
            out.append(svg)
            facts.update(f)
    return ''.join(out), facts
