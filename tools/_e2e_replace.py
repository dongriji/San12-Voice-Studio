# -*- coding: utf-8 -*-
"""端到端：走完整的 edit_sel 链路（含 PickDialog），真写内存，再回滚。

覆盖用户操作的那条路径：
  选中行 -> 双击/按钮 -> 选择窗 -> 确定替换 -> _apply 写内存 -> reload 显示
只把 PickDialog 换成一个「已经选好东西」的假窗，其余全是真代码。

写完立刻回滚，不改用户数据；mods 用临时文件，不污染 data/user_mods.json。
"""
import os
import sys
import tempfile
import tkinter as tk
from tkinter import messagebox

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

_HIT = []


def _fake_err(title, msg, **kw):
    _HIT.append((title, msg))
    print('[showerror 被拦下] %s | %s' % (title, msg.replace('\n', ' ')[:160]))


messagebox.showerror = _fake_err

import ui.dialogs as D  # noqa: E402
from core import collect, mods as M  # noqa: E402


class FakePlayer(object):
    def duration_ms(self, path):
        return 0

    def play(self, path):
        return True, ''


class FakePick(object):
    """替身：打开就带一个结果，等于用户选完点「确定替换」。"""
    want = 2299

    def __init__(self, parent, st, cat, item):
        self.result = FakePick.want


def main():
    st = collect.Studio(readonly=False)
    g = next(x for x in st.generals if x.index == 1000)
    print('武将 %r  row=%d  via=%s' % (g.name, g.row, g.via))

    tmp = os.path.join(tempfile.gettempdir(), '_e2e_mods.json')
    if os.path.exists(tmp):
        os.remove(tmp)

    root = tk.Tk()
    root.withdraw()
    root.studio = st
    root.player = FakePlayer()
    root.mods = M.Mods(tmp)
    root.reload = lambda: None

    win = D.DetailWindow(root, {'g': g, 'name': g.name})
    win.withdraw()
    root.update()

    tv = win._trees['A']
    slot = tv.get_children()[0]
    it = next(x for x in st.items(g) if x.tag == 'A' and x.col == 0)
    old = it.gid
    new = 2299 if old != 2299 else 3399
    FakePick.want = new

    print('替换前  文件=%s  gid=%s' % (tv.item(slot, 'values')[2], old))
    print('模拟：选中第一行 -> 走 edit_sel（PickDialog 返回 %d）' % new)

    tv.selection_set(slot)
    tv.focus(slot)
    D.PickDialog = FakePick          # 只替换选择窗
    win.edit_sel('A')
    root.update()

    shown = tv.item(slot, 'values')[2]
    row_mem = st.tables.row('A', g.row)
    print('替换后  文件=%s   内存=%s' % (shown, row_mem[0] if row_mem else '?'))
    ok = row_mem and row_mem[0] == new and shown != 'S_OR_01_099_01'

    # ---- 回滚（游戏内存里别留测试值） ----
    print('\n回滚 -> %d' % old)
    win._apply('A', it, old)
    row2 = st.tables.row('A', g.row)
    print('回滚后  内存=%s' % (row2[0] if row2 else '?'))

    win.destroy()
    root.destroy()
    if os.path.exists(tmp):
        os.remove(tmp)

    print('\n结论：%s' % ('✔ edit_sel 全链路正常' if ok else '✘ 还是断的'))
    return 0 if ok else 2


if __name__ == '__main__':
    sys.exit(main())
