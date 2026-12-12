"""逐格改动重放（user_mods）自检。

背景：用户在详情窗里一格格换掉的语音，记在 data/user_mods.json；
`Patch.apply_user()` 以前只重放槽位「底子」（slotrows.json），
读档守护一触发就把这些微调冲回初始值 —— 现象是「改了半天，进游戏还是原来的」。

本脚本验证：
  1. apply_cells 能按 A/B/C/SP 四种键正确写表，坏键与坏 gid 会被跳过
  2. Patch.apply_mods 走的是同一套逻辑（不依赖 Studio）
  3. 真游戏在场时跑一次 apply_user，返回里必须有 mods 项，
     且 user_mods 里记的格子值在重放后仍然成立（不会被 slotrows 盖回去）

用法：python tools/_e2e_mods.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import mods as M  # noqa: E402

FAIL = []


def chk(name, cond, detail=''):
    print('  [%s] %s%s' % ('OK ' if cond else 'FAIL', name,
                           ('  —— ' + detail) if detail else ''))
    if not cond:
        FAIL.append(name)


def banner(s):
    print('\n== %s' % s)


class FakeTables(object):
    """只记录写入了什么，不碰真实内存。"""

    def __init__(self):
        self.wrote = {}

    def set_cell(self, tag, row, col, gid):
        self.wrote[(tag, row, col)] = gid
        return True

    def set_sp_cell(self, t, row, var, gid):
        self.wrote[('SP', t, row, var)] = gid
        return True


def main():
    banner('1. apply_cells：A / B / C / SP 四种键')
    tab = FakeTables()
    cells = {
        'A:46:0': 2299, 'B:46:3': 809, 'C:46:11': 1459,
        'SP:1:46:0': 1000, 'SP:9:46:4': 3375,
    }
    ok, skipped = M.apply_cells(tab, cells)
    chk('全部写入', ok == 5 and not skipped, '%d 写入，跳过 %s' % (ok, skipped))
    chk('A 格 46/0 = 2299', tab.wrote.get(('A', 46, 0)) == 2299)
    chk('B 格 46/3 = 809', tab.wrote.get(('B', 46, 3)) == 809)
    chk('C 格 46/11 = 1459', tab.wrote.get(('C', 46, 11)) == 1459)
    chk('SP 类型1 行46 变体0 = 1000', tab.wrote.get(('SP', 1, 46, 0)) == 1000)
    chk('SP 类型9 行46 变体4 = 3375', tab.wrote.get(('SP', 9, 46, 4)) == 3375)

    banner('2. 坏键 / 坏 gid 会被跳过，不影响其它格')
    tab = FakeTables()
    ok, skipped = M.apply_cells(tab, {'A:46:0': 2299, 'A:bad': 1, 'A:46:1': 0},
                                ok_gid=lambda g: g > 0,
                                why_bad='gid %d 不可用')
    chk('只写 1 格', ok == 1, '写入 %d' % ok)
    chk('跳过 2 条', len(skipped) == 2, str(skipped))
    chk('好格仍然写了', tab.wrote.get(('A', 46, 0)) == 2299)

    banner('3. Mods.apply_to 与 apply_cells 行为一致')
    tmp = os.path.join(tempfile.gettempdir(), '_e2e_mods_cells.json')
    m = M.Mods(tmp)
    m.cells = dict(cells)
    tab = FakeTables()

    class FakeDB(object):
        def exists(self, gid):
            return True

    class FakeStudio(object):
        tables = tab
        db = FakeDB()

    ok2, sk2 = m.apply_to(FakeStudio())
    chk('与第 1 步同样 5 格', ok2 == 5 and not sk2, '%d / %s' % (ok2, sk2))
    try:
        os.remove(tmp)
    except OSError:
        pass

    banner('4. 守护：语音表被重建时也能发现（光看声型看不出来）')
    from core import watch

    w = watch.Watcher(log=lambda *a: None)
    w._mods = lambda: type('M', (), {
        'cells': {'A:46:0': 2299, 'SP:1:46:0': 1000}})()

    class FT(object):
        def __init__(self):
            self.d = {('A', 46): [2299] + [0] * 43,
                      ('SP', 1, 46): [1000, 3371, 3372, 3373, 3374]}

        def row(self, tag, r):
            return self.d.get((tag, r))

        def sp_row(self, t, r):
            return self.d.get(('SP', t, r))

    w._tabs = FT()
    chk('内容都对 → 0 处漂移', w._mods_drift() == 0, str(w._mods_drift()))
    w._tabs.d[('A', 46)][0] = 3400          # 模拟被读档换回旧值
    chk('被换掉 1 格 → 1 处漂移', w._mods_drift() == 1, str(w._mods_drift()))
    w._tabs.d[('SP', 1, 46)][0] = 3371
    chk('SP 也被换掉 → 2 处漂移', w._mods_drift() == 2, str(w._mods_drift()))

    banner('5. 真游戏：apply_user 必须带上 mods，且不被 slotrows 盖回')
    try:
        from core import mem, patch as P, tables as TB
        proc = mem.Proc(readonly=False)
    except Exception as e:
        print('  （游戏没开，跳过：%s）' % e)
        return report()

    pt = P.Patch(proc, log=lambda s: None)
    real = M.Mods()
    if not real.cells:
        print('  （这份配置里还没有逐格改动，跳过）')
        return report()

    # 先记下重放前的期望值，重放后再读回来对
    tb = TB.Tables(proc)
    before = {}
    for k, gid in real.cells.items():
        p = M._parse(k)
        if not p:
            continue
        tag, row, col, sp_type, sp_var = p
        cur = (tb.sp_row(sp_type, row) if tag == 'SP' else tb.row(tag, row))
        if cur:
            before[k] = (cur[sp_var if tag == 'SP' else col], gid)

    out = pt.apply_user()
    keys = [k for k, _ok, _msg in out]
    chk('重放结果里有 mods 一项', 'mods' in keys, str(keys))
    mods_row = [r for r in out if r[0] == 'mods']
    chk('mods 重放成功', bool(mods_row) and mods_row[0][1],
        mods_row[0][2] if mods_row else '缺失')

    tb2 = TB.Tables(proc)
    bad = []
    for k, (old, want) in before.items():
        p = M._parse(k)
        tag, row, col, sp_type, sp_var = p
        cur = (tb2.sp_row(sp_type, row) if tag == 'SP' else tb2.row(tag, row))
        if not cur or cur[sp_var if tag == 'SP' else col] != want:
            bad.append((k, want, cur[sp_var if tag == 'SP' else col] if cur else None))
    chk('重放后每一格都还是用户设定的值', not bad, str(bad[:4]))
    return report()


def report():
    print('\n%s（%d 项失败）' % ('全部通过' if not FAIL else '有失败项', len(FAIL)))
    return 1 if FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
