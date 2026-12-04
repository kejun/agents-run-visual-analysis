# -*- coding: utf-8 -*-
"""设计系统：CSS 令牌 + SVG 绘制基元（极简技术风）。

约定（详见 TEMPLATE.md 第二部分）：
- 所有字号 >= 16 px（含 SVG 内文字），T() 的默认 size 即下限；
- 每张图 viewBox 宽 1440，由 .fig 容器横向滚动，不做等比缩小；
- 单一强调色 ACCENT，每张图焦点 <= 2 处；
- 无阴影、圆角 <= 6 px、发丝线 1 px。

本文件不含任何业务数据，所有数字由 charts.py 从 metrics/rules 结果计算。
"""
import html as _h
import math

PAPER   = '#ffffff'
PANEL   = '#fafaf9'
INK     = '#1b1f2a'
MUTED   = '#4c5568'
SOFT    = '#69708a'
RULE    = 'rgba(27,31,42,.13)'
RULE2   = 'rgba(27,31,42,.28)'
GRID    = 'rgba(27,31,42,.07)'
ACCENT  = '#bf4520'
ACC8    = 'rgba(191,69,32,.08)'
ACC14   = 'rgba(191,69,32,.14)'
ACC30   = 'rgba(191,69,32,.30)'
MONO = "'Geist Mono',ui-monospace,'SFMono-Regular',Menlo,Consolas,monospace"
SANS = "'Geist','Noto Sans SC','PingFang SC','Microsoft YaHei',system-ui,sans-serif"


def esc(s):
    return _h.escape(str(s), quote=True)


def T(x, y, s, size=16, fill=INK, anchor='start', mono=False, weight=400, op=None):
    """一段 SVG 文本。字号恒 >= 16。"""
    fam = MONO if mono else SANS
    a = (' opacity="%g"' % op) if op is not None else ''
    return ('<text x="%g" y="%g" font-family="%s" font-size="%g" font-weight="%g" '
            'fill="%s" text-anchor="%s"%s>%s</text>'
            % (x, y, fam, size, weight, fill, anchor, a, esc(s)))


def R(x, y, w, h, fill=None, stroke=None, sw=1, rx=0, op=None, dash=None):
    a = ''
    if fill is not None:
        a += ' fill="%s"' % fill
    else:
        a += ' fill="none"'
    if stroke is not None:
        a += ' stroke="%s" stroke-width="%g"' % (stroke, sw)
    if op is not None:
        a += ' opacity="%g"' % op
    if dash:
        a += ' stroke-dasharray="%s"' % dash
    if rx:
        a += ' rx="%g"' % rx
    return '<rect x="%g" y="%g" width="%g" height="%g"%s/>' % (x, y, w, h, a)


def L(x1, y1, x2, y2, stroke=RULE, sw=1, dash=None, op=None):
    a = ' stroke="%s" stroke-width="%g"' % (stroke, sw)
    if dash:
        a += ' stroke-dasharray="%s"' % dash
    if op is not None:
        a += ' opacity="%g"' % op
    return '<line x1="%g" y1="%g" x2="%g" y2="%g"%s/>' % (x1, y1, x2, y2, a)


def P(pts, fill=None, stroke=None, sw=1, dash=None, op=None):
    d = 'M ' + ' L '.join('%g %g' % (x, y) for x, y in pts)
    a = ' fill="%s"' % (fill or 'none')
    if stroke:
        a += ' stroke="%s" stroke-width="%g"' % (stroke, sw)
    if dash:
        a += ' stroke-dasharray="%s"' % dash
    if op is not None:
        a += ' opacity="%g"' % op
    return '<path d="%s"%s/>' % (d, a)


def C(cx, cy, r, fill=INK, stroke=None, sw=1, op=None):
    a = ' fill="%s"' % fill
    if stroke:
        a += ' stroke="%s" stroke-width="%g"' % (stroke, sw)
    if op is not None:
        a += ' opacity="%g"' % op
    return '<circle cx="%g" cy="%g" r="%g"%s/>' % (cx, cy, r, a)


def HATCH(pid, color=SOFT, gap=5, w=1.1, op=.55):
    """斜纹填充（工具时间用）。"""
    return ('<pattern id="%s" width="%g" height="%g" patternTransform="rotate(45)" '
            'patternUnits="userSpaceOnUse"><line x1="0" y1="0" x2="0" y2="%g" stroke="%s" '
            'stroke-width="%g" opacity="%g"/></pattern>' % (pid, gap, gap, gap, color, w, op))


