# -*- coding: utf-8 -*-
"""数据完整性：比对「当前表」与「原版应当是什么」，并能按行还原。

存在的意义
----------
改声型/编号的过程中，如果某位名将的「编号」正好等于另一位名将的「声型」，
两边的行就会互相覆盖（本作里 袁绍编号 18 / 孙坚声型 18 就是这种）。
这类错误不会崩游戏，只会让人物突然说起别人的话，极难靠耳朵发现，
所以必须由工具逐行比对出来。
"""
import json
import os

from . import config, defaults as D

TAGS = ('A', 'B', 'C', 'SP')

# 有意改造过的行号：45 袁术 / 46 杨逊 / 33 甘宁（手工补了 B_OK_118_01、_02）
CUSTOM_FILE = os.path.join(config.DATA_DIR, 'custom_rows.json')
DEFAULT_CUSTOM = [45, 46, 33]


def custom_rows():
    if os.path.exists(CUSTOM_FILE):
        try:
            return set(int(x) for x in json.load(open(CUSTOM_FILE)))
        except Exception:
            pass
    rows = set(DEFAULT_CUSTOM)
    try:
        json.dump(sorted(rows), open(CUSTOM_FILE, 'w'))
    except Exception:
        pass
    return rows


# 兼容旧名字
EXPECTED_CUSTOM_ROWS = set(DEFAULT_CUSTOM)


def expected(snap, tag, snd):
    if tag == 'A':
        return D.default_a(snap, snd)
    if tag in ('B', 'C'):
        return D.default_bc(snap, tag, snd)
    return None


def expected_sp(snap, type_idx, snd):
    return D.default_sp(snap, type_idx, snd)


def diff(st, snap=None, rows=47, include_sp=True):
    """返回 [(tag, row, 差异格数, 差异列)]；SP 用 ('SP', 类型, ...) 表示。"""
    snap = snap or D.load()
    out = []
    if snap is None:
        return out
    for tag in ('A', 'B', 'C'):
        for snd in range(rows):
            want = expected(snap, tag, snd)
            cur = st.tables.row(tag, snd)
            if want is None or cur is None:
                continue
            cols = [i for i in range(min(len(want), len(cur))) if want[i] != cur[i]]
            if cols:
                out.append((tag, snd, len(cols), cols))
    if include_sp:
        for snd in range(rows):
            bad = []
            for k in range(config.SP_TYPES):
                want = expected_sp(snap, k, snd)
                cur = st.tables.sp_row(k, snd)
                if want is None or cur is None:
                    continue
                n = sum(1 for i in range(min(len(want), len(cur))) if want[i] != cur[i])
                if n:
                    bad.append((k, n))
            if bad:
                out.append(('SP', snd, sum(n for _k, n in bad), bad))
    return out


def restore(st, snap, tag, snd):
    """把某表某行写回原版值（A 走折回表，B/C/SP 越界按第 0 行）。"""
    if tag == 'A':
        want = D.default_a(snap, snd)
        if want is None:
            return False
        for c, gid in enumerate(want):
            if not st.tables.set_cell('A', snd, c, gid):
                return False
        return True
    if tag in ('B', 'C'):
        want = D.default_bc(snap, tag, snd)
        if want is None:
            return False
        for c, gid in enumerate(want):
            if not st.tables.set_cell(tag, snd, c, gid):
                return False
        return True
    if tag == 'SP':
        ok = True
        for k in range(config.SP_TYPES):
            want = D.default_sp(snap, k, snd)
            if want is None:
                continue
            for c, gid in enumerate(want):
                ok = st.tables.set_sp_cell(k, snd, c, gid) and ok
        return ok
    return False


def restore_all(st, snap):
    """把所有 45 行（A/B/C/SP）整体写回原版。返回成功写回的行数。

    注意：这只还原「语音表」。如果要让被改过声型字段的武将彻底回到默认，
    还要在游戏里重开剧本 / 读档（声型字段存在存档里，工具不碰它）。
    """
    n = 0
    for snd in range(45):
        done = True
        for tag in ('A', 'B', 'C', 'SP'):
            if not restore(st, snap, tag, snd):
                done = False
        if done:
            n += 1
    return n


def describe(st, tag, row, cols, limit=4):
    """给一处差异生成可读说明。"""
    if tag == 'SP':
        return '技能行 %d：%d 个类型的组 ID 与原版不同' % (row, len(cols))
    want = expected(D.load(), tag, row)
    cur = st.tables.row(tag, row) or []
    parts = []
    for c in cols[:limit]:
        parts.append('%s: %s -> %s'
                     % (_slot_name(tag, c),
                        st.db.file_of(want[c]) or '(空)',
                        st.db.file_of(cur[c]) or '(空)'))
    more = '' if len(cols) <= limit else '  …共 %d 格' % len(cols)
    return '，'.join(parts) + more


def _slot_name(tag, col):
    from . import slots as S
    table = {'A': S.A_SLOTS, 'B': S.B_SLOTS, 'C': S.C_SLOTS}[tag]
    for c, name, _use in table:
        if c == col:
            return name
    return '%s[%d]' % (tag, col)
