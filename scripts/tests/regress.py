#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板回归测试：黄金样例 + 降级用例 + 负向用例，一条命令跑完。

    python3 scripts/tests/regress.py              # 浏览器回归
    python3 scripts/tests/regress.py --no-browser # 静态回归

覆盖：
  G  黄金样例（契约复现 / 指标数字 / 结构数字 / 图几何 / 校验正例）
  N  校验器负例（8 类注入错误必须被拦下）
  D  降级用例（小样本事件流 / 无缓存字段 / 无历史 / 单成员 / 文案覆盖）
  Q  产物门禁（qa_check）
"""
import copy
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in ('core', 'viz'):
    sys.path.insert(0, os.path.join(ROOT, p))

import metrics            # noqa: E402
import rules              # noqa: E402
import validate           # noqa: E402
import build              # noqa: E402
import qa_check           # noqa: E402

GOLD = os.path.join(ROOT, 'example', 'input.f37d00ed.json')
META = os.path.join(ROOT, 'example', 'meta.f37d00ed.json')
SCHEMA = os.path.join(ROOT, 'schema', 'run-analysis.schema.json')
FIXTURE = os.path.join(ROOT, 'example', 'fixture-events.jsonl')
TIMELINE = os.path.join(ROOT, 'example', 'timeline.f37d00ed.md')

PASS, FAIL = [], []


def ck(name, cond, got=None, want=None):
    (PASS if cond else FAIL).append(name)
    if not cond:
        print('  ✗ %s\n      got : %s\n      want: %s' % (name, got, want))
    return bool(cond)


def near(a, b, tol=0.005):
    return a is not None and abs(a - b) <= tol


def render_doc(doc, workdir, tag):
    """渲染一份契约，返回 (html_path, html, M, R, skipped_sections, report)。"""
    ip = os.path.join(workdir, tag + '.input.json')
    hp = os.path.join(workdir, tag + '.html')
    json.dump(doc, open(ip, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    rep = validate.validate(doc, schema_path=SCHEMA)
    html, M, R, skipped = build.render(doc, title=None)
    open(hp, 'w', encoding='utf-8').write(html)
    return hp, html, M, R, [s['section'] for s in (R.get('skipped') or [])], rep


# ─────────────────────────────────────────── G 黄金样例
def golden(workdir):
    print('\n[G] 黄金样例')
    doc = json.load(open(GOLD, encoding='utf-8'))
    M = metrics.compute(doc)
    R = rules.derive(doc, M)

    # G1 适配器 A 能从原始时间线复现契约
    if os.path.exists(TIMELINE):
        out = os.path.join(workdir, 'adapt.json')
        subprocess.run([sys.executable, os.path.join(ROOT, 'adapters', 'from_timeline_md.py'),
                        '--in', TIMELINE, '--meta', META, '--date', '2026-11-20',
                        '--tz', '+08:00', '--out', out], check=True,
                       stdout=subprocess.DEVNULL)
        a = json.load(open(out, encoding='utf-8'))
        a.get('meta', {}).pop('generatedAt', None)
        b = copy.deepcopy(doc)
        b.get('meta', {}).pop('generatedAt', None)
        ck('G1 适配器 A 复现黄金契约（逐字段）', a == b,
           got=[k for k in set(list(a) + list(b)) if a.get(k) != b.get(k)], want='[]')
    else:
        print('  - G1 跳过（找不到原始时间线 %s）' % TIMELINE)

    # G2 指标黄金数字
    g = [('span', M['run']['spanSeconds'], 544.450), ('requests', M['counts']['requests'], 83),
         ('tools', M['counts']['tools'], 72), ('works', M['counts']['works'], 11),
         ('members', M['counts']['members'], 6), ('phases', len(M['phases']), 4),
         ('history', len(M['history']['rows']), 4),
         ('input', M['tokens']['input'], 4252252), ('cacheRead', M['tokens']['cacheRead'], 1864448),
         ('output', M['tokens']['output'], 125847),
         ('hitPct', round(M['tokens']['hitPct'], 2), 43.85),
         ('ratio', round(M['tokens']['ratio'], 1), 33.8),
         ('modelSum', M['concurrency']['modelSum'], 826.3),
         ('modelUnion', M['concurrency']['modelUnion'], 523.8),
         ('speedup', M['concurrency']['speedup'], 1.58),
         ('busyPctSpan', M['concurrency']['busyPctSpan'], 99.81),
         ('criticalPath', M['concurrency']['criticalPath'], 544.2),
         ('lat.n', M['latency']['n'], 83), ('lat.median', M['latency']['median'], 2.90),
         ('lat.mean', round(M['latency']['mean'], 2), 9.96), ('lat.p90', M['latency']['p90'], 24.80),
         ('lat.p99', M['latency']['p99'], 156.40),
         ('tools.durSum', M['tools']['durSum'], 253.0), ('tools.fails', M['tools']['fails'], 6),
         ('tools.failDur', M['tools']['failDur'], 7.9),
         ('stage.prepare', M['tools']['stage']['prepare'], 127.0),
         ('stage.cliCount', M['tools']['stage']['cliCount'], 64),
         ('tools.cliCount', M['tools']['cliCount'], 64),
         ('coldStarts.n', M['cache']['coldStarts']['n'], 11),
         ('coldStarts.input', M['cache']['coldStarts']['input'], 461393),
         ('coldStarts.cacheRead', M['cache']['coldStarts']['cacheRead'], 25088)]
    bad = [(n, a, b) for n, a, b in g if a != b and not near(a, b, 0.005)]
    ck('G2 指标黄金数字（%d 项）' % len(g), not bad, got=bad, want='[]')
    walls = [round(p['wall'], 1) for p in M['phases']]
    ck('G2b 阶段墙钟', walls == [16.4, 213.8, 85.6, 228.4], got=walls)

    # G3 结构黄金数字
    st = [('findings', len(R['findings']), 23), ('options', len(R['options']), 9),
          ('waste', len(R['waste']), 7), ('caliber', len(R['caliber']), 9),
          ('gaps', len(R['gaps']), 8), ('sections', len(R['sections']), 12)]
    bad = [(n, a, b) for n, a, b in st if a != b]
    ck('G3 结构黄金数字', not bad, got=bad, want='[]')
    ck('G3b P1 唯一且为缓存类', R['options'][0]['rk'] == 'P1'
       and R['options'][0]['id'] == 'cache-prefix', got=R['options'][0]['id'])
    ck('G3c 存在 fail 级结论', any(f['severity'] == 'fail' for f in R['findings']))

    # G4 图几何
    hp, html, _, _, skipped, rep = render_doc(doc, workdir, 'gold')
    import re
    heights = re.findall(r'<svg viewBox="0 0 1440 (\d+)"', html)
    ck('G4 十张图 viewBox 高度', heights == ['452', '348', '540', '404', '362',
                                            '296', '486', '362', '400', '384'], got=heights)
    ck('G4b 无节被跳过', not skipped, got=skipped)
    ck('G4c 校验正例 0 错误 0 警告', rep['ok'] and not rep['warnings'], got=(rep['errors'][:2], rep['warnings'][:2]))
    return hp, html


# ─────────────────────────────────────────── N 校验器负例
def negatives():
    print('\n[N] 校验器负例（8 类注入错误必须被拦下）')
    base = json.load(open(GOLD, encoding='utf-8'))
    cases = {}

    d = copy.deepcopy(base); d['phases'][1]['start'] = 10.0; cases['阶段重叠'] = d
    d = copy.deepcopy(base); d['requests'][0]['cacheRead'] = d['requests'][0]['input'] + 1; cases['命中>输入'] = d
    d = copy.deepcopy(base); d['requests'][0]['member'] = 'ghost'; cases['幽灵成员'] = d
    d = copy.deepcopy(base); d['run']['spanSeconds'] = 500.0; cases['墙钟不符'] = d
    d = copy.deepcopy(base); d['history'][-1]['wall'] = 999.0; cases['历史行篡改'] = d
    d = copy.deepcopy(base); d['bogus'] = 1; cases['非法字段'] = d
    d = copy.deepcopy(base); d['works'][0]['start'] = -5.0; cases['负时间'] = d
    d = copy.deepcopy(base)
    for r in d['history']:
        r['current'] = False
    cases['无 current 行'] = d

    for name, doc in cases.items():
        rep = validate.validate(doc, schema_path=SCHEMA)
        ck('N %s → 报错' % name, not rep['ok'],
           got='0 错误', want='>=1 错误 (%s)' % ','.join(sorted({e['code'] for e in rep['errors']})[:3]))


# ─────────────────────────────────────────── D 降级用例
def degraded(workdir):
    print('\n[D] 降级用例')
    base = json.load(open(GOLD, encoding='utf-8'))
    outs = []

    # D1 小样本原始事件流（适配器 B）
    out = os.path.join(workdir, 'fixture.json')
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'adapters', 'from_web_events.py'),
                        '--in', FIXTURE, '--out', out], capture_output=True, text=True)
    ck('D1a 适配器 B 正常退出', r.returncode == 0, got=r.stderr[-300:])
    if r.returncode == 0:
        fd = json.load(open(out, encoding='utf-8'))
        hp, html, M, R, skipped, rep = render_doc(fd, workdir, 'd1')
        ck('D1b 契约校验 0 错误', rep['ok'], got=rep['errors'][:3])
        ck('D1c 小样本自动降级（§09 历史节跳过）', 'history' in skipped, got=skipped)
        ck('D1d 页脚声明全部缺口', all(g for g in R['gaps'])
           and any('历史 run 少于 2 条' in g for g in R['gaps'])
           and any('缺模型单价' in g for g in R['gaps']), got=R['gaps'])
        ck('D1e 平台期附图不可用时 §08 仍出图', 'cache' not in skipped
           and M['availability']['plateau'] is False)
        outs.append(('D1 小样本', hp))

    # D2 抹掉缓存字段 → §08 跳过
    d = copy.deepcopy(base)
    for q in d['requests']:
        q['cacheRead'] = None
    hp, html, M, R, skipped, rep = render_doc(d, workdir, 'd2')
    ck('D2a 无 cacheRead 时校验 0 错误', rep['ok'], got=rep['errors'][:3])
    ck('D2b §08 缓存节被跳过', 'cache' in skipped, got=skipped)
    ck('D2c 页脚声明缓存缺口', any('cacheRead' in g for g in R['gaps']), got=R['gaps'])
    ck('D2d 页面不出现命中率数字', '命中率' not in html or '43.85' not in html)
    outs.append(('D2 无缓存字段', hp))

    # D3 抹掉历史 → §09 跳过
    d = copy.deepcopy(base)
    d['history'] = []
    hp, html, M, R, skipped, rep = render_doc(d, workdir, 'd3')
    ck('D3a 无历史时校验 0 错误', rep['ok'], got=rep['errors'][:3])
    ck('D3b §09 历史节被跳过', 'history' in skipped, got=skipped)
    ck('D3c 页脚不重复声明同一缺口',
       len([g for g in R['gaps'] if '历史 run 少于 2 条' in g]) == 1, got=R['gaps'])
    outs.append(('D3 无历史', hp))

    # D4 单成员 run → 结论不得引用已移除的成员
    d = copy.deepcopy(base)
    cnt = {}
    for q in d['requests']:
        cnt[q.get('member')] = cnt.get(q.get('member'), 0) + 1
    keep = max(cnt, key=lambda k: cnt[k])
    gone = []
    for m in d['members']:
        if m['id'] != keep:
            gone += [m['id']] + ([m['label']] if m.get('label') else [])
    d['members'] = [m for m in d['members'] if m['id'] == keep]
    d['requests'] = [q for q in d['requests'] if q.get('member') == keep]
    d['tools'] = [t for t in d['tools'] if t.get('member') == keep]
    d['works'] = [w for w in d['works'] if w.get('member') == keep]
    # 单成员 run 必须整体自洽：清掉描述全队的 sidecar 聚合与历史
    d['history'] = []
    m = d.get('meta') or {}
    for k in ('toolStageTotals', 'toolClaimStats', 'wasteItems', 'wasteDetail', 'modelHistory'):
        m.pop(k, None)
    hp, html, M, R, skipped, rep = render_doc(d, workdir, 'd4')
    ck('D4a 单成员时校验 0 错误', rep['ok'], got=rep['errors'][:3])
    ck('D4b 标记为单成员 run', M['availability']['multiMember'] is False)
    blob = json.dumps([R['findings'], R['options']], ensure_ascii=False)
    hit = sorted({g for g in gone if g and g in blob})
    ck('D4c 规则化结论不引用已移除成员', not hit, got=hit)
    outs.append(('D4 单成员', hp))

    # D5 overrides.narrative 覆盖措辞（不改数字）
    d = copy.deepcopy(base)
    d.setdefault('overrides', {})['narrative'] = {'tokens': '（测试）本节措辞由人工覆盖。'}
    hp, html, M, R, skipped, rep = render_doc(d, workdir, 'd5')
    ck('D5a 覆盖文案已生效', '（测试）本节措辞由人工覆盖' in html)
    ck('D5b 页脚披露人工覆盖', any('overrides.narrative' in g for g in R['gaps']), got=R['gaps'])
    notes = R['sections']['tokens']['notes']
    ck('D5c 规则化结论保留、覆盖文案追加在末尾',
       len(notes) >= 4 and notes[-1].startswith('（测试）'), got=notes[-1][:40])
    ck('D5d 数字未被覆盖影响', format(M['tokens']['input'], ',') in html)
    outs.append(('D5 文案覆盖', hp))
    return outs


# ─────────────────────────────────────────── Q 产物门禁
def qa(gold_html, outs, use_browser):
    expected_mode = 'browser' if use_browser else 'static'
    print('\n[Q] 产物门禁 qa_check（%s）' % expected_mode)
    targets = [('黄金样例', gold_html)] + outs[:3]
    for name, path in targets:
        rep = qa_check.check(path, use_browser=use_browser)
        if rep['mode'] != expected_mode:
            ck('Q %s 自检模式' % name, False, got=rep['mode'], want=expected_mode)
            if use_browser:
                print('  浏览器回归需要可运行的 Playwright Chromium；静态回归请用 --no-browser。')
            return
        ck('Q %s 通过（svg=%s h=%s）' % (name, rep['svgCount'], rep['height']),
           not rep['fails'], got=rep['fails'])

    # 负例：把图例改回「负 text-indent 悬挂缩进」，符号会被画出容器 → 门禁必须拦下
    if use_browser:
        src = open(gold_html, encoding='utf-8').read()
        bad = src.replace('.marks li{break-inside:avoid;margin:0 0 9px;display:flex;gap:8px;',
                          '.marks li{break-inside:avoid;margin:0 0 9px;padding-left:34px;'
                          'text-indent:-34px;')
        bp = os.path.join(os.path.dirname(gold_html), 'qa-negative-glyph.html')
        open(bp, 'w', encoding='utf-8').write(bad)
        rep = qa_check.check(bp, use_browser=True)
        ck('Q 负例：符号未绘制能被门禁拦下',
           rep['mode'] == 'browser' and bool(rep['blankGlyphs']),
           got={'mode': rep['mode'], 'fails': rep['fails']})


def main():
    use_browser = '--no-browser' not in sys.argv
    workdir = tempfile.mkdtemp(prefix='ra-regress-')
    gold_html, _ = golden(workdir)
    negatives()
    outs = degraded(workdir)
    qa(gold_html, outs, use_browser)
    print('\n' + '=' * 60)
    print('通过 %d 项 / 失败 %d 项    （工作目录 %s）' % (len(PASS), len(FAIL), workdir))
    if FAIL:
        for f in FAIL:
            print('  ✗ %s' % f)
        return 1
    print('全部回归通过。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