def svg_open(slug, w, h, title, desc):
    return ('<svg viewBox="0 0 %d %d" width="%d" height="%d" role="img" '
            'aria-labelledby="%s-title %s-desc" xmlns="http://www.w3.org/2000/svg">'
            '<title id="%s-title">%s</title><desc id="%s-desc">%s</desc>'
            % (w, h, w, h, slug, slug, slug, esc(title), slug, esc(desc)))


def svg_close():
    return '</svg>'


def num(v, dec=0):
    return ('%.*f' % (dec, v)).replace('.', '.') if dec else '{:,}'.format(int(round(v)))


def kfmt(v):
    """token 数缩写：1,344,481 -> 1.34 M / 65,850 -> 65.9 k"""
    if abs(v) >= 1e6:
        return '%.2f M' % (v / 1e6)
    if abs(v) >= 1e3:
        return '%.1f k' % (v / 1e3)
    return '%d' % v


def secs(v, dec=1):
    return ('%.' + str(dec) + 'f s') % v


CSS = """
:root{
  --paper:#ffffff; --panel:#fafaf9; --ink:#1b1f2a; --muted:#4c5568; --soft:#69708a;
  --rule:rgba(27,31,42,.13); --rule2:rgba(27,31,42,.28); --grid:rgba(27,31,42,.07);
  --accent:#bf4520; --accent-8:rgba(191,69,32,.08); --accent-14:rgba(191,69,32,.14);
  --accent-30:rgba(191,69,32,.30);
  --sans:'Geist','Noto Sans SC','PingFang SC','Microsoft YaHei',system-ui,sans-serif;
  --mono:'Geist Mono',ui-monospace,'SFMono-Regular',Menlo,Consolas,monospace;
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:var(--paper);color:var(--ink);font-family:var(--sans);
  font-size:16px;line-height:1.62;-webkit-font-smoothing:antialiased;text-wrap:pretty}
.wrap{max-width:1512px;margin:0 auto;padding:28px 24px 76px}
svg{display:block}
code,.m{font-family:var(--mono)}
code{font-size:16px;background:var(--panel);border:1px solid var(--rule);padding:1px 6px;border-radius:4px}

.hdr{border-top:2px solid var(--ink);padding-top:12px;display:flex;flex-wrap:wrap;
  align-items:baseline;gap:0 20px}
.hdr .id{font-family:var(--mono);font-size:17px;font-weight:500;letter-spacing:-.01em}
.hdr .id b{color:var(--accent);font-weight:500}
.hdr .ts{font-family:var(--mono);font-size:16px;color:var(--soft)}
.lede{font-size:16px;color:var(--muted);margin:10px 0 0;max-width:118ch}
.lede b{font-weight:500;color:var(--ink)}
.meta{display:flex;flex-wrap:wrap;gap:0 44px;border-bottom:1px solid var(--rule);
  padding:2px 0;margin-top:16px}
.meta div{padding:10px 0;font-size:16px}
.meta b{display:block;font-family:var(--mono);font-size:16px;font-weight:400;color:var(--soft);letter-spacing:.02em}
.meta span{font-family:var(--mono);font-size:16px;font-weight:500}
.stats{display:grid;grid-template-columns:repeat(var(--statcols,8),minmax(0,1fr));
  border-bottom:1px solid var(--rule);margin:0 0 4px}
.stat{padding:14px 16px 14px 0;border-right:1px solid var(--rule);min-width:0}
.stat:last-child{border-right:0}
.stat .n{font-family:var(--mono);font-size:23px;font-weight:500;letter-spacing:-.015em;
  line-height:1.2;font-variant-numeric:tabular-nums lining-nums}
.stat .k{font-size:16px;color:var(--soft);line-height:1.45}
.stat.focal .n{color:var(--accent)}

h2{font-size:20px;font-weight:600;letter-spacing:.005em;margin:46px 0 4px;
  display:flex;align-items:baseline;gap:12px}
h2 .ix{font-family:var(--mono);font-size:16px;color:var(--accent);font-weight:500}
h2 .tag{font-family:var(--mono);font-size:16px;font-weight:400;color:var(--soft);
  margin-left:auto;text-align:right;max-width:46%;line-height:1.5}
.sub{font-size:16px;color:var(--soft);margin:0 0 16px;max-width:120ch}
.sub b{color:var(--muted);font-weight:500}
.fig{overflow-x:auto;border:1px solid var(--rule);border-radius:6px;background:var(--paper);margin:0 0 10px}
.fig svg{min-width:1440px}
.note{border-left:2px solid var(--accent);padding:2px 0 2px 14px;font-size:16px;
  color:var(--muted);margin:14px 0 0;max-width:120ch}
.note.plain{border-left-color:var(--rule2)}
.note b{color:var(--ink);font-weight:500}
.note code{font-size:16px}

.marks{list-style:none;margin:12px 0 0;padding:0;columns:var(--markcols,2);column-gap:48px}
.marks li{break-inside:avoid;margin:0 0 9px;display:flex;gap:8px;
  font-size:16px;color:var(--muted)}
.marks li i{flex:0 0 26px;font-family:var(--mono);font-style:normal;color:var(--accent);
  display:inline-block;width:26px}
.marks li b{font-family:var(--mono);font-weight:500;color:var(--ink)}

table{width:100%;border-collapse:collapse;font-size:16px;margin:14px 0 4px}
th{text-align:left;font-weight:500;font-size:16px;color:var(--soft);
  border-bottom:1px solid var(--rule2);padding:9px 14px 9px 0;white-space:nowrap}
td{border-bottom:1px solid var(--rule);padding:10px 14px 10px 0;vertical-align:top}
tr:last-child td{border-bottom:0}
td.num,th.num{font-family:var(--mono);text-align:right;white-space:nowrap;padding-right:18px}
td.t,td.mono{font-family:var(--mono);white-space:nowrap}
tr.focal td:first-child{box-shadow:inset 2px 0 0 var(--accent);padding-left:10px}
td .pct{font-family:var(--mono);color:var(--soft)}

.tl{margin:16px 0 0;padding:0;list-style:none;position:relative}
.tl:before{content:"";position:absolute;left:196px;top:6px;bottom:6px;width:1px;background:var(--rule)}
.tl li{position:relative;padding:0 0 13px 234px;min-height:26px}
.tl li .at{position:absolute;left:0;top:1px;width:182px;text-align:right;white-space:nowrap;
  font-family:var(--mono);font-size:16px;color:var(--soft);font-variant-numeric:tabular-nums}
.tl li .dot{position:absolute;left:191px;top:8px;width:11px;height:11px;border-radius:50%;
  background:var(--paper);border:2px solid var(--rule2)}
.tl li.ok .dot{border-color:var(--muted)}
.tl li.start .dot{background:var(--ink);border-color:var(--ink)}
.tl li.warn .dot{background:var(--accent-14);border-color:var(--accent)}
.tl li.fail .dot{background:var(--accent);border-color:var(--accent)}
.tl li.end .dot{background:var(--accent);border-color:var(--accent)}
.tl li .ev{font-size:16px;color:var(--ink)}
.tl li.warn .ev,.tl li.fail .ev{color:var(--accent)}
.tl li .ev span{color:var(--soft)}
.tl li code{font-size:16px}

.opts{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:18px 22px;margin:16px 0 0}
.opt{border:1px solid var(--rule);border-radius:6px;padding:14px 16px 13px;background:var(--paper)}
.opt.p1{border-color:var(--accent);background:var(--accent-8)}
.opt .rh{display:flex;align-items:baseline;gap:10px}
.opt .rk{font-family:var(--mono);font-size:16px;color:var(--soft);font-weight:500}
.opt.p1 .rk{color:var(--accent)}
.opt .ti{font-size:17px;font-weight:500;letter-spacing:-.005em}
.opt .sv{margin-left:auto;font-family:var(--mono);font-size:16px;color:var(--muted);white-space:nowrap}
.opt.p1 .sv{color:var(--accent)}
.opt .ev{font-size:16px;color:var(--soft);margin:7px 0 0}
.opt .do{font-size:16px;color:var(--muted);margin:7px 0 0;padding-top:7px;border-top:1px solid var(--rule)}
.opt .do:before{content:"\\2192 ";font-family:var(--mono);color:var(--soft)}
.opt.p1 .do:before{color:var(--accent)}

.ft{margin-top:52px;border-top:1px solid var(--rule2);padding-top:14px;
  font-size:16px;color:var(--soft)}
.ft b{color:var(--muted);font-weight:500}
.ft ul{margin:8px 0 0;padding-left:20px}
.ft li{margin:0 0 6px}
.gap{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);gap:26px;margin:14px 0 0}
.gap h3{font-size:16px;font-weight:500;margin:0 0 6px;color:var(--muted);
  font-family:var(--mono);letter-spacing:.02em}
"""


