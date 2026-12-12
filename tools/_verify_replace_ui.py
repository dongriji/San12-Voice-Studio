# -*- coding: utf-8 -*-
"""UI 层验证：详情弹窗 reload() 之后，那一行显示的文件名会不会跟着换。

只动 Studio 的内存快照（note_cell），不写游戏内存，不落 user_mods.json。
"""
import os
import sys
import tkinter as tk

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import collect  # noqa: E402
from ui.dialogs import DetailWindow  # noqa: E402


class FakePlayer(object):
    def duration_ms(self, path):
        return 0

    def play(self, path):
        return True, ''


class FakeMods(object):
    def __init__(self):
        self.calls = []

    def set(self, *a, **kw):
        self.calls.append((a, kw))

    def clear_cell(self, *a, **kw):
        pass

    def clear_general(self, *a, **kw):
        pass


def main():
    st = collect.Studio(readonly=True)
    g = next(x for x in st.generals if x.index == 1000)

    root = tk.Tk()
    root.withdraw()
    root.studio = st
    root.player = FakePlayer()
    root.mods = FakeMods()
    root.reload = lambda: None

    win = DetailWindow(root, {'g': g, 'name': g.name})
    win.withdraw()
    root.update()

    tv = win._trees['A']
    slot = tv.get_children()[0]
    before = tv.item(slot, 'values')
    print('刷新前  槽位=%s  文件=%s' % (before[0], before[2]))

    col = 0
    old = st._row('A', g.row)[col]
    # 换成「当前不是的那一个」，好验证列表确实跟着快照变了。
    # 期待值按 new 实际对应的文件名算，别写死某个编号 ——
    # 这行的内容会跟着语音包/用户改动变，写死必然误报。
    new = 2299 if old != 2299 else 3399
    want = os.path.splitext(st.db.file_of(new))[0]
    st.note_cell('A', g.row, col, new)          # 模拟 _apply 成功后的快照同步
    win.reload()                                 # 模拟 edit_sel 里的 reload()
    root.update()

    after = tv.item(slot, 'values')
    print('刷新后  槽位=%s  文件=%s（期望 %s）' % (after[0], after[2], want))
    ok = after[2] != before[2] and after[2] == want
    print('列表跟着变了:', ok)

    # 还原快照，别把探针值留下
    st.note_cell('A', g.row, col, old)
    win.reload()
    root.update()
    again = tv.item(slot, 'values')
    print('还原后  文件=%s' % again[2])

    win.destroy()
    root.destroy()
    print('\n结论：%s' % ('✔ 替换后列表会刷新' if ok else '✘ 还是不变，继续查'))
    return 0 if ok else 2


if __name__ == '__main__':
    sys.exit(main())
