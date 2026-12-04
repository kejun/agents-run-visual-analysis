#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""装配器：契约 JSON → 单文件 HTML 报告。

职责边界
--------
- 只做「排版」：把 metrics(M) 的数字与 rules(R) 的文案按固定结构拼成 HTML。
- 不新增任何结论、不新增任何数字；页面上出现的每一句话都来自 R，
  每一个数字都来自 M（经由 charts.py 或 R 的文案）。
- 章节缺失时按 M['availability'] 自动跳过，并把跳过原因写进页脚缺口清单。

用法
----
    python3 viz/build.py --in example/input.f37d00ed.json --out /tmp/report.html
"""
from __future__ import annotations

import argparse
import html as _html
import json
import os
import re
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, 'core'))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lib                                              # noqa: E402
import charts                                           # noqa: E402
import metrics                                          # noqa: E402
import rules                                            # noqa: E402
import fmt                                              # noqa: E402

# 章节 → 可用性开关（M['availability'] 的键）；None 表示恒可渲染
SECTION_AVAIL = {
    'gantt': 'gantt', 'phaseShares': 'phaseShares', 'workBars': 'workBars',
    'latency': 'latency', 'buckets': 'buckets', 'toolpipe': 'toolpipe',
    'tokens': 'tokens', 'cache': 'cache', 'history': 'history',
    'timeline': 'events', 'waste': None, 'options': None,
}
# 时间线圆点样式（见 lib.CSS 的 .tl li.*）
KIND_CLASS = {'milestone': 'start', 'ok': 'ok', 'warn': 'warn', 'fail': 'fail',
              'risk': 'fail', 'start': 'start', 'end': 'end'}
GLYPHS = '■▨▢░◆●▲▽◇□▩'


# ---------------------------------------------------------------- 文本工具
def md(s):
    """行内标记 → HTML：先转义，再处理 `code` 与 **bold**。"""
    if s is None:
        return ''
    out = _html.escape(str(s), quote=False)
    out = re.sub(r'`([^`]+)`', r'<code>\1</code>', out)
    out = re.sub(r'\*\*([^*]+)\*\*', r'<b>\1</b>', out)
    return out


def fill(text, facts):
    """把 charts 回填的占位符（如 {pxsec}）替换成实测值。"""
    if not text:
        return text
    for k, v in (facts or {}).items():
        text = text.replace('{%s}' % k, str(v))
    return text


def split_mark(m):
    """'■实心墨条 说明…' → ('■', '<b>实心墨条</b> 说明…')。"""
    if m and m[0] in GLYPHS:
        rest = m[1:].strip()
        head, _, tail = rest.partition(' ')
        return m[0], ('<b>%s</b> %s' % (md(head), md(tail)) if tail else md(head))
    return '', md(m)


# ---------------------------------------------------------------- 各区块
def header_html(R):
    h = R['header']
    stats = ''.join('<div class="stat%s"><div class="n">%s</div><div class="k">%s</div></div>'
                    % (' focal' if st.get('focal') else '', md(st['n']), md(st['k']))
                    for st in h['stats'])
    meta = ''.join('<div><b>%s</b><span>%s</span></div>' % (md(k), md(v)) for k, v in h['meta'])
    return ('<div class="hdr"><div class="id">%s</div><div class="ts">%s</div></div>'
            '<p class="lede">%s</p><div class="meta">%s</div>%s%s</div>'
            % (md(h['idRow']), md(h['tsRow']), md(h['lede']), meta,
               lib.stats(len(h['stats'])), stats))


def timeline_html(M):
    ev = M.get('events') or []
    li = []
    for i, e in enumerate(ev):
        cls = KIND_CLASS.get(e.get('kind'), '')
        if e.get('kind') == 'milestone' and i == len(ev) - 1:
            cls = 'end'
        rel = fmt.secs(e['at']) if e.get('at') is not None else '—'
        detail = (' <span>%s</span>' % md(e['detail'])) if e.get('detail') else ''
        li.append('<li class="%s"><span class="at">%s <i>%s</i></span><span class="dot"></span>'
                  '<span class="ev">%s%s</span></li>'
                  % (cls, md(e.get('clock') or '—'), rel, md(e.get('text')), detail))
    return '<ul class="tl">%s</ul>' % ''.join(li)


def waste_html(R):
    rows = ''.join('<tr><td>%s</td><td>%s</td><td>%s</td></tr>'
                   % (md(w['label']), md(w['quant']), md(w.get('impact') or '—'))
                   for w in R['waste'])
    return ('<table><thead><tr><th style="width:26%%">浪费项</th>'
            '<th style="width:37%%">实测量</th><th>影响</th></tr></thead>'
            '<tbody>%s</tbody></table>' % rows)


def options_html(R):
    cards = []
    for o in R['options']:
        cards.append('<div class="opt%s"><div class="rh"><span class="rk">%s</span>'
                     '<span class="ti">%s</span><span class="sv">%s</span></div>'
                     '<p class="ev">%s</p><p class="do">%s</p></div>'
                     % (' p1' if o.get('p1') else '', md(o.get('rk')), md(o.get('ti')),
                        md(o.get('sv') or ''), md(o.get('ev') or ''), md(o.get('do') or '')))
    return '<div class="opts">%s</div>' % ''.join(cards)


def history_table(M):
    rows = (M.get('history') or {}).get('rows') or []
    if len(rows) < 2:
        return ''
    head = ('<tr><th>run</th><th>起始</th><th>commit</th><th class="num">墙钟 s</th>'
            '<th class="num">请求</th><th class="num">工具</th><th class="num">works</th>'
            '<th class="num">输入</th><th class="num">缓存命中</th><th class="num">命中率</th>'
            '<th class="num">全价输入</th><th class="num">输出</th></tr>')
    body, missing = [], []
    for r in rows:
        cr = (r['input'] - r['freshInput']) if (r.get('input') is not None
                                                and r.get('freshInput') is not None) else None
        if r.get('hitRate') is None:
            missing.append(r['run'][:8])
        cells = [('<td class="t">%s</td>' % md(r['run'][:8])),
                 ('<td class="t">%s</td>' % md(r.get('date') or '—')),
                 ('<td class="t">%s</td>' % md(r.get('commit') or '—'))]
        for v in (fmt.num(r.get('wall'), 1) if r.get('wall') is not None else '—',
                  fmt.num(r.get('requests')), fmt.num(r.get('tools')), fmt.num(r.get('works')),
                  fmt.num(r.get('input')), fmt.num(cr), fmt.pf(r.get('hitRate'), 1),
                  fmt.num(r.get('freshInput')), fmt.num(r.get('output'))):
            cells.append('<td class="num">%s</td>' % md(v))
        body.append('<tr%s>%s</tr>' % (' class="focal"' if r.get('current') else '',
                                       ''.join(cells)))
    note = ('<p class="sub" style="margin-top:8px">* %s 的供应商响应未上报缓存字段，'
            '命中率不可比。</p>' % '、'.join(missing)) if missing else ''
    return ('<table><thead>%s</thead><tbody>%s</tbody></table>%s'
            % (head, ''.join(body), note))


def footer_html(R, M):
    ctx = R['ctx']
    cal = ''.join('<li>%s</li>' % md(c) for c in R['caliber'])
    gaps = ''.join('<li>%s</li>' % md(g) for g in R['gaps'])
    src = '数据来源：%s' % md(ctx.get('source') or '原始日志')
    bits = []
    if ctx.get('parser'):
        bits.append('解析器 %s' % md(ctx['parser']))
    if ctx.get('rawEvents'):
        bits.append('原始事件 %s 条' % md(ctx['rawEvents']))
    if ctx.get('events'):
        bits.append('人可读事件 %s 条' % md(ctx['events']))
    ref = ((M.get('run') or {}).get('timelineRef')) or None
    if ref:
        bits.append('逐事件明细 %s' % md(ref))
    if bits:
        src += '（%s）' % '；'.join(bits)
    src += '。本页所有数字均由日志逐条重算，未使用任何推测值。'
    return ('<div class="ft"><div class="gap">'
            '<div><h3>口径与配对</h3><ul>%s</ul></div>'
            '<div><h3>缺口与风险</h3><ul>%s</ul></div></div>'
            '<p style="margin:22px 0 0">%s</p></div>' % (cal, gaps, src))


def section_html(key, sec, M, R, doc):
    """渲染一个章节；返回 (html, skipped_reason|None)。"""
    av = M.get('availability') or {}
    flag = SECTION_AVAIL.get(key)
    if flag and not av.get(flag, True):
        return '', '§%s %s' % (sec['ix'], sec['title'])
    if key == 'waste' and not R['waste']:
        return '', '§%s 无可量化浪费项（日志未提供可归因的浪费记录）' % sec['ix']
    if key == 'options' and not R['options']:
        return '', '§%s 无触发的建议（所有规则均未达阈值）' % sec['ix']
    if key == 'timeline' and not (M.get('events') or []):
        return '', '§%s 关键时点（无可用的事件时刻）' % sec['ix']

    figs, facts = charts.render(key, M, R, doc)
    parts = ['<h2><span class="ix">%s</span>%s<span class="tag">%s</span></h2>'
             % (sec['ix'], md(sec['title']), md(fill(sec.get('tag'), facts)))]
    if sec.get('sub'):
        parts.append('<p class="sub">%s</p>' % md(fill(sec['sub'], facts)))
    parts.append(figs)
    if key == 'history':
        parts.append(history_table(M))
    if key == 'timeline':
        parts.append(timeline_html(M))
    if key == 'waste':
        parts.append(waste_html(R))
    if key == 'options':
        parts.append(options_html(R))
    if sec.get('marks'):
        parts.append(lib.marks([split_mark(m) for m in sec['marks']]))
    notes = list(sec.get('notes') or [])
    for i, nt in enumerate(notes):
        parts.append(lib.note(md(fill(nt, facts)), plain=(i > 0)))
    return ''.join(parts), None


# ---------------------------------------------------------------- 主流程
def render(doc, title=None, *, diagnostic=False):
    M = metrics.compute(doc)
    R = rules.derive(doc, M)
    ctx = R['ctx']
    title = title or 'run %s · %s 运行分析（%s）' % (
        ctx.get('runId') or '?', ctx.get('runName') or 'agent', ctx.get('runTitle') or '')
    parts, local = [], []
    if diagnostic:
        parts.append('<p class="lede" role="status"><strong>校验未通过</strong>。此报告仅供排查。</p>')
    parts.append(header_html(R))
    for key in R['order']:
        sec = R['sections'].get(key)
        if not sec:
            continue
        h, why = section_html(key, sec, M, R, doc)
        if h:
            parts.append(h)
        elif why:
            local.append(why)
    # 降级清单：规则层已判定不可用的节（含原因）+ 渲染期才发现的空节
    skipped = ['§%s %s' % (s.get('ix') or '—', s['reason'])
               for s in (R.get('skipped') or [])] + local
    for why in local:                         # 渲染期跳过的章节同样必须在页脚声明
        line = '%s：因输入数据缺项自动降级，本页不输出该节' % why
        if line not in R['gaps']:
            R['gaps'].append(line)
    parts.append(footer_html(R, M))
    return lib.page(title, ''.join(parts)), M, R, skipped


def main():
    ap = argparse.ArgumentParser(description='把 run 分析契约 JSON 渲染成单文件 HTML 报告')
    ap.add_argument('--in', dest='inp', required=True, help='契约 JSON（schemaVersion 1.0）')
    ap.add_argument('--out', dest='out', required=True, help='输出 HTML 路径')
    ap.add_argument('--title', default=None, help='页面标题（默认由 run 信息生成）')
    ap.add_argument('--schema', default=None, help='JSON Schema 路径（默认 schema/run-analysis.schema.json）')
    ap.add_argument('--no-validate', action='store_true', help='跳过渲染前的契约校验（不建议）')
    ap.add_argument('--force', action='store_true', help='校验失败仍然渲染（仅用于排查）')
    ap.add_argument('--diagnostic', action='store_true', help=argparse.SUPPRESS)
    ap.add_argument('--quiet', action='store_true')
    a = ap.parse_args()

    with open(a.inp, encoding='utf-8') as f:
        doc = json.load(f)

    diagnostic = a.diagnostic
    if not a.no_validate:                      # 校验不过 → 不出图
        import validate
        vr = validate.validate(doc, a.schema or validate._SCHEMA)
        if vr['errors'] and not a.force:
            sys.stderr.write('契约校验未通过（%d 个 error），已拒绝渲染。加 --force 可强行出图。\n'
                             % len(vr['errors']))
            for e in vr['errors'][:20]:
                sys.stderr.write('  [E] %-16s %s\n' % (e['code'], e['msg']))
            return 2
        diagnostic = diagnostic or not vr['ok']
        if not a.quiet:
            print('契约校验：%s（error %d · warning %d）'
                  % ('PASS' if vr['ok'] else 'FAIL(--force)', len(vr['errors']),
                     len(vr['warnings'])))
            for w in vr['warnings']:
                print('  [W] %-16s %s' % (w['code'], w['msg']))

    html_text, M, R, skipped = render(doc, a.title, diagnostic=diagnostic)
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
    with open(a.out, 'w', encoding='utf-8') as f:
        f.write(html_text)
    if not a.quiet:
        print('written %s（%.1f KB）' % (a.out, len(html_text.encode('utf-8')) / 1024.0))
        print('  章节 %d 个：%s' % (len(R['order']) - len(skipped),
                                    ' '.join(s['ix'] for k, s in R['sections'].items()
                                             if k in R['order'])))
        print('  结论 %d 条 · 建议 %d 条（P1 %s）· 浪费项 %d 条'
              % (len(R['findings']), len(R['options']),
                 (R['options'][0]['ti'] if R['options'] else '—'), len(R['waste'])))
        if skipped:
            print('  降级跳过：%s' % '；'.join(skipped))
        gaps = (M.get('availability') or {}).get('gaps') or []
        if gaps:
            print('  数据缺口：%s' % '；'.join(g['reason'] for g in gaps))
    return 0


if __name__ == '__main__':
    sys.exit(main())