def page(title, body):
    return ('<!DOCTYPE html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            '<title>%s</title>\n'
            '<link href="https://fonts.googleapis.com/css2?family=Geist:wght@400;500;600'
            '&family=Geist+Mono:wght@400;500&family=Noto+Sans+SC:wght@400;500;600'
            '&display=swap" rel="stylesheet">\n<style>%s</style>\n</head>\n<body>\n'
            '<div class="wrap">\n%s\n</div>\n</body>\n</html>\n' % (esc(title), CSS, body))


def section(ix, name, tag, sub, figs):
    return ('<h2><span class="ix">%s</span>%s<span class="tag">%s</span></h2>'
            '<p class="sub">%s</p>%s' % (ix, name, tag, sub, figs))


def fig(slug, w, h, title, desc, body_parts, defs=''):
    inner = ('<defs>%s</defs>' % defs) if defs else ''
    return ('<div class="fig">%s%s%s%s</div>'
            % (svg_open(slug, w, h, title, desc), inner, ''.join(body_parts), svg_close()))


# ---------------------------------------------------------------- 布局辅助
W = 1440          # 所有图的 viewBox 宽度（固定，容器横向滚动）
MIN_FONT = 16     # 字号下限，任何 T() 调用都不得低于此值


def nice_step(span, target=8):
    """给出一个「好看」的刻度步长：1/2/2.5/5 × 10^n。"""
    if span <= 0:
        return 1.0
    raw = span / float(target)
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 3, 5, 6, 10):
        if raw <= m * mag * 1.02:      # 2% 容差，让 544 s / 9 档落到 60 s 而不是 100 s
            return m * mag
    return 10 * mag


