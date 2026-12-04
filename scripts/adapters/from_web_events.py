#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""适配器 B：原始事件流（web_events / agent-replay JSONL）→ run-analysis 契约 JSON v1.0

与适配器 A 的区别：A 吃「已整理成 197 行人可读事件」的 markdown 表，
B 吃「未整理的原始事件」（如 team.sqlite → web_events 的 1361 条），
因此 B 能还原 A 拿不到的三段工具耗时（prepare / run / result）、
审批等待、claim 重放次数。

输入：JSONL（每行一个事件对象）或 JSON 数组文件。
事件名与字段名因版本而异，全部通过下方 EVENT_MAP / FIELD_MAP 做候选匹配，
可用 --map map.json 覆盖；匹配不到的事件计入 meta.derived.ignoredEvents 并在页脚声明。

Unix 时间戳和完整 ISO 时间可混用。无时区的 ISO 时间按 --tz 解释。
同一天内的 HH:MM:SS[.mmm] 可用于计算相对秒，可用 --date 补足日期，
不能与绝对时间混用。

配对规则：优先用关联 id（toolCallId / opId / requestId）；没有关联 id 时
按 (成员, 类型) FIFO 配对。配对不上的开始/结束事件计入 unpaired 并声明缺口，
绝不猜测时长。

用法：
    python3 from_web_events.py --in events.jsonl --out input.json \
        [--map map.json] [--date 2026-11-20] [--tz +08:00] [--run-id f37d00ed]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, OrderedDict, defaultdict
from datetime import datetime, timedelta, timezone

if __package__:
    from . import from_timeline_md as timeline
else:
    import from_timeline_md as timeline

SCHEMA_VERSION = '1.0'
PARSER_ID = 'from_web_events@1.0'

EVENT_MAP = {
    'work.start': ['work.started', 'work.start', 'workStarted'],
    'work.end': ['work.result', 'work.finished', 'work.completed', 'workResult'],
    'model.start': ['model.transport', 'model.request', 'llm.request', 'llm.transport'],
    'model.end': ['model.usage', 'model.response', 'llm.response', 'llm.usage'],
    'tool.start': ['tool-start', 'tool.start', 'toolStart'],
    'tool.proc.start': ['processStarted', 'process.started', 'tool.processStarted'],
    'tool.proc.end': ['processFinished', 'process.finished', 'tool.processFinished'],
    'tool.end': ['tool-result', 'tool.result', 'toolResult'],
    'approval.required': ['local.approvalRequired', 'approval.required'],
    'approval.decision': ['local.approvalDecision', 'approval.decision', 'local.approvalApproved'],
    'claim': ['local.claimed', 'work.claimed'],
    'prepare': ['local.prepare', 'tool.prepare'],
    'delivery.submitted': ['delivery.submitted'],
    'delivery.published': ['delivery.published'],
    'delivery.checked': ['delivery.checked'],
    'run.start': ['run.started', 'task.started'],
    'run.end': ['run.finished', 'task.finished', 'run.completed'],
}

FIELD_MAP = {
    'ts': ['ts', 'timestamp', 'at', 'time', 'createdAt', 'created_at', 'occurredAt'],
    'type': ['type', 'event', 'kind', 'name', 'eventType'],
    'payload': ['payload', 'data', 'props', 'body', 'detail', 'fields'],
    'member': ['member', 'agent', 'actor', 'role', 'memberId', 'agentId'],
    'work': ['workId', 'work', 'itemId', 'workItemId'],
    'corr': ['toolCallId', 'opId', 'correlationId', 'requestId', 'callId'],
    'model': ['model', 'modelName', 'modelId'],
    'provider': ['provider', 'baseUrl', 'endpoint', 'host'],
    'input': ['input', 'inputTokens', 'promptTokens', 'in'],
    'cacheRead': ['cacheRead', 'cache_read', 'cachedTokens', 'cacheReadTokens',
                  'promptCacheHitTokens', 'cr'],
    'output': ['output', 'outputTokens', 'completionTokens', 'out'],
    'tool': ['tool', 'toolName', 'name'],
    'cmd': ['cmd', 'command', 'argv', 'args', 'input', 'url'],
    'ok': ['ok', 'success', 'isError', 'exitCode', 'status', 'code'],
    'workKind': ['kind', 'workKind', 'type'],
    'attempt': ['attempt', 'attemptLabel', 'label'],
}


