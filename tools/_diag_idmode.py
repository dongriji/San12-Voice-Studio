"""只读诊断：31 位名将的「编号行」内容 vs 原版快照算出的应有内容。

用来判断读档/新剧本后游戏重建语音表时，哪些行被盖回了通用音。
"""
import sys
import os
import struct

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import config, mem, tables as TB, patch as P, defaults as D, sounddb  # noqa: E402


def main():
    proc = mem.Proc(readonly=True)
    t = TB.Tables(proc)
    db = sounddb.SoundDB(proc)
    snap = D.load()
    print('pid=%d  快照=%s' % (proc.pid, '有' if snap else '无'))
    print('A 表 %d 行 x %d 列 @0x%08X' % (t.a_rows, t.a_cols, t.a_base))

    def fmt(gids):
        if not gids:
            return 'None'
        return '%s (%s)' % (gids[:3], db.file_of(gids[0]) if gids[0] > 0 else '-')

    print('\n--- 源行 14..44 是否被重建污染（对比快照） ---')
    bad_src = 0
    for src in sorted(P.IDMAP):
        exp = P._ORIG = None
        exp = (D.default_a(snap, src), D.default_bc(snap, 'B', src),
               D.default_bc(snap, 'C', src))
        cur = (t.row('A', src), t.row('B', src), t.row('C', src))
        same = all(list(c or [])[:len(list(e or []))] == list(e or [])
                   for c, e in zip(cur, exp))
        if not same:
            bad_src += 1
        if src in (14, 18, 38, 44) or not same:
            print('  源行 %-3d %s  A现=%s  A应=%s'
                  % (src, '同' if same else '!! 不同', fmt(cur[0]), fmt(exp[0])))
    print('  源行不符数：%d / %d' % (bad_src, len(P.IDMAP)))

    print('\n--- 编号行（声型真正指向的行）应有 vs 实际 ---')
    bad_dst = 0
    for src, dst in sorted(P.IDMAP.items(), key=lambda kv: kv[1]):
        exp = (D.default_a(snap, src), D.default_bc(snap, 'B', src),
               D.default_bc(snap, 'C', src))
        cur = (t.row('A', dst), t.row('B', dst), t.row('C', dst))
        same = all(list(c or [])[:len(list(e or []))] == list(e or [])
                   for c, e in zip(cur, exp))
        if not same:
            bad_dst += 1
        nm = P.IDMAP_NAME.get(src, '?')
        print('  %-4s 行 %-4d %s  A现=%s' % (nm, dst, '同' if same else '!! 不同', fmt(cur[0])))
        if dst in (403,) or not same:
            print('        A应=%s' % fmt(exp[0]))
    print('  编号行不符数：%d / %d' % (bad_dst, len(P.IDMAP)))

    print('\n--- user_mods 的 46 行（守护目前唯一会盯的内容） ---')
    import json
    mods = json.load(open(os.path.join(config.DATA_DIR, 'user_mods.json'), encoding='utf-8'))
    cells = mods.get('cells', {})
    bad = 0
    for k, gid in cells.items():
        p = k.split(':')
        if p[0] != 'A' or int(p[1]) != 46:
            continue
        cur = t.row('A', 46)
        if cur and cur[int(p[2])] != gid:
            bad += 1
    print('  A:46 记录 %d 格，不符 %d 格' % (sum(1 for k in cells if k.startswith('A:46:')), bad))
    print('  A[46][:4] =', (t.row('A', 46) or [])[:4])


if __name__ == '__main__':
    main()
