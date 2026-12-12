"""只读诊断：名将（默认張角）的声型有没有被存档盖回通用音。

打印：
  1. 表是否还在扩容状态、四张表地址
  2. 目标武将在武将表里的声型 vs 应该的值
  3. 该声型行 / 通用老狯男行的 A 表内容
  4. 界面会拿来播放的文件名（走 collect.Studio 同一套逻辑）
用法：python tools/_diag_general.py [姓名，繁体]
"""
import sys
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import config, generals as G, mem, tables as TB, patch as P, collect  # noqa: E402

NAME = sys.argv[1] if len(sys.argv) > 1 else '張角'


def main():
    proc = mem.Proc(readonly=True)
    print('pid = %d' % proc.pid)
    t = TB.Tables(proc)
    print(t.describe())

    # 期望声型
    want = {}
    for src, num in P.IDMAP.items():
        nm = P.IDMAP_NAME.get(src)
        if nm:
            want[nm] = int(num)
    print('\n应该的声型：%s -> %s' % (NAME, want.get(NAME, '（不在 31 位名将表里）')))
    print('通用音对照：老狯男 993 = 声型 %d' % (993 - 984))

    base, gens = G.load_all(proc)
    hits = [g for g in gens if g.name == NAME]
    print('\n武将表 base = 0x%08X，命中 %d 条' % (base, len(hits)))
    for g in hits:
        print('  idx %-5d 字=%-6s 声型=%-4d %s'
              % (g.index, g.zi, g.snd_raw,
                 '<<< 与期望不符' if g.snd_raw != want.get(NAME) else 'OK'))

    # 几行关键内容
    for row in sorted(set([g.snd_raw for g in hits] + [want.get(NAME, 0), 38, 9, 403])):
        if not isinstance(row, int) or row < 0 or row >= t.rows('A'):
            continue
        a = t.row('A', row)
        b = t.row('B', row)
        c = t.row('C', row)
        print('\n  行 %-4d A[:6]=%s  B[:4]=%s  C[:4]=%s'
              % (row, a[:6] if a else None, b[:4] if b else None, c[:4] if c else None))

    # 界面口径
    print('\n=== 界面会播放什么（collect.Studio） ===')
    st = collect.Studio(readonly=True)
    db = st.db
    gens = [g for g in st.generals if g.name == NAME]
    print('列表里 %s：%d 条' % (NAME, len(gens)))
    for g in gens:
        print('  idx=%d row=%d via=%s loaded=%s 界面编号=%s'
              % (g.index, g.row, g.via, getattr(g, 'loaded', '?'), st.number_of(g)))
        for it in st.items(g)[:8]:
            print('    %-8s %-6s gid=%-6s 文件=%s'
                  % (it.label, it.name, it.gid, db.file_of(it.gid) if it.gid else '-'))
        print('  技能组表第 0 类：', [x.gid for x in st.sp(g)[0]])
        print('  summary:', st.summary(g))

    # 直接用当前声型算几格
    if hits:
        g = hits[0]
        a = t.row('A', g.snd_raw)
        if a:
            for k, gid in enumerate(a[:6]):
                print('  A[%d][%d] gid=%s -> %s'
                      % (g.snd_raw, k, gid, db.file_of(gid) if gid else '-'))


if __name__ == '__main__':
    main()
