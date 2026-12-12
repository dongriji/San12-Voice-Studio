# -*- coding: utf-8 -*-
"""终极验证：真实 PickDialog + 真实 edit_sel（含 wait_window 阻塞）。

模拟用户的完整操作：双击一行 → 选择窗打开 → 查找框输入 289 →
选中第一条（诸葛亮）→ 点「确定替换」→ 验证弹窗列表与游戏内存都变了。
测完回滚。这次不再用假窗替身，走的全是真实代码路径。
"""
import os
import sys
import tempfile
import tkinter as tk
from tkinter import messagebox

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

messagebox.showerror = lambda *a, **k: print('[showerror]', a[0], '|', a[1][:120])

import ui.dialogs as D  # noqa: E402
from core import collect, mods as M  # noqa: E402


class P:
    def duration_ms(self, p):
        return 0

    def play(self, p):
        return True, ''


def main():
    st = collect.Studio(readonly=False)
    g = next(x for x in st.generals if x.index == 1000)

    tmp = os.path.join(tempfile.gettempdir(), '_e2e3.json')
    if os.path.exists(tmp):
        os.remove(tmp)

    root = tk.Tk()
    root.withdraw()
    root.studio, root.player, root.mods = st, P(), M.Mods(tmp)
    root.reload = lambda: None

    win = D.DetailWindow(root, {'g': g, 'name': g.name})
    root.update()

    tv = win._trees['A']
    slot = 'S_MV_01'
    tv.selection_set(slot)
    tv.focus(slot)
    it = next(x for x in st.items(g) if x.tag == 'A' and x.col == 9)
    old = it.gid
    print('目标格 S_MV_01  改前文件=%s  gid=%s' % (tv.item(slot, 'values')[2], old))

    # 用户操作脚本：等选择窗出现 → 输 289 → 选中第一条 → 点确定替换
    def user_does():
        dlgs = [w for w in win.winfo_children() if isinstance(w, D.PickDialog)]
        if not dlgs:
            root.after(80, user_does)
            return
        dlg = dlgs[0]
        dlg.update()
        dlg.kw.set('289')
        dlg._fill_list()
        dlg.update()
        print('查找 289 -> %d 条，第一条：%s' % (len(dlg._rows),
                                              dlg.lst.get(0) if dlg.lst.size() else ''))
        dlg.lst.selection_clear(0, 'end')
        dlg.lst.selection_set(0)
        dlg.lst.activate(0)
        dlg.update()
        dlg._ok()          # == 点「确定替换」按钮
        print('点确定 -> result=%r  窗口已关=%s'
              % (dlg.result, not dlg.winfo_exists()))

    root.after(300, user_does)
    win.edit_sel('A')      # 现在会阻塞到选择窗关闭
    root.update()

    shown = tv.item(slot, 'values')[2]
    mem = st.tables.row('A', g.row)[9]
    print('替换后  文件=%s   内存=%s' % (shown, mem))
    ok = (mem != old) and (shown != 'S_MV_01_099_01')

    # ---- 回滚 ----
    print('\n回滚 -> gid=%s' % old)
    win._apply('A', it, old)
    root.update()
    print('回滚后  内存=%s' % st.tables.row('A', g.row)[9])

    win.destroy()
    root.destroy()
    if os.path.exists(tmp):
        os.remove(tmp)
    print('\n结论：%s' % ('✔ 真实路径完整打通' if ok else '✘ 还是不通'))
    return 0 if ok else 2


if __name__ == '__main__':
    sys.exit(main())
