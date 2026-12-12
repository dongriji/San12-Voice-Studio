# -*- coding: utf-8 -*-
"""验证「替换后列表不刷新」的修复链路（只读，不写游戏内存）。

链路：内存 -> Studio._snap -> items() -> 弹窗 reload 的取数。
只要 _snap 跟着更新，reload 出来的就是新文件。
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import collect  # noqa: E402


def main():
    st = collect.Studio(readonly=True)
    print('A 表 0x%08X  %d 行 x %d 列' % (st.tables.a_base, st.tables.a_rows, st.tables.a_cols))
    print('快照 A 行数', len(st._snap['A']))

    # 1) 找到自建武将（杨逊 index 1000）
    g = None
    for x in st.generals:
        if x.index == 1000:
            g = x
            break
    if g is None:
        print('没找到 index 1000 的武将')
        return 1
    print('武将 %r  row=%s  via=%s  snd_raw=%s' % (g.name, g.row, g.via, g.snd_raw))

    items = st.items(g)
    a = [it for it in items if it.tag == 'A']
    print('A 组 %d 格，前 6 格：' % len(a))
    for it in a[:6]:
        print('   col=%-2d %-10s gid=%-6s %s' % (it.col, it.slot, it.gid, it.file))

    # 2) 内存真值 vs 快照
    row_mem = st.tables.row('A', g.row)
    row_snap = st._row('A', g.row)
    print('内存 A 行前 6:', row_mem[:6] if row_mem else None)
    print('快照 A 行前 6:', row_snap[:6] if row_snap else None)
    same = bool(row_mem) and bool(row_snap) and row_mem == row_snap
    print('内存与快照一致:', same)

    # 3) note_cell 之后 items() 会不会跟着变（模拟 _apply 成功后的那一步）
    col = 0
    before = st._row('A', g.row)[col]
    probe = 2299 if before != 2299 else 3399
    st.note_cell('A', g.row, col, probe)
    after = [it for it in st.items(g) if it.tag == 'A'][col]
    print('note_cell 探针：%s -> %s，items() 读到 gid=%s file=%s'
          % (before, probe, after.gid, after.file))
    ok = after.gid == probe
    st.note_cell('A', g.row, col, before)      # 快照还原，不碰内存
    back = [it for it in st.items(g) if it.tag == 'A'][col]
    print('还原后 items() gid=%s  (内存始终是 %s)' % (back.gid, row_mem[col] if row_mem else '?'))

    # 4) 这一格指向的文件在不在
    for it in a[:1]:
        print('第 0 格文件: %s  存在=%s' % (it.file or '（空）', it.exists))
        print('绝对路径:', it.abs)

    print('\n结论：快照跟随 %s' % ('✔ 正常' if ok else '✘ 失败'))
    return 0 if (same and ok) else 2


if __name__ == '__main__':
    sys.exit(main())