def load_map(path):
    if not path:
        return EVENT_MAP, FIELD_MAP
    m = json.load(open(path, encoding='utf-8'))
    ev = {**EVENT_MAP, **(m.get('events') or {})}
    fl = {**FIELD_MAP, **(m.get('fields') or {})}
    return ev, fl


def read_events(path):
    txt = open(path, encoding='utf-8').read().strip()
    if txt.startswith('['):
        return json.loads(txt)
    out = []
    for line in txt.split('\n'):
        line = line.strip()
        if not line:
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            print('warn: 跳过无法解析的行：%s' % line[:80], file=sys.stderr)
    return out


def pick(obj, keys, default=None):
    """按候选名在对象及其 payload 里找第一个非 None 值。"""
    for k in keys:
        if k in obj and obj[k] is not None:
            return obj[k]
    pay = obj.get('payload') if isinstance(obj.get('payload'), dict) else None
    if pay:
        for k in keys:
            if k in pay and pay[k] is not None:
                return pay[k]
    for pk in FIELD_MAP['payload']:
        sub = obj.get(pk)
        if isinstance(sub, dict):
            for k in keys:
                if k in sub and sub[k] is not None:
                    return sub[k]
    return default


def parse_ts(value, tz='+08:00'):
    """返回带时区的绝对时间，或日内墙钟秒数。"""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    if isinstance(value, str):
        value = value.strip()
        clock = timeline.parse_clock(value)
        if clock is not None:
            return clock
    try:
        epoch = float(value)
    except (ValueError, OverflowError):
        if not isinstance(value, str) or not re.search(r'[Tt ]\d{2}:?\d{2}', value):
            return None
        iso = value[:-1] + '+00:00' if value.endswith('Z') else value
        try:
            stamp = datetime.fromisoformat(iso)
        except ValueError:
            return None
        if stamp.tzinfo is None:
            return stamp.replace(tzinfo=timeline.parse_utc_offset(tz))
        return stamp
    try:
        seconds = epoch / 1000.0 if abs(epoch) > 1e11 else epoch
        return datetime.fromtimestamp(seconds, timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def as_bool_ok(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    s = str(v).lower()
    if s in ('true', 'ok', 'success', 'succeeded', '0'):
        return True
    if s in ('false', 'error', 'failed', 'failure'):
        return False
    if s.isdigit():
        return int(s) == 0
    return None


def classify_role(ev, fmap):
    t = str(pick(ev, fmap['type']) or '')
    return t, t.lower()


def build(path, evmap, fmap, date=None, tz='+08:00', run_id=None):
    raw = read_events(path)
    if not raw:
        raise SystemExit('%s 中没有可解析的事件' % path)

    # 事件名 → 角色
    role_of = {}
    for role, names in evmap.items():
        for n in names:
            role_of[n.lower()] = role

    norm, ignored = [], Counter()
    clock_count = 0
    for i, ev in enumerate(raw):
        tname, tlow = classify_role(ev, fmap)
        role = role_of.get(tlow)
        if role is None:
            # 允许后缀匹配，如 model.usage.final
            for k, v in role_of.items():
                if tlow.startswith(k):
                    role = v
                    break
        try:
            stamp = parse_ts(pick(ev, fmap['ts']), tz)
        except ValueError as e:
            raise SystemExit(str(e)) from e
        if stamp is None:
            ignored['no-timestamp'] += 1
            continue
        if role is None:
            ignored[tname or 'unknown'] += 1
            continue
        instant = stamp if isinstance(stamp, datetime) else None
        clock_count += instant is None
        norm.append(dict(i=i, role=role, ts=instant.timestamp() if instant else stamp,
                         instant=instant, name=tname,
                         member=pick(ev, fmap['member']),
                         work=pick(ev, fmap['work']),
                         corr=pick(ev, fmap['corr']),
                         ev=ev))
    if not norm:
        raise SystemExit('没有匹配 EVENT_MAP 且带有效时间戳的事件；请检查时间戳或用 --map 提供字段映射')
    if 0 < clock_count < len(norm):
        raise SystemExit('事件流混用了绝对时间戳与日内墙钟 HH:MM:SS，无法可靠确定先后；请统一时间格式')
    norm.sort(key=lambda x: (x['ts'], x['i']))
    t0 = norm[0]['ts']
    for n in norm:
        n['t'] = round(n['ts'] - t0, 3)

    def payload(n):
        return n['ev']

    def num(n, key):
        v = pick(payload(n), fmap[key])
        try:
            return int(v) if v is not None and not isinstance(v, bool) else None
        except (TypeError, ValueError):
            return None

    # ---------- 配对工具：优先关联 id，否则 (member, role) FIFO
    open_idx = defaultdict(list)
    pairs = defaultdict(list)          # end_role -> [(start_norm, end_norm)]
    # 中间事件（processStarted）不能消耗 tool.start，因为 tool-result 还要用它配对
    NON_CONSUMING = {'tool.proc.start'}
    PAIR = {'model.end': 'model.start', 'tool.end': 'tool.start',
            'work.end': 'work.start', 'tool.proc.start': 'tool.start',
            'tool.proc.end': 'tool.proc.start', 'approval.decision': 'approval.required'}
    for n in norm:
        r = n['role']
        if r in PAIR:
            want = PAIR[r]
            key = (n['corr'], want) if n['corr'] else (n['member'], want)
            cand = [x for x in open_idx[key] if x is not None]
            if cand:
                st = cand[0]
                if r not in NON_CONSUMING:
                    open_idx[key].remove(st)
                pairs[r].append((st, n))
            else:
                pairs[r].append((None, n))
        if r in ('model.start', 'tool.start', 'work.start', 'tool.proc.start',
                 'approval.required'):
            key = (n['corr'], r) if n['corr'] else (n['member'], r)
            open_idx[key].append(n)

    unpaired = {k: sum(1 for st, _ in v if st is None) for k, v in pairs.items()}

    # ---------- requests
    requests = []
    for k, (st, en) in enumerate(pairs.get('model.end', []), 1):
        src = en
        dur = round(en['t'] - st['t'], 3) if st else None
        requests.append(dict(
            seq=(st or en)['i'] + 1, member=src['member'], work=src['work'],
            attempt=pick(payload(src), fmap['attempt']),
            model=pick(payload(src), fmap['model']) or (pick(payload(st), fmap['model']) if st else None),
            provider=pick(payload(src), fmap['provider']),
            start=(st['t'] if st else (round(en['t'] - (dur or 0), 3))),
            end=en['t'], dur=dur,
            input=num(src, 'input'), cacheRead=num(src, 'cacheRead'), output=num(src, 'output'),
            coldStart=None, ok=as_bool_ok(pick(payload(src), fmap['ok'])), note=None))
    att = Counter()
    for r in sorted(requests, key=lambda x: x['start']):
        att[r['member']] += 1
        r['attempt'] = r['attempt'] or 'model:%d' % att[r['member']]
        r['coldStart'] = r['attempt'].startswith('__') or att[r['member']] == 1

    # ---------- tools（三段拆分）
    proc_start = {}
    for st, en in pairs.get('tool.proc.start', []):
        if st:
            proc_start[id(st)] = en
    proc_end = {}
    for st, en in pairs.get('tool.proc.end', []):
        if st:
            proc_end[id(st)] = en
    claims = Counter()
    prepares = Counter()
    for n in norm:
        if n['role'] == 'claim':
            claims[(n['member'], n['work'])] += 1
        elif n['role'] == 'prepare':
            prepares[(n['member'], n['work'])] += 1
    tools = []
    for k, (st, en) in enumerate(pairs.get('tool.end', []), 1):
        src = en
        dur = round(en['t'] - st['t'], 3) if st else None
        ps = proc_start.get(id(st)) if st else None
        pe = proc_end.get(id(ps)) if ps else None
        stage = None
        if st and ps and pe:
            stage = dict(prepare=round(ps['t'] - st['t'], 3),
                         run=round(pe['t'] - ps['t'], 3),
                         result=round(en['t'] - pe['t'], 3))
        cmd = pick(payload(st or en), fmap['cmd'])
        cmd = (' '.join(map(str, cmd)) if isinstance(cmd, (list, tuple)) else
               (json.dumps(cmd, ensure_ascii=False) if isinstance(cmd, dict) else cmd))
        tool = pick(payload(st or en), fmap['tool'])
        is_cli = bool(ps or pe)
        tools.append(dict(
            seq=(st or en)['i'] + 1, member=src['member'], work=src['work'],
            kind=('cli' if is_cli else 'builtin'), tool=tool,
            cmd=(str(cmd)[:200] if cmd is not None else None), target=None,
            start=(st['t'] if st else round(en['t'] - (dur or 0), 3)), end=en['t'], dur=dur,
            stage=stage, claims=None, prepares=None, approvalWait=None,
            ok=as_bool_ok(pick(payload(src), fmap['ok'])), note=None))

    # ---------- 审批等待
    wait_total, wait_n = 0.0, 0
    for st, en in pairs.get('approval.decision', []):
        if st:
            wait_total += en['t'] - st['t']
            wait_n += 1

    # ---------- works
    works_map = OrderedDict()
    for st, en in pairs.get('work.end', []):
        src = st or en
        wid = src['work'] or 'work:%d' % len(works_map)
        w = works_map.setdefault(wid, dict(id=wid, member=src['member']))
        w['start'] = st['t'] if st else w.get('start')
        w['end'] = en['t']
        w['kind'] = pick(payload(src), fmap['workKind']) or w.get('kind')
        w['accepted'] = as_bool_ok(pick(payload(en), fmap['ok']))
    for st in [s for s, _ in pairs.get('work.end', []) if s]:
        pass
    # 只有 start 没有 end 的 work
    for key, lst in open_idx.items():
        if key[1] == 'work.start':
            for st in lst:
                wid = st['work'] or 'work:%d' % len(works_map)
                works_map.setdefault(wid, dict(id=wid, member=st['member'], start=st['t'],
                                               kind=pick(payload(st), fmap['workKind'])))
    works = []
    for wid, w in works_map.items():
        works.append(dict(id=wid, shortId=wid.split(':', 1)[1] if ':' in wid else wid,
                          label=None, kind=w.get('kind'), member=w.get('member'),
                          phase=None, start=w.get('start'), end=w.get('end'),
                          note=None, accepted=w.get('accepted')))

    span = round(norm[-1]['t'], 3)

    # ---------- members / phases（复用适配器 A 的推断）
    first = {}
    for n in norm:
        if n['member']:
            first.setdefault(n['member'], n['t'])
    roles = {}
    for w in works:
        k = w.get('kind')
        if k == 'owner':
            roles[w['member']] = 'owner'
        elif k in ('interpretation', 'discussionSummary'):
            roles.setdefault(w['member'], 'facilitator')
        elif k in ('check', 'review'):
            roles.setdefault(w['member'], 'reviewer')
        else:
            roles.setdefault(w['member'], 'builder')
    models = Counter()
    for r in requests:
        if r['model']:
            models[(r['member'], r['model'])] += 1
    best_model = {}
    for (m, mo), n in models.items():
        if n > best_model.get(m, (0, None))[0]:
            best_model[m] = (n, mo)
    members = [dict(id=m, label=m, role=roles.get(m, 'builder'),
                    model=best_model.get(m, (0, None))[1], kind='agent', order=i)
               for i, m in enumerate(sorted(first, key=lambda x: first[x]))]
    phases = timeline.infer_phases([w for w in works if w.get('start') is not None and w.get('end') is not None])

    # ---------- 交付与终态
    deliv = [n for n in norm if n['role'].startswith('delivery.')]
    status = None
    for n in deliv:
        if n['role'] == 'delivery.published':
            status = 'published'
        elif n['role'] == 'delivery.submitted' and status is None:
            status = 'submitted'
    checked = any(n['role'] == 'delivery.checked' for n in deliv) or \
        any(w.get('kind') in ('check', 'review') for w in works)

    started = norm[0]['instant']
    ended = norm[-1]['instant']
    if started is not None:
        ended = ended.astimezone(started.tzinfo)
    elif date:
        try:
            d0 = datetime.strptime(date, '%Y-%m-%d').replace(tzinfo=timeline.parse_utc_offset(tz))
            started = d0 + timedelta(seconds=t0)
            ended = d0 + timedelta(seconds=norm[-1]['ts'])
        except ValueError as e:
            print('warn: --date/--tz 解析失败（%s）' % e, file=sys.stderr)

    doc = dict(
        schemaVersion=SCHEMA_VERSION,
        meta=dict(source=path, parser=PARSER_ID,
                  generatedAt=datetime.now(timezone.utc).isoformat(timespec='seconds'),
                  rawEventCount=len(raw), eventCount=len(norm),
                  trustBoundary=[],
                  derived=dict(ignoredEvents=dict(ignored.most_common(12)),
                               unpairedEndEvents={k: v for k, v in unpaired.items() if v},
                               approvalsRequested=len(pairs.get('approval.decision', [])) + wait_n,
                               approvalsDecided=wait_n,
                               approvalWaitSeconds=round(wait_total, 3) if wait_n else None,
                               claimsTotal=sum(claims.values()),
                               preparesTotal=sum(prepares.values()),
                               deliveries=[dict(at=n['t'], kind=n['role'].split('.')[-1],
                                                member=n['member']) for n in deliv])),
        run=dict(id=run_id, title=None, kind='squad' if len(members) > 1 else 'single',
                 taskId=None, roomId=None, commit=None, dirty=None, version=None,
                 startedAt=started.isoformat(timespec='milliseconds') if started else None,
                 endedAt=ended.isoformat(timespec='milliseconds') if ended else None, spanSeconds=span,
                 outcome=dict(status=status, checked=checked if status else None,
                              deliveredChars=None, artifacts=[])),
        members=members, phases=phases, works=works, requests=requests, tools=tools,
        events=None, history=None, cost=None, sourceEvidence=None, overrides=None,
    )
    # claim/prepare 次数按 (member, work) 回填到该 work 的首个工具上（原始流无更细粒度关联时的最好近似）
    seen = set()
    for t in tools:
        key = (t['member'], t['work'])
        if key in claims and key not in seen:
            t['claims'] = claims[key]
            t['prepares'] = prepares.get(key)
            seen.add(key)
    return doc


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--in', dest='src', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--map', help='事件名/字段名映射覆盖 JSON')
    ap.add_argument('--meta', help='sidecar JSON（同适配器 A）')
    ap.add_argument('--date', help='为日内墙钟补足日期 YYYY-MM-DD')
    ap.add_argument('--tz', default='+08:00', help='日内墙钟或无时区 ISO 时间的偏移，负值用 --tz=-05:00')
    ap.add_argument('--run-id')
    ap.add_argument('--indent', type=int, default=1)
    a = ap.parse_args()

    evmap, fmap = load_map(a.map)
    doc = build(a.src, evmap, fmap, date=a.date, tz=a.tz, run_id=a.run_id)
    if a.meta:
        doc = timeline.merge_meta(doc, json.load(open(a.meta, encoding='utf-8')))
    if not doc['run'].get('id'):
        m = re.search(r'([0-9a-f]{8})', a.src)
        doc['run']['id'] = a.run_id or (m.group(1) if m else 'unknown')
    json.dump(doc, open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=a.indent)
    d = doc['meta']['derived']
    print('✓ %s → %s' % (a.src, a.out))
    print('  raw=%d matched=%d members=%d works=%d phases=%d requests=%d tools=%d span=%.3fs'
          % (doc['meta']['rawEventCount'], doc['meta']['eventCount'], len(doc['members']),
             len(doc['works'] or []), len(doc['phases'] or []), len(doc['requests'] or []),
             len(doc['tools'] or []), doc['run']['spanSeconds']))
    st = sum(1 for t in doc['tools'] or [] if t.get('stage'))
    print('  三段耗时可还原：%d/%d 个工具；审批等待 %s s；未配对结束事件 %s'
          % (st, len(doc['tools'] or []), d.get('approvalWaitSeconds'), d.get('unpairedEndEvents') or '无'))
    if d.get('ignoredEvents'):
        print('  未识别事件（前 5）：%s' % list(d['ignoredEvents'].items())[:5])


if __name__ == '__main__':
    main()
