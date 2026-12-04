#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""格式化层：所有数字→文本的唯一出口。

规则：页面上出现的每一个数字都必须经过这里的函数，
禁止在模板字符串里手写数字格式，否则同一份数据会出现两种写法。
"""
from __future__ import annotations


def num(x, nd=0):
    """千分位整数/小数。None → '—'。"""
    if x is None:
        return '—'
    if isinstance(x, bool):
        return '是' if x else '否'
    if nd <= 0:
        return f'{round(x):,}'
    return f'{x:,.{nd}f}'


def kfmt(x, nd=2):
    """大数缩写：1234567 → '1.23 M'，45678 → '45.7 k'。"""
    if x is None:
        return '—'
    a = abs(x)
    if a >= 1e6:
        return f'{x / 1e6:.{nd}f} M'
    if a >= 1e4:
        return f'{x / 1e3:.1f} k'
    if a >= 1e3:
        return f'{x:,.0f}'
    return f'{x:,.0f}' if float(x).is_integer() else f'{x:.1f}'


def secs(x, nd=1):
    """秒 → '544.5 s'；>=120 s 时追加 'm:ss.d' 形式由 mmss 提供。"""
    return '—' if x is None else f'{x:,.{nd}f} s'


def mmss(x):
    """秒 → '9:04.4'。"""
    if x is None:
        return '—'
    m, s = divmod(x, 60)
    return f'{int(m)}:{s:04.1f}'


def pf(x, nd=1):
    """百分比（入参已是 0–100 的数）。"""
    return '—' if x is None else f'{x:.{nd}f}%'


def spf(x, nd=1):
    """带符号百分比，用于差值：+13.0% / −57.9%。"""
    if x is None:
        return '—'
    sign = '+' if x > 0 else ('−' if x < 0 else '')
    return f'{sign}{abs(x):.{nd}f}%'


def shortid(s, head=8, tail=4):
    """长 id 缩写：'b3e56d88-4d3e-…-02a5'。"""
    if not s:
        return '—'
    s = str(s)
    if len(s) <= head + tail + 2:
        return s
    return f'{s[:head]}-…{s[-tail:]}'


def clock(iso):
    """ISO8601 → 'HH:MM:SS.mmm'；解析失败返回原串。"""
    if not iso:
        return '—'
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(iso)).strftime('%H:%M:%S.') + \
            '%03d' % (datetime.fromisoformat(str(iso)).microsecond // 1000)
    except ValueError:
        return str(iso)


def daystamp(iso):
    """ISO8601 → '2026-11-20'。"""
    if not iso:
        return '—'
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(iso)).strftime('%Y-%m-%d')
    except ValueError:
        return str(iso)[:10]


def ratio(a, b):
    """'33.8 : 1'。"""
    if not a or not b:
        return '—'
    return f'{a / b:.1f} : 1'


def plural_zh(n, unit):
    return f'{num(n)} {unit}'
