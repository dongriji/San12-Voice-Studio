# -*- coding: utf-8 -*-
"""只读诊断：磁盘上某编号的语音文件，与游戏内存表里对应行的格子是否对得上。

用法：python tools/_diag_numlink.py [编号，默认 403]

打印：
  1. 磁盘上该编号的文件（按 classify 归到哪张表/哪一格）
  2. 内存表该行的 A/B/C/SP 内容 -> 文件名与编号分布
  3. 「有文件但没被引用」与「引用了但文件不存在」的清单
"""
import collections
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from core import collect, config, pack, sounddb  # noqa: E402

NUM = sys.argv[1] if len(sys.argv) > 1 else '403'


def main():
    st = collect.Studio(readonly=True)
    db = st.db
    print('pid=%d  A行数=%d  SP行数=%d' % (st.proc.pid, st.tables.a_rows,
                                           st.tables.sp_rows))
    print('source_row(%s) = %s' % (NUM, st.source_row(NUM)))
    print('row_of_number(%s) = %s' % (NUM, st.row_of_number(NUM)))
    row = st.source_row(NUM)
    if row is None:
        return

    packs, _unk = pack.scan_dir(config.voice_dir(), only_num=NUM)
    items = packs.get(NUM) or [p for k, v in packs.items() if k == NUM for p in v]
    print('\n=== 磁盘上编号 %s 的文件：%d 个 ===' % (NUM, len(items)))
    for it in sorted(items, key=lambda x: (x.tag, x.col or -1, x.var)):
        print('  %-24s tag=%-2s col=%-4s types=%s'
              % (os.path.basename(it.path), it.tag,
                 it.col if it.col is not None else '-', it.sp_types))

    # 内存行里所有格子 -> (位置, gid, 文件名, 编号)
    refs = []

    def add(where, gid):
        if gid and gid > 0:
            f = db.file_of(gid) or ''
            _p, num, _v = sounddb.split_name_text(f)
            refs.append((where, gid, f, num))

    for tag in ('A', 'B', 'C'):
        r = st._snap[tag][row] if row < len(st._snap[tag]) else None
        if not r:
            continue
        for c, gid in enumerate(r):
            add('%s[%d]' % (tag, c), gid)
    for k in range(config.SP_TYPES):
        r = st._snap['SP'][k][row] if row < len(st._snap['SP'][k]) else None
        if not r:
            continue
        for j, gid in enumerate(r):
            add('SP[%d][%d]' % (k, j), gid)

    print('\n=== 内存行 %d 的 %d 个非空格子 ===' % (row, len(refs)))
    dist = collections.Counter(x[3] for x in refs)
    print('  编号分布：', dict(dist))
    for tag in ('A', 'B', 'C', 'SP'):
        sub = [x for x in refs if x[0].startswith(tag)]
        other = [x for x in sub if x[3] != NUM]
        print('  %-2s 非空 %-3d 其中不是 %s 的 %-3d' % (tag, len(sub), NUM, len(other)))
        for w, gid, f, num in other[:12]:
            print('      %-12s %-24s 编号=%s' % (w, f, num))
        if len(other) > 12:
            print('      … 另有 %d 格' % (len(other) - 12))

    print('\n=== SP 矩阵（行 = 类型 0..9，列 = 变体 0..4）===')
    for k in range(config.SP_TYPES):
        r = st._snap['SP'][k][row] if row < len(st._snap['SP'][k]) else None
        cells = [((db.file_of(g) or '-') if g > 0 else '-')
                 for g in (r or [0] * config.SP_COLS)]
        print('  类型%-2d %s' % (k, '  '.join('%-18s' % c for c in cells)))

    disk = {sounddb.split_name_text(os.path.basename(it.path))[0] + '_' +
            NUM + '_' + os.path.basename(it.path).split('_')[-1].replace('.g1l', '')
            for it in items}
    used = {f.replace('.g1l', '') for _w, _g, f, _n in refs}
    print('\n=== 对不上的 ===')
    print('  有文件但没被该行引用：', sorted(disk - used))
    print('  引用了但磁盘没有：',
          sorted({f for _w, _g, f, _n in refs
                  if f and f.replace('.g1l', '') not in disk})[:40])


if __name__ == '__main__':
    main()
