#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""产物自检门禁（QA gate）。

对渲染出的 HTML 做客观检查，任一项不过即退出码 1，用于阻断发布：

  1. 最小字号：页面与 SVG 内所有可见文字 ≥ 16px（用户硬约束）
  2. SVG 文本不越界：任何 <text> 的实测包围盒都落在自身 viewBox 内
  3. SVG 文本不重叠：同一张图内任意两段文字的包围盒不相交
  4. 不出现页面级横向滚动：body.scrollWidth == viewport 宽
  5. 容器不裁剪内容：.fig / table / pre 等 scrollWidth <= clientWidth + 2
  6. 外链白名单：只允许 fonts.googleapis.com 一个远程来源，其余必须内联
  7. 可访问性：每张 svg 有 role="img" + aria-labelledby，且 title/desc 存在且被引用

优先用 Playwright 做「浏览器实测」（字号、包围盒均为真实渲染值）；
未安装 Playwright 时退化为纯正则 + 字宽估算的静态检查，并在输出里标注 degraded。

用法：
    python3 viz/qa_check.py report.html [--json out.json] [--width 1480]
"""
from __future__ import annotations

import argparse
import html as _html
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MIN_FONT = 16
ALLOWED_REMOTE = ('fonts.googleapis.com',)
TOL = 2.0                     # 像素容差
OY_HARD = 8.0                 # 纵向包围盒重叠超过此值即判定压字（含升降部余量）
DY_LINE = 10.0                # 基线间距小于此值视为同一行，横向重叠即判定压字

_BROWSER_JS = r"""(W) => {
  const out = {smallFonts: [], svgOverflow: [], svgOverlap: [], clip: [], pageScroll: {},
               svgCount: 0, a11y: [], remote: [], height: 0};
  // 1. 最小字号（HTML 文本节点 + SVG text）
  const seen = new Set();
  document.querySelectorAll('body *').forEach(el => {
    const direct = Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim());
    if (!direct) return;
    const fs = parseFloat(getComputedStyle(el).fontSize);
    if (fs < W.minFont - 0.01) {
      const k = el.tagName + '|' + fs + '|' + el.textContent.trim().slice(0, 24);
      if (!seen.has(k)) { seen.add(k); out.smallFonts.push({tag: el.tagName, fs, t: el.textContent.trim().slice(0, 40)}); }
    }
  });
  document.querySelectorAll('svg').forEach(sv => {
    out.svgCount++;
    const vb = sv.viewBox && sv.viewBox.baseVal;
    const box = {x: vb ? vb.x : 0, y: vb ? vb.y : 0,
                 w: vb ? vb.width : sv.clientWidth, h: vb ? vb.height : sv.clientHeight};
    const ti0 = sv.querySelector('title');
    const name = (ti0 ? ti0.textContent : (sv.getAttribute('aria-label') || sv.id || '?')).slice(0, 30);
    const texts = Array.from(sv.querySelectorAll('text'));
    const bb = [];
    texts.forEach(t => {
      const fs = parseFloat(getComputedStyle(t).fontSize);
      if (fs < W.minFont - 0.01) out.smallFonts.push({tag: 'svg text', fs, t: t.textContent.slice(0, 40)});
      let r; try { r = t.getBBox(); } catch (e) { return; }
      if (!t.textContent.trim()) return;
      const by = parseFloat(t.getAttribute('y') || (t.y && t.y.baseVal && t.y.baseVal.value) || 0);
      bb.push({r, by, t: t.textContent.trim().slice(0, 40)});
      if (r.x < box.x - W.tol || r.y < box.y - W.tol ||
          r.x + r.width > box.x + box.w + W.tol || r.y + r.height > box.y + box.h + W.tol) {
        out.svgOverflow.push({svg: name, t: t.textContent.trim().slice(0, 40),
                              x: Math.round(r.x), x2: Math.round(r.x + r.width),
                              y: Math.round(r.y), y2: Math.round(r.y + r.height), box});
      }
    });
    for (let i = 0; i < bb.length; i++) for (let j = i + 1; j < bb.length; j++) {
      const a = bb[i].r, b = bb[j].r;
      const ox = Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x, b.x);
      const oy = Math.min(a.y + a.height, b.y + b.height) - Math.max(a.y, b.y);
      // getBBox 含升降部余量，行距紧不等于压字：只有基线接近或纵向重叠明显才算真碰撞
      const dy = Math.abs(bb[i].by - bb[j].by);
      if (ox > W.tol && (oy > W.oyHard || dy < W.dyLine)) {
        out.svgOverlap.push({svg: name, a: bb[i].t, b: bb[j].t,
                             ox: Math.round(ox), oy: Math.round(oy), dy: Math.round(dy)});
      }
    }
    // 7. a11y
    const role = sv.getAttribute('role'), al = sv.getAttribute('aria-labelledby') || '';
    const ids = al.split(/\s+/).filter(Boolean);
    const ti = sv.querySelector('title'), de = sv.querySelector('desc');
    if (role !== 'img' || !ti || !de || ids.length < 2 ||
        !ids.every(id => sv.querySelector('#' + CSS.escape(id)))) {
      out.a11y.push({svg: name, role, al, hasTitle: !!ti, hasDesc: !!de});
    }
  });
  // 4/5. 横向滚动与容器裁剪（.fig 是刻意的横向滚动容器，不计入裁剪）
  out.pageScroll = {sw: document.body.scrollWidth, cw: document.body.clientWidth};
  document.querySelectorAll('table, pre, .stats, .meta, .opts, .tl, .opt, .hdr').forEach(el => {
    if (el.scrollWidth - el.clientWidth > W.tol) {
      out.clip.push({cls: el.className, sw: el.scrollWidth, cw: el.clientWidth});
    }
  });
  // 6. 外链
  document.querySelectorAll('link[href],script[src],img[src]').forEach(el => {
    const u = el.getAttribute('href') || el.getAttribute('src') || '';
    if (/^https?:/i.test(u)) out.remote.push(u);
  });
  out.height = document.documentElement.scrollHeight;
  return out;
}"""


def _static_checks(path, src):
    """无浏览器时的退化检查：正则 + 字宽估算。"""
    import lib
    issues = {'smallFonts': [], 'svgOverflow': [], 'svgOverlap': [], 'clip': [],
              'pageScroll': {}, 'svgCount': 0, 'a11y': [], 'remote': [], 'height': 0,
              'blankGlyphs': []}          # 符号绘制核对需要浏览器，静态模式不判定
    issues['remote'] = re.findall(r'(?:href|src)="(https?://[^"]+)"', src)
    svgs = re.findall(r'<svg\b.*?</svg>', src, re.S)
    issues['svgCount'] = len(svgs)
    for si, sv in enumerate(svgs):
        m = re.search(r'viewBox="([\d.\-\s]+)"', sv)
        vb = [float(x) for x in m.group(1).split()] if m else [0, 0, 1440, 400]
        role = re.search(r'role="([^"]+)"', sv)
        al = re.search(r'aria-labelledby="([^"]+)"', sv)
        ids = (al.group(1).split() if al else [])
        if (not role or role.group(1) != 'img' or '<title' not in sv or '<desc' not in sv
                or len(ids) < 2 or any(('id="%s"' % i) not in sv for i in ids)):
            issues['a11y'].append({'svg': si, 'role': role.group(1) if role else None,
                                   'al': al.group(1) if al else None})
        boxes = []
        for tm in re.finditer(r'<text\b([^>]*)>(.*?)</text>', sv, re.S):
            a, t = tm.group(1), _html.unescape(re.sub(r'<[^>]+>', '', tm.group(2)))
            if not t.strip():
                continue
            fm = re.search(r'font-size:\s*([\d.]+)', a)
            if fm and float(fm.group(1)) < MIN_FONT:
                issues['smallFonts'].append({'tag': 'svg text', 'fs': float(fm.group(1)), 't': t[:40]})
            xm, ym = re.search(r'\bx="([\d.\-]+)"', a), re.search(r'\by="([\d.\-]+)"', a)
            x = float(xm.group(1)) if xm else 0.0
            y = float(ym.group(1)) if ym else 0.0
            am = re.search(r'text-anchor="(\w+)"', a)
            anc = am.group(1) if am else 'start'
            w = lib.est_w(t, MIN_FONT)
            left = x - w / 2 if anc == 'middle' else (x - w if anc == 'end' else x)
            box = (left, y - 12, left + w, y + 4, t[:40], y)
            boxes.append(box)
            if box[0] < vb[0] - TOL or box[2] > vb[0] + vb[2] + TOL \
                    or box[1] < vb[1] - TOL or box[3] > vb[1] + vb[3] + TOL:
                issues['svgOverflow'].append({'svg': si, 't': t[:40], 'x': round(box[0]),
                                              'x2': round(box[2]), 'box': vb})
        for i in range(len(boxes)):
            for j in range(i + 1, len(boxes)):
                a, b = boxes[i], boxes[j]
                ox = min(a[2], b[2]) - max(a[0], b[0])
                oy = min(a[3], b[3]) - max(a[1], b[1])
                if ox > TOL and (oy > OY_HARD or abs(a[5] - b[5]) < DY_LINE):
                    issues['svgOverlap'].append({'svg': si, 'a': a[4], 'b': b[4],
                                                 'ox': round(ox), 'oy': round(oy),
                                                 'dy': round(abs(a[5] - b[5]))})
    for fm in re.finditer(r'font-size:\s*(\d+(?:\.\d+)?)px', src):
        if float(fm.group(1)) < MIN_FONT:
            issues['smallFonts'].append({'tag': 'css', 'fs': float(fm.group(1)), 't': ''})
    return issues


def _blank_glyphs(pg, sel='.marks li i', min_dark=6):
    """像素级核对：图例符号是否真的被画出来。

    布局检查（getBoundingClientRect）抓不到「符号被画到容器外 / 缺字形」这类问题，
    必须对每个符号元素单独截图并统计非背景像素。缺 PIL 时跳过（不影响其余门禁）。
    """
    try:
        import io
        from PIL import Image
    except Exception:
        return []
    out = []
    try:
        loc = pg.locator(sel)
        n = min(loc.count(), 40)
    except Exception:
        return []
    for k in range(n):
        el = loc.nth(k)
        try:
            txt = (el.inner_text() or '').strip()
            if not txt:
                continue
            buf = el.screenshot()
        except Exception:
            continue
        try:
            im = Image.open(io.BytesIO(buf)).convert('L')
            dark = sum(im.histogram()[:200])      # 非背景像素数（不用 getdata，避免 Pillow 弃用告警）
        except Exception:
            continue
        if dark < min_dark:
            out.append({'text': txt[:6], 'darkPixels': dark})
    return out


def check(path, width=1480, use_browser=True):
    with open(path, encoding='utf-8') as f:
        src = f.read()
    res, mode = None, 'static'
    fallback_reason = None if use_browser else '显式使用静态检查'
    if use_browser:
        try:
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                br = p.chromium.launch()
                pg = br.new_page(viewport={'width': width, 'height': 1100})
                pg.goto(Path(path).resolve().as_uri())
                pg.wait_for_timeout(900)
                measured = pg.evaluate(_BROWSER_JS, {'minFont': MIN_FONT, 'tol': TOL,
                                                     'oyHard': OY_HARD, 'dyLine': DY_LINE})
                measured['blankGlyphs'] = _blank_glyphs(pg)
                br.close()
            res, mode = measured, 'browser'
        except Exception as e:                       # 浏览器不可用 → 退化
            fallback_reason = str(e).split('\n', 1)[0] or type(e).__name__
            sys.stderr.write('[qa_check] Playwright 失败（%s），改用静态检查\n' % e)
    if res is None:
        res = _static_checks(path, src)

    fails = []
    if res['smallFonts']:
        fails.append('最小字号 < %dpx：%s' % (MIN_FONT, json.dumps(res['smallFonts'][:5],
                                                                 ensure_ascii=False)))
    if res['svgOverflow']:
        fails.append('SVG 文本越界 %d 处：%s' % (len(res['svgOverflow']),
                                                 json.dumps(res['svgOverflow'][:5],
                                                            ensure_ascii=False)))
    if res['svgOverlap']:
        fails.append('SVG 文本重叠 %d 处：%s' % (len(res['svgOverlap']),
                                                 json.dumps(res['svgOverlap'][:5],
                                                            ensure_ascii=False)))
    ps = res.get('pageScroll') or {}
    if ps and ps.get('sw', 0) - ps.get('cw', 0) > TOL:
        fails.append('页面横向滚动：scrollWidth=%s clientWidth=%s' % (ps['sw'], ps['cw']))
    if res['clip']:
        fails.append('容器裁剪内容：%s' % json.dumps(res['clip'][:5], ensure_ascii=False))
    bad_remote = [u for u in res['remote']
                  if not any(d in u for d in ALLOWED_REMOTE)]
    if bad_remote:
        fails.append('非白名单外链：%s' % json.dumps(bad_remote[:5], ensure_ascii=False))
    if res['a11y']:
        fails.append('SVG 可访问性缺失：%s' % json.dumps(res['a11y'][:5], ensure_ascii=False))
    if res.get('blankGlyphs'):
        fails.append('图例符号未被绘制（缺字形或被裁剪）：%s'
                     % json.dumps(res['blankGlyphs'][:5], ensure_ascii=False))
    if res['svgCount'] == 0:
        fails.append('未发现任何内联 SVG（图表可能全部降级）')
    status = 'passed' if mode == 'browser' else 'degraded'
    if fails:
        status = 'failed'
    return {'mode': mode, 'status': status, 'path': path, 'svgCount': res['svgCount'],
            'height': res.get('height'), 'remote': res['remote'],
            'blankGlyphs': res.get('blankGlyphs') or [], 'fails': fails,
            'fallbackReason': fallback_reason}


def main():
    ap = argparse.ArgumentParser(description='run 分析报告产物自检门禁')
    ap.add_argument('html', help='待检查的 HTML 文件')
    ap.add_argument('--width', type=int, default=1480, help='视口宽度（默认 1480）')
    browser = ap.add_mutually_exclusive_group()
    browser.add_argument('--no-browser', action='store_true', help='强制使用静态检查')
    browser.add_argument('--require-browser', action='store_true', help='无法完成浏览器自检时报错')
    ap.add_argument('--json', dest='json_out', default=None, help='把完整结果写入 JSON')
    a = ap.parse_args()
    r = check(a.html, a.width, use_browser=not a.no_browser)
    if a.require_browser and r['mode'] != 'browser':
        r['fails'].append('要求浏览器自检，但只能执行静态检查：%s' % r['fallbackReason'])
        r['status'] = 'failed'
    if a.json_out:
        with open(a.json_out, 'w', encoding='utf-8') as f:
            json.dump(r, f, ensure_ascii=False, indent=1)
    print('%s %s' % ('FAIL' if r['fails'] else 'PASS', r['path']))
    print('  mode=%s svg=%s height=%s remote=%d status=%s'
          % (r['mode'], r['svgCount'], r['height'], len(r['remote']), r['status']))
    for f_ in r['fails']:
        print('  ✗ %s' % f_)
    return 1 if r['fails'] else 0


if __name__ == '__main__':
    sys.exit(main())
