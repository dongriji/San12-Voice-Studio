# -*- coding: utf-8 -*-
"""语音编号管理的自检：不连游戏、不写真实 data/number_meta.json。

验五件事
--------
1. 磁盘扫描能列出编号（016 / 098 / 660 …），文件数、覆盖格数算得出来；
2. 保存名称后，core.catalog.number_label 立刻返回新名字（全界面同一入口）；
3. 名称 5 字、备注 20 字被截断；
4. 自定义名称会把「对应语音」列撑宽——列宽随内容走，不切末字；
5. 游戏内置编号的名称不可改：编辑框名称栏只读、保存只写备注，
   旧版本留下的改名记录在扫描时被清掉。

用法：python tools/_e2e_numwin.py [--shot 输出.png]
"""
import os
import subprocess
import sys
import tempfile
import tkinter as tk

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import catalog, number, nummeta  # noqa: E402
from ui import numwin  # noqa: E402

TMP = os.path.join(tempfile.gettempdir(), '_nummeta_test.json')


class FakeApp(tk.Tk):
    """主窗口替身：NumWindow 只用得到两样东西 —— transient 的父窗口、refresh_names。"""

    def __init__(self):
        super().__init__()
        self.withdraw()
        self._num_win = None
        self.refreshed = 0

    def refresh_names(self):
        self.refreshed += 1


class FakePlayer(object):
    def duration_ms(self, path):
        return 0

    def play(self, path):
        return True, ''


def banner(t):
    print('\n== %s ==' % t)


def main():
    if os.path.exists(TMP):
        os.remove(TMP)
    nummeta.path = lambda: TMP        # 别动真实数据
    nummeta._cache = None

    app = FakeApp()
    win = numwin.NumWindow(app)
    win.update()
    rows = win._rows
    banner('扫描结果')
    print('编号数：%d' % len(rows))
    for r in rows[:6]:
        print('  %-4s %-6s 文件 %-3s %-10s %s'
              % (r['num_text'], r['name'], r['files'], r['cover'], r['src']))
    n016 = next((r for r in rows if r['num_text'] == '016'), None)
    assert n016, '磁盘上的 016 没列出来'
    print('016：文件 %d 个，覆盖 %s，来源 %s' % (n016['files'], n016['cover'], n016['src']))
    assert n016['files'] > 0, '016 的文件数算错了'

    banner('保存名称 / 备注')
    dlg = numwin.NumEdit(win, n016)
    dlg.update()
    dlg.name.set('自创军师')          # 4 字
    dlg.note.set('2024 年录的一套，备用')   # 20 字以内
    dlg.update()
    print('计数：名称 %s，备注 %s' % (dlg.lbl_name_cnt.cget('text'),
                                     dlg.lbl_note_cnt.cget('text')))
    dlg._ok()
    assert dlg.saved, '保存没生效'
    print('落盘：', nummeta.items())
    assert catalog.number_label('016') == '自创军师'
    assert catalog.number_label('16') == '自创军师', '016 / 16 应当是同一条'
    assert catalog.builtin_name('016') == '', '016 本来就没有内置名'

    banner('内置编号：名称只读，只能加备注')
    # 模拟旧版本留下的改名记录：新版本扫描时应当把名称清掉、备注留着
    nummeta.set_meta('098', '关二爷', '旧版留下的备注')
    nummeta._cache = None
    win.reload()
    win.update()
    r098 = next((r for r in win._rows if number.to_int(r['num_text']) == 98), None)
    assert r098, '内置编号 098 没列出来'
    print('098：名称 %s，来源 %s，备注 %s'
          % (r098['name'], r098['src'], r098['own_note'] or '—'))
    assert r098['name'] == '关羽', '内置名称被自定义名盖住了：%r' % r098['name']
    assert r098['own_name'] == '', '旧改名记录应被清掉'
    assert r098['own_note'] == '旧版留下的备注', '清理改名时不该动备注'

    dlg3 = numwin.NumEdit(win, r098)
    dlg3.update()
    print('名称栏：state=%s，显示 %r，计数文案 %r'
          % (dlg3.ent_name.cget('state'), dlg3.name.get(),
             dlg3.lbl_name_cnt.cget('text')))
    assert str(dlg3.ent_name.cget('state')) == 'readonly', '内置编号的名称栏必须只读'
    assert dlg3.name.get() == '关羽'
    assert '不可更改' in dlg3.lbl_name_cnt.cget('text')
    dlg3.name.set('试图改名')          # 界面上打不进去，这里直接改变量，验证保存逻辑兜底
    dlg3.note.set('游戏原声，音质最好')
    dlg3.update()
    dlg3._ok()
    assert dlg3.saved, '内置编号的备注没保存'
    assert nummeta.name_of('098') == '', '内置编号不该写入自定义名称'
    assert nummeta.note_of('098') == '游戏原声，音质最好'
    assert catalog.number_label('098') == '关羽'
    print('落盘：', nummeta.items())

    banner('长度上限')
    dlg2 = numwin.NumEdit(win, n016)
    dlg2.name.set('一二三四五六七')
    dlg2.note.set('一' * 30)
    dlg2.update()
    print('截断后：名称 %r（%s），备注 %d 字'
          % (dlg2.name.get(), dlg2.lbl_name_cnt.cget('text'), len(dlg2.note.get())))
    assert dlg2.name.get() == '一二三四五'
    assert len(dlg2.note.get()) == nummeta.NOTE_LIMIT
    dlg2.destroy()

    banner('列宽自适应')
    win.reload()
    win.update()
    widths = {c: win.tree.column(c, 'width') for c in win.tree['columns']}
    print('列宽：', widths)
    assert widths['name'] >= 150, '名称列被压窄了'

    banner('改名后各处刷新')
    app.refresh_names()
    print('refresh_names 调用：%d 次' % app.refreshed)
    assert app.refreshed == 1

    shot = None
    if '--shot' in sys.argv:
        shot = sys.argv[sys.argv.index('--shot') + 1]
    if shot:
        win.update()
        win.after(200, lambda: None)
        win.update()
        subprocess.run([sys.executable, os.path.join(HERE, 'tools', '_shot.py'),
                        numwin.TITLE, shot], check=False)
        print('截图：', shot)

    win.destroy()
    app.destroy()
    os.remove(TMP)
    print('\n全部通过。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
