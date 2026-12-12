# -*- coding: utf-8 -*-
"""把某编号磁盘上的语音文件「补链」到游戏内存表。

为什么需要
----------
「编号语音文件」窗口只动磁盘文件，游戏内存里哪一格用哪个 gid 是另一套数据。
自己丢进目录 / 工具新转出来的文件，如果没有格子引用它，武将编辑页和游戏里
都还是老声音（常见表现：大部分格子仍是 984..997 通用声线）。原来只能去
「补丁与语音包」整包重新绑定，会连带清掉逐格微调。这里做**最小补链**：

  1. 查 gid：优先查 SoundDB 全表（原版区 + 扩展区都有），查不到才
     `Patch.ensure_gid()` 登记，避免把原版区已有的文件重复登记；
  2. 只改「当前不是目标文件」且属于通用音 / 本编号 / 文件不存在的格子，
     别人专属的语音一律不动；
  3. 写入后读回核对，再记进 `user_mods.json`（逐格改动），读档 / 重开游戏
     由 `apply_user()` 最后一步 `apply_mods()` 原样盖回。

**不写 `slotrows.json`**：那是「语音包槽位行」的整行底子，
`Studio._slot_numbers()` 会按行内占比最多的编号反推「行 -> 编号」。
内置编号行（如 403）基线大多是 993 通用音，写进去会被反推成 993，
批量替换选 993 时就会抄到 403 行 —— 正是以前修过的误映射 bug。
逐格改动由 user_mods 持久化足够，读档实测 0 差异。

技能（SP）按 `pack.classify()` 的类型组写变体 0，与其它变体位（轮播池）无关。
"""
import os

from . import config, mods as MOD, number, pack, sounddb


def rel_of(item):
    """包里一个文件在游戏声音表里的相对路径。"""
    sub = 'Strategy' if item.prefix in pack.STRAT_COL else 'Battle'
    return 'SND\\VOICE\\%s\\%s' % (sub, os.path.basename(item.path))


def _generic(num_text):
    return number.to_int(num_text, -1) in pack.GENERIC_NUM


def _cur(st, tag, row, a, b):
    """当前格的 (gid, 文件名)。a = 列 或 技能类型，b = 技能变体位。"""
    if tag == 'SP':
        rows = st._snap['SP'][a] if a < len(st._snap['SP']) else []
        vals = rows[row] if 0 <= row < len(rows) and rows[row] else []
        gid = vals[b] if b < len(vals) else -1
    else:
        rows = st._snap.get(tag) or []
        vals = rows[row] if 0 <= row < len(rows) and rows[row] else []
        gid = vals[a] if a < len(vals) else -1
    return gid, (st.db.file_of(gid) if gid and gid > 0 else '')


def plan(st, num, pt):
    """只读预演。返回 {row, items, changes, register, skip}。

    changes = [(tag, a, b, 目标文件名, 当前文件名, gid 或 None, rel)]
    register = [(文件名, rel)]  —— 游戏声音表里还没有、需要登记的
    """
    num = str(num)
    row = st.source_row(num)
    if row is None:
        raise RuntimeError('编号 %s 没有对应的语音行（补丁装了吗？）' % num)
    packs, _unknown = pack.scan_dir(config.voice_dir(), only_num=num)
    items = [x for k, v in packs.items() if number.equal(k, num) for x in v]
    items.sort(key=lambda x: (x.tag, x.col if x.col is not None else -1,
                              number.sort_key(x.var)))
    changes, register, skip = [], [], []
    for it in items:
        fn = os.path.basename(it.path)
        rel = rel_of(it)
        gid = st.db.gid_of(fn)
        if gid is None:
            gid = pt.gid_of_rel(rel)      # 兜底：扩展区
        if gid is None:
            register.append((fn, rel))
        targets = ([(it.tag, it.col, 0)] if it.tag != 'SP'
                   else [('SP', k, 0) for k in it.sp_types])
        for tag, a, b in targets:
            cur_gid, cur_fn = _cur(st, tag, row, a, b)
            if cur_fn.lower() == fn.lower():
                skip.append((fn, tag, a, b, '已是该文件'))
                continue
            _p, cur_num, _v = sounddb.split_name_text(cur_fn)
            if (cur_num and not _generic(cur_num)
                    and not number.equal(cur_num, num)
                    and st.db.exists(cur_gid)):
                skip.append((fn, tag, a, b, '别人专属 %s，跳过' % cur_num))
                continue
            changes.append((tag, a, b, fn, cur_fn, gid, rel))
    return {'row': row, 'num': num, 'items': items, 'changes': changes,
            'register': register, 'skip': skip}


def apply(st, num, pt, modstore=None, log=None):
    """登记 + 写内存 + 读回核对 + 持久化。返回统计 dict。"""
    log = log or (lambda s: None)
    p = plan(st, num, pt)
    row, changes = p['row'], p['changes']
    out = {'row': row, 'num': p['num'], 'files': len(p['items']),
           'registered': 0, 'planned': len(changes), 'done': 0,
           'bad': [], 'skip': len(p['skip'])}
    if not changes:
        return out

    added = {}
    for fn, rel in p['register']:
        gid = pt.ensure_gid(rel)
        added[rel] = gid
        out['registered'] += 1
        log('  登记新语音 %s -> gid %d' % (fn, gid))

    writes = []
    for tag, a, b, fn, cur_fn, gid, rel in changes:
        g = gid if gid is not None else added.get(rel)
        if not g:
            out['bad'].append((fn, '拿不到 gid'))
            continue
        if tag == 'SP':
            ok = st.tables.set_sp_cell(a, row, b, g)
            key = ('SP', row, b, g, a, b)
        else:
            ok = st.tables.set_cell(tag, row, a, g)
            key = (tag, row, a, g, None, None)
        if ok:
            writes.append((key, fn, tag, a, b, g))
        else:
            out['bad'].append((fn, '写入内存失败'))

    # 一律读回核对：WriteProcessMemory 说成功也可能写到别处
    st.refresh()
    done = []
    for key, fn, tag, a, b, g in writes:
        cur_gid, _f = _cur(st, tag, row, a if tag != 'SP' else a, b)
        (done if cur_gid == g else out['bad']).append(
            key if cur_gid == g else (fn, '读回仍是 %s' % cur_gid))
    out['done'] = len(done)

    try:
        m = modstore or MOD.Mods()
        m.set_many(done)
    except Exception as e:
        out['bad'].append(('user_mods.json', str(e)))
    return out
