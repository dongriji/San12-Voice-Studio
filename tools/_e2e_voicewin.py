# -*- coding: utf-8 -*-
"""语音文件窗口 UI 自检（不碰真实游戏目录，不弹文件对话框）。

    <带 tkinter 的 python> tools/_e2e_voicewin.py
"""
import os
import sys
import tempfile
import tkinter as tk

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from core import config, voiceedit as V

OK, BAD = [0], [0]


def chk(name, cond, extra=''):
    if cond:
        OK[0] += 1
        print('  [OK] %s %s' % (name, extra))
    else:
        BAD[0] += 1
        print('  [FAIL] %s %s' % (name, extra))


class FakeApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.withdraw()
        self.player = type('P', (), {'play': lambda s, p: (True, 'ok')})()
        self._num_win = None
        from ui import app as A
        self.open_voicewin = lambda num=None: A.App.open_voicewin(self, num)
        self.refresh_names = lambda: None


TMP = tempfile.mkdtemp(prefix='s12vw_')
VOICE = os.path.join(TMP, 'SND', 'VOICE')
for s in ('Battle', 'Strategy'):
    os.makedirs(os.path.join(VOICE, s))
_real_v, _real_d = config.voice_dir, config.DATA_DIR
config.voice_dir = lambda which='': os.path.join(VOICE, which) if which else VOICE
config.DATA_DIR = os.path.join(TMP, 'data')
os.makedirs(config.DATA_DIR)
# catalog.number_names() 从 config.DATA_DIR 读种子，临时目录里也铺一份，
# 否则编号下拉会是空的（真实环境的种子不能被测试改掉）。
import shutil
shutil.copy2(os.path.join(_real_d, 'number_names.json'),
             os.path.join(config.DATA_DIR, 'number_names.json'))
from core import catalog
catalog._name_cache = None

app = FakeApp()
try:
    from ui import voicewin as W
    from ui.numwin import NumWindow

    print('\n==== 1. 编号下拉与窗口构造 ====')
    opts = W.number_options()
    chk('编号下拉非空', len(opts) > 40, '%d 项' % len(opts))
    chk('含内置 098', any(n == '098' for n, _ in opts))
    win = W.VoiceWindow(app, '403')
    win.update()
    chk('窗口标题', win.title() == '编号语音文件')
    chk('当前编号 403', win._cur_num() == '403', win._cur_num())
    chk('列出 145 格', len(win._slots) == len(V.slot_template()),
        '%d' % len(win._slots))
    chk('全是缺失（临时目录）',
        all(s.state == '缺失' for s in win._slots))
    chk('树里有 145 行', len(win.tree.get_children()) == 145,
        str(len(win.tree.get_children())))
    chk('列含文件名/状态/来源',
        set(win.tree['columns']) >= {'file', 'state', 'src'})
    chk('试听按钮禁用（无文件）', str(win.btn_play['state']) == 'disabled')
    chk('替换为按钮禁用（未选中）', str(win.btn_one['state']) == 'disabled')
    chk('恢复选中禁用', str(win.btn_restore['state']) == 'disabled')

    print('\n==== 2. 选中 / 过滤 / 切换编号 ====')
    first = win.tree.get_children()[0]
    win.tree.selection_set(first)
    win.update()
    chk('选中一条后「替换为音频」可用',
        str(win.btn_one['state']) == 'normal')
    win.kw.set('B_SP')
    win._fill()
    win.update()
    n = len(win.tree.get_children())
    chk('查找 B_SP 命中 10 条', n == 10, str(n))
    win.kw.set('')
    win.only.set('只看缺失')
    win._fill()
    chk('只看缺失 145 条', len(win.tree.get_children()) == 145)
    win.only.set('全部')
    win._fill()
    # 切到另一个编号
    win.cb_num.set('016')
    win.num.set('016')
    win.reload()
    win.update()
    chk('切到 016', win._cur_num() == '016')
    chk('切号后仍列 145 格', len(win._slots) == 145)

    print('\n==== 3. 改动登记反映到界面（模拟，不写游戏目录）====')
    # 只造登记 + 一个假 g1l，验证「已改/新增」标记与按钮状态
    from core import sndenc
    import shutil
    src = os.path.join(TMP, 'a.g1l')
    # 用真实的一个 g1l 当内容来源（只读复制）
    real = os.path.join(_real_v('Battle'), 'B_SP_403_01.g1l')
    if os.path.isfile(real):
        shutil.copy2(real, src)
    else:
        open(src, 'wb').write(b'_L1G' + b'\0' * 60)
    bk = os.path.join(V.backup_dir(), 'Battle')
    os.makedirs(bk, exist_ok=True)
    shutil.copy2(src, os.path.join(bk, 'B_OP_016_01.g1l'))
    shutil.copy2(src, os.path.join(VOICE, 'Battle', 'B_OP_016_01.g1l'))
    shutil.copy2(src, os.path.join(VOICE, 'Battle', 'B_SP_016_09.g1l'))
    V._save({'B_OP_016_01.g1l': {'kind': 'replace', 'num': '016',
                                 'sub': 'Battle',
                                 'backup': 'Battle/B_OP_016_01.g1l',
                                 'src': 'x.wav', 'time': 't'},
             'B_SP_016_09.g1l': {'kind': 'add', 'num': '016',
                                 'sub': 'Battle', 'backup': '',
                                 'src': 'y.mp3', 'time': 't'}})
    win.reload()
    win.update()
    states = {s.filename: s.state for s in win._slots}
    chk('替换过 -> 已改', states['B_OP_016_01.g1l'] == '已改')
    chk('新增的 -> 新增', states['B_SP_016_09.g1l'] == '新增')
    chk('edit_count(016)=2', V.edit_count('016') == 2)
    chk('计数栏显示改动',
        '本工具改动 2' in win.lbl_count.cget('text'), win.lbl_count.cget('text'))
    win.tree.selection_set('B_OP_016_01.g1l')
    win.update()
    chk('已改行可恢复', str(win.btn_restore['state']) == 'normal')
    chk('已有文件可试听', str(win.btn_play['state']) == 'normal')
    win.only.set('只看改动')
    win._fill()
    chk('只看改动 2 条', len(win.tree.get_children()) == 2)
    win.only.set('全部')
    win._fill()

    print('\n==== 4. 编号管理窗口入口 ====')
    nw = NumWindow(app)
    nw.update()
    chk('编号管理有「改动」列', 'edited' in nw.tree['columns'])
    chk('有「语音文件…」按钮', hasattr(nw, 'btn_voice'))
    sel = nw.tree.get_children()
    chk('编号列表非空', len(sel) > 0, str(len(sel)))
    win.destroy()
    nw.destroy()
    print('\n==== 结果：%d 通过 / %d 失败 ====' % (OK[0], BAD[0]))
finally:
    try:
        app.destroy()
    except Exception:
        pass
    config.voice_dir, config.DATA_DIR = _real_v, _real_d
    import shutil
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if BAD[0] else 0)
