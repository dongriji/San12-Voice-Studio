# -*- coding: utf-8 -*-
"""「改完自动同步 + 取消二次确认」自检：临时目录 + 伪 Studio，不碰真游戏。

    <带 tkinter 的 python> tools/_e2e_autosync.py
"""
import os
import shutil
import sys
import tempfile
import tkinter as tk

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from core import config  # noqa: E402

OK, BAD = [0], [0]


def chk(name, cond, extra=''):
    if cond:
        OK[0] += 1
        print('  [OK] %s %s' % (name, extra))
    else:
        BAD[0] += 1
        print('  [FAIL] %s %s' % (name, extra))


TMP = tempfile.mkdtemp(prefix='s12as_')
VOICE = os.path.join(TMP, 'SND', 'VOICE')
for s in ('Battle', 'Strategy'):
    os.makedirs(os.path.join(VOICE, s))
_real_v, _real_d = config.voice_dir, config.DATA_DIR
config.voice_dir = lambda which='': os.path.join(VOICE, which) if which else VOICE
config.DATA_DIR = os.path.join(TMP, 'data')
os.makedirs(config.DATA_DIR)
shutil.copy2(os.path.join(_real_d, 'number_names.json'),
             os.path.join(config.DATA_DIR, 'number_names.json'))
from core import catalog  # noqa: E402
catalog._name_cache = None

CALLS = {'apply': 0, 'rebuild': 0, 'apply_one': 0, 'apply_batch': 0,
         'plan_batch': 0, 'askyesno': 0}


class FakeApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.withdraw()
        self.player = type('P', (), {'play': lambda s, p: (True, 'ok')})()
        self.studio = type('S', (), {'proc': object()})()
        self.mods = None
        self._num_win = None
        from ui import app as A
        self.open_voicewin = lambda num=None: A.App.open_voicewin(self, num)
        self.refresh_names = lambda: None

    def rebuild_studio(self, done=None):
        CALLS['rebuild'] += 1


app = FakeApp()
try:
    from ui import voicewin as W

    # ---- 全部外部副作用打桩 ----
    W.messagebox.askyesno = lambda *a, **k: (_ for _ in ()).throw(
        AssertionError('不该再弹二次确认'))
    W.messagebox.showerror = lambda *a, **k: None
    W.messagebox.showinfo = lambda *a, **k: None
    W.sndenc.available = lambda: True
    W.patchmod.Patch = lambda proc: type('P', (), {})()
    W.voicelink.apply = lambda st, num, pt, modstore=None, log=None: (
        CALLS.__setitem__('apply', CALLS['apply'] + 1) or
        {'row': 403, 'num': num, 'files': 1, 'registered': 1,
         'planned': 2, 'done': 2, 'bad': [], 'skip': 1})
    W.V.apply_one = lambda num, prefix, var, path: (
        CALLS.__setitem__('apply_one', CALLS['apply_one'] + 1) or
        {'kind': 'add', 'filename': 'B_OK_403_01.g1l', 'codec': 'Ogg',
         'duration': 1.2, 'rate': 48000, 'channels': 1})
    W.V.apply_batch = lambda hit, progress=None: (
        CALLS.__setitem__('apply_batch', CALLS['apply_batch'] + 1) or
        ([('B_OK_403_01.g1l', {'kind': 'add'})], []))
    W.V.plan_batch = lambda num, paths: (
        CALLS.__setitem__('plan_batch', CALLS['plan_batch'] + 1) or
        ([('fake', os.path.join(TMP, 'a.mp3'))], [], []))

    win = W.VoiceWindow(app, '403')
    win.update()

    print('\n==== 1. 按钮与文案 ====')
    chk('没有「同步到游戏」按钮', not hasattr(win, 'btn_sync'))
    chk('有 _auto_sync / rescan',
        all(hasattr(win, x) for x in ('_auto_sync', 'rescan')))
    chk('没有 sync_game', not hasattr(win, 'sync_game'))
    chk('顶部说明写了自动同步',
        '自动同步' in win.winfo_children()[1].cget('text'))

    print('\n==== 2. 单条替换：选文件即替换 ====')
    W.filedialog.askopenfilename = lambda **k: os.path.join(TMP, 'a.mp3')
    first = win.tree.get_children()[0]
    win.tree.selection_set(first)
    win.update()
    win.replace_one()
    win.update()
    chk('apply_one 直接执行', CALLS['apply_one'] == 1, str(CALLS['apply_one']))
    chk('没弹二次确认', CALLS['askyesno'] == 0)
    chk('改完自动同步', CALLS['apply'] == 1, str(CALLS['apply']))
    chk('同步后重建 studio', CALLS['rebuild'] >= 1, str(CALLS['rebuild']))
    txt = win.lbl_info.cget('text')
    chk('结果里含自动同步', '自动同步' in txt, txt)

    print('\n==== 3. 批量导入：选文件即导入 ====')
    W.filedialog.askopenfilenames = lambda **k: [os.path.join(TMP, 'a.mp3')]
    win.batch(files=True)
    win.update()
    chk('apply_batch 直接执行', CALLS['apply_batch'] == 1,
        str(CALLS['apply_batch']))
    chk('批量也没弹确认', CALLS['askyesno'] == 0)
    chk('批量后自动同步', CALLS['apply'] == 2, str(CALLS['apply']))
    txt = win.lbl_info.cget('text')
    chk('批量结果含未匹配信息或同步', '自动同步' in txt, txt)

    print('\n==== 4. 未连接游戏 / 重新扫描 ====')
    app.studio = None
    msg = win._auto_sync()
    chk('未连接时给提示不抛错', '未连接游戏' in msg, msg)
    n = CALLS['apply']
    win.rescan()
    chk('重新扫描不额外写内存', CALLS['apply'] == n)
    app.studio = type('S', (), {'proc': object()})()
    win.rescan()
    chk('连上后重新扫描会补链', CALLS['apply'] == n + 1,
        str(CALLS['apply']))

    print('\n==== 5. 恢复确认仍保留（破坏性操作） ====')
    src = open(os.path.join(HERE, 'ui', 'voicewin.py'), encoding='utf-8').read()
    chk('恢复选中/恢复全部仍有确认',
        src.count("askyesno(\n                '确认恢复'") >= 1
        and "'确认恢复全部'" in src)

    win.destroy()
    print('\n==== 结果：%d 通过 / %d 失败 ====' % (OK[0], BAD[0]))
finally:
    try:
        app.destroy()
    except Exception:
        pass
    config.voice_dir, config.DATA_DIR = _real_v, _real_d
    catalog._name_cache = None
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if BAD[0] else 0)