def ticks(vmin, vmax, target=8):
    """返回 [刻度值...]，覆盖 vmin..vmax，步长为 nice_step。"""
    st = nice_step(vmax - vmin, target)
    a = math.ceil(vmin / st - 1e-9) * st
    out, v = [], a
    while v <= vmax + 1e-9:
        out.append(round(v, 6))
        v += st
    if not out or out[-1] < vmax - st * .45:
        out.append(round(out[-1] + st, 6))
    return out


def tick_label(v):
    """刻度文本：整数不带小数，否则最多两位。"""
    if abs(v - round(v)) < 1e-9:
        return '{:,}'.format(int(round(v)))
    return ('%.2f' % v).rstrip('0').rstrip('.')


def stats(n):
    """统计块的栅格列数内联样式（n 个指标铺满一行）。"""
    return '<div class="stats" style="--statcols:%d">' % max(1, n)


def marks(items):
    """图例说明列表（marks）。item 可为 str 或 (glyph, text)。"""
    n = max(1, len(items))
    cols = 2 if n > 2 else 1
    li = []
    for it in items:
        g, t = it if isinstance(it, (tuple, list)) else ('', it)
        li.append('<li>%s%s</li>' % (('<i>%s</i>' % esc(g)) if g else '', t))
    return '<ul class="marks" style="--markcols:%d">%s</ul>' % (cols, ''.join(li))


def note(text, plain=False):
    return '<p class="note%s">%s</p>' % (' plain' if plain else '', text)


def table(headers, rows, focal=None):
    """headers: [(text, cls)]；rows: [[(text, cls)]]；focal: 需要打焦点条的行号集合。"""
    th = ''.join('<th class="%s">%s</th>' % (c, h) for h, c in headers)
    tr = []
    for i, row in enumerate(rows):
        cls = ' class="focal"' if (focal and i in focal) else ''
        td = ''.join('<td class="%s">%s</td>' % (c, v) for v, c in row)
        tr.append('<tr%s>%s</tr>' % (cls, td))
    return '<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>' % (th, ''.join(tr))


def b(s):
    """把 **加粗** 标记转成 <b>，其余原样（正文统一走这里）。"""
    out, parts = [], str(s).split('**')
    for i, p in enumerate(parts):
        out.append('<b>%s</b>' % p if i % 2 else p)
    return ''.join(out)


def code(s):
    return '<code>%s</code>' % esc(s)


_CJK = lambda ch: ord(ch) > 0x2e80


def est_w(text, size=16, mono=True):
    """估算一段文本的像素宽度（CJK 计 1.0 em，ASCII 计 0.62 em）。

    只用于「标注会不会溢出」的判断，不参与图形几何，因此允许 ±10% 误差。
    """
    w = 0.0
    for ch in str(text):
        w += size * (1.0 if _CJK(ch) else (0.62 if mono else 0.55))
    return w


def fit_x(x, text, xmax, size=16, pad=8, anchor='start'):
    """把标注起点收进 [pad, xmax] 区间，返回修正后的 x。"""
    w = est_w(text, size)
    if anchor == 'end':
        return max(pad + w, min(x, xmax))
    return max(pad, min(x, xmax - w))
