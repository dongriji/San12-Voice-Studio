# -*- coding: utf-8 -*-
"""端到端验证：批量替换 + Ctrl+Z 撤销（连真实游戏，测完自动还原）。

跑法：
    python tools/_e2e_batch.py
依赖：Python314（有 tkinter）。
"""
import os
import sys
import tempfile
import tkinter as tk

sys.path.insert(0, os.getcwd())

from tkinter import messagebox

messagebox.askyesno = lambda *a, **k: True
messagebox.showerror = lambda *a, **k: print('[showerror]', a[0])
messagebox.showinfo = lambda *a, **k: print('[showinfo]', a[0])

import ui.dialogs as D                      # noqa: E402
from core import collect, mods as M         # noqa: E402


class P(object):
    def duration_ms(self, p):
        return 0

    def play(self, p):
        return True, ''


def files(st, gids):
    return [((st.db.file_of(x) or '空').replace('.g1l', '')) for x in gids]


def main():
    st = collect.Studio(readonly=False)
    tmp = os.path.join(tempfile.gettempdir(), '_batch_mods.json')
    if os.path.exists(tmp):
        os.remove(tmp)

    root = tk.Tk()
    root.withdraw()
    root.studio, root.player, root.mods = st, P(), M.Mods(tmp)
    root.reload = lambda: None

    # ---- 1) 关羽：整套换成 289 诸葛亮 ----
    g = next(x for x in st.generals if x.name == '關羽')
    win = D.DetailWindow(root, {'g': g, 'name': '关羽'})
    win.withdraw()
    root.update()
    vals = list(win.cb_batch['values'])
    print('下拉共 %d 项，前 5：%s' % (len(vals), vals[:5]))
    print('含 289：', [v for v in vals if v.startswith('289')])

    win.cb_batch.current(win._batch_nums.index('289'))
    win._on_batch_pick()
    print('选 289 预览：', win.lbl_tip.cget('text'))

    beforeA = st.tables.row('A', g.row)
    beforeSP = [st.tables.sp_row(k, g.row)[0] for k in range(10)]
    print('\n改前 A 前 6：', files(st, beforeA[:6]))
    print('改前 技能首位：', files(st, beforeSP))

    win.batch_replace()
    root.update()
    afterA = st.tables.row('A', g.row)
    afterSP = [st.tables.sp_row(k, g.row)[0] for k in range(10)]
    print('改后 A 前 6：', files(st, afterA[:6]))
    print('改后 技能首位：', files(st, afterSP))
    print('提示：', win.lbl_tip.cget('text'))
    ok1 = all('_289_' in (st.db.file_of(x) or '') for x in afterA)
    print('A 表 44 格全是 289：', ok1)

    # ---- 2) Ctrl+Z 撤销 ----
    win.undo_batch()
    root.update()
    backA = st.tables.row('A', g.row)
    backSP = [st.tables.sp_row(k, g.row)[0] for k in range(10)]
    print('\n撤销后 A 前 6：', files(st, backA[:6]))
    print('还原与改前完全一致：', backA == beforeA and backSP == beforeSP)
    print('提示：', win.lbl_tip.cget('text'))
    print('撤销记录已删除：', not os.path.exists(
        os.path.join('data', 'last_batch.json')))
    win.destroy()

    # ---- 3) 语音包槽位（杨逊 46 行）只做预演，不写 ----
    st2 = collect.Studio(readonly=True)
    root.studio = st2

    class G(object):
        """按 byid 记录造一个槽位武将：游戏停在主菜单时自建表是空的，
        真实 generals 里查不到它，但槽位行的预演逻辑照样能验。"""
        name = '楊遜'
        index = 1000
        row = 46
        via = 'byid'
        snd_raw = 46

    gy = G()
    win2 = D.DetailWindow(root, {'g': gy, 'name': '杨逊'})
    win2.withdraw()
    root.update()
    win2.cb_batch.current(win2._batch_nums.index('098'))
    win2._on_batch_pick()
    print('\n杨逊(槽46) -> 098 预演：', win2.lbl_tip.cget('text'))
    plan, cnt = win2._plan_batch(win2._src_row('098'),
                                 win2._scope_tags('全部'))
    print('  计划格数：', len(plan), '  统计：', cnt)
    win2.cb_scope.set('技能 50')
    plan2, _cnt2 = win2._plan_batch(win2._src_row('098'),
                                    win2._scope_tags('技能 50'))
    print('  只换技能：', len(plan2), '格')
    win2.destroy()

    root.destroy()
    if os.path.exists(tmp):
        os.remove(tmp)
    print('\n总结：批量替换%s，撤销%s' % ('✔' if ok1 else '✘',
                                        '✔' if backA == beforeA else '✘'))
    return 0 if ok1 and backA == beforeA else 2


if __name__ == '__main__':
    sys.exit(main())
