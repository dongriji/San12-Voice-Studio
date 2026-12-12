# -*- coding: utf-8 -*-
"""打开「换成别的语音」窗，把它的真实状态打出来：列表几条、有没有默认选中、
「确定替换」点了会走哪条分支。用来查 result=None 的原因。"""
import os
import sys
import tkinter as tk

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import ui.dialogs as D  # noqa: E402
from core import collect  # noqa: E402


class FakePlayer(object):
    def duration_ms(self, p):
        return 0

    def play(self, p):
        return True, ''


def main():
    st = collect.Studio(readonly=True)
    g = next(x for x in st.generals if x.index == 1000)

    root = tk.Tk()
    root.withdraw()
    root.studio = st
    root.player = FakePlayer()

    win = D.DetailWindow(root, {'g': g, 'name': g.name})
    win.withdraw()
    root.update()

    tv = win._trees['A']
    target = 'S_MV_01' if 'S_MV_01' in tv.get_children() else tv.get_children()[9]
    tv.selection_set(target)
    tv.focus(target)
    it = win._item_at('A', target)
    print('目标格 %s col=%s gid=%s file=%s' % (target, it.col, it.gid, it.file))

    win.edit_sel('A')      # 会建 PickDialog，但不会阻塞（不是 wait_window）
    root.update()

    dlg = None
    for w in win.winfo_children():
        if isinstance(w, D.PickDialog):
            dlg = w
    if dlg is None:
        print('没找到 PickDialog —— edit_sel 可能在更早就 return 了')
        return 1

    dlg.deiconify()
    dlg.lift()
    dlg.update()

    print('窗口尺寸:', dlg.winfo_width(), 'x', dlg.winfo_height())
    print('模式:', dlg.mode.get())
    print('类别:', dlg.cat_var.get())
    print('列表条数:', dlg.lst.size())
    if dlg.lst.size():
        print('前 3 条:', [dlg.lst.get(i) for i in range(min(3, dlg.lst.size()))])
    print('当前选中(默认):', dlg.lst.curselection())
    print('列表状态:', str(dlg.lst['state']))
    print('信息栏:', repr(dlg.info.get()))
    print('btn_ok 是否可见:', dlg.btn_ok.winfo_ismapped(),
          '位置', dlg.btn_ok.winfo_rootx(), dlg.btn_ok.winfo_rooty(),
          '尺寸', dlg.btn_ok.winfo_width(), 'x', dlg.btn_ok.winfo_height())

    # 模拟用户：不选任何一条，直接点「确定替换」
    dlg.lst.selection_clear(0, 'end')
    dlg._ok()
    print('不选就点确定 -> result=%r  info=%r' % (dlg.result, dlg.info.get()[:40]))

    # 搜索「289」（诸葛亮）：跨类别能不能找到
    dlg.kw.set('289')
    dlg._fill_list()
    dlg.update()
    print('搜 289 -> %d 条：%s' % (len(dlg._rows),
                                  [dlg.lst.get(i) for i in range(min(3, dlg.lst.size()))]))
    if dlg.lst.size():
        dlg.lst.selection_clear(0, 'end')
        dlg.lst.selection_set(0)
        dlg.lst.activate(0)
        dlg.update()
        dlg._ok()
        print('选中后点确定 -> result=%r（2299 才是诸葛亮那条）' % dlg.result)
    else:
        print('搜 289 没结果 —— 有问题')

    root.after(400, root.destroy)
    try:
        root.mainloop()
    except Exception:
        pass
    return 0


if __name__ == '__main__':
    sys.exit(main())
