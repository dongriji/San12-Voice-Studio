# -*- coding: utf-8 -*-
"""主窗口：武将列表 + 搜索 + 详情入口。

设计取舍
--------
主表默认只显示「摘要列」（姓名/编号/行号/三类语音的配置数/技能数/缺失），
双击某个武将后弹窗里才把 68 个格 + 技能池逐条铺开显示文件名。
原因：68 列铺在主表里横向滚动没人看得下去，而"完整列举每个语音对应哪个文件"
在弹窗里能一屏看完，还能每格单独试听。

想一屏看全的场合，勾选工具条上的「显示全部列」，主表会展开成 68 列。
"""
import os
import queue
import tkinter as tk
from tkinter import ttk

from core import (audio, catalog, collect, config, hanzi, mem as M, mods,
                  slots as S, watch)
from ui import bg

TITLE = '三国志12威力加强版武将声音修改工具'
AUTHOR = '作者：B站 诛仙万古恨'


def build_tag():
    """这一份程序的构建时间（MMDD-HHMM），显示在标题栏。

    吃过一次亏：exe 文件更新了，但用户开着的是更新前启动的那个窗口，
    代码还是旧的，表现成「修了还是不行」。标题里带上时间就没得争了 ——
    frozen 时取 exe 自己的 mtime，源码运行时取 app.py 的 mtime。
    """
    import os
    import sys
    import time
    p = sys.executable if getattr(sys, 'frozen', False) else os.path.abspath(__file__)
    try:
        return time.strftime('%m%d-%H%M', time.localtime(os.path.getmtime(p)))
    except Exception:
        return '????'


FONT = ('Microsoft YaHei UI', 9)
FONT_B = ('Microsoft YaHei UI', 9, 'bold')
FONT_T = ('Microsoft YaHei UI', 13, 'bold')
FONT_A = ('Microsoft YaHei UI', 9)

COL_TEXT = '#1f2328'
COL_DIM = '#6b7280'
COL_BAD = '#c0392b'
COL_OK = '#1a7f37'
COL_AUTHOR = '#8a5a00'
COL_GUARD = '#1f6feb'      # 守护状态用蓝色，和绿色的「已连接」区分开


def apply_icon(win):
    """给窗口装图标。

    Windows 上优先用 .ico + iconbitmap(default=…)：
    系统会按场景自己挑 16/24/32/48/256 那一帧，标题栏、任务栏、
    Alt+Tab 都清晰，不用我们手动缩放。
    iconphoto 是给 .ico 缺失时兜底用的，它会覆盖 iconbitmap，
    所以两者只能二选一，别都调。
    """
    ico = config.ICON_ICO
    ok = False
    if os.path.exists(ico):
        try:
            win.iconbitmap(default=ico)
            ok = True
        except tk.TclError:
            pass
    if not ok:
        try:
            names = [f for f in os.listdir(config.ICON_PNG_DIR) if f.endswith('.png')]
            n = max(int(f[5:-4]) for f in names)
            img = tk.PhotoImage(file=os.path.join(config.ICON_PNG_DIR, 'icon_%d.png' % n))
            win.iconphoto(True, img)
            win._icon_img = img          # 别让 GC 回收，否则图标变空白
            ok = True
        except Exception:
            return False
    _set_icon_api(win, ico)
    return ok


def _set_icon_api(win, ico):
    """再补一刀：把 48/32 px 的帧显式塞给窗口。

    iconbitmap 给的是「类图标」，任务栏在 125%/150% 缩放下会去要更大的帧，
    拿不到就把 32 硬放大，边缘会糊。这里用 LoadImage 按尺寸取出对应帧，
    通过 WM_SETICON 挂到窗口上，Alt+Tab 和任务栏就用得上原生的 48 px。
    """
    if not os.path.exists(ico):
        return
    try:
        import ctypes
        u = ctypes.windll.user32
        u.LoadImageW.restype = ctypes.c_void_p
        u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint,
                                 ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                   ctypes.c_void_p, ctypes.c_void_p]
        u.GetParent.argtypes = [ctypes.c_void_p]
        win.update_idletasks()
        hwnd = u.GetParent(win.winfo_id())
        if not hwnd:
            return
        IMAGE_ICON, LR_LOADFROMFILE = 1, 0x10
        WM_SETICON, ICON_BIG, ICON_SMALL = 0x0080, 1, 0
        keep = []
        for which, px in ((ICON_BIG, 48), (ICON_SMALL, 16)):
            h = u.LoadImageW(None, ico, IMAGE_ICON, px, px, LR_LOADFROMFILE)
            if h:
                u.SendMessageW(hwnd, WM_SETICON, which, h)
                keep.append(h)
        win._icon_handles = keep        # 句柄要留着，销毁了图标就没了
    except Exception:
        pass


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('%s   ·   %s' % (TITLE, build_tag()))
        self.geometry('1320x820')
        self.minsize(900, 560)
        apply_icon(self)
        self.player = audio.Player()
        self.mods = mods.Mods()
        self.cfg = config.load_config()
        self._busy = False
        self.studio = None
        self.rows = []            # 表格数据
        self.shown = []           # 当前过滤后的
        self._absent = []         # 登记过、但这次内存里没有的自建武将名
        self.show_all_cols = tk.BooleanVar(value=False)
        self.auto_replay = tk.BooleanVar(value=bool(self.cfg.get('auto_replay', True)))
        self.keyword = tk.StringVar()
        self.status = tk.StringVar(value='正在连接游戏…')
        # 已打开的武将编辑窗口：{武将 index: DetailWindow}。
        # 同一个武将再点「详情」就切到已有窗口，不叠新窗口（曾经能叠出好几层，
        # 两个窗口同时改同一行、列表还各读各的，很容易互相打架）。
        self._detail_wins = {}

        # 读档守护：后台线程盯「游戏重开」和「声型被存档盖回」，自动重放。
        # 它只读内存，不碰控件 —— 消息全走这条队列，由主线程轮询取。
        self._guard_msgs = queue.Queue()
        self.guard = watch.Watcher(log=self._guard_log)
        self.guard.enabled = bool(self.auto_replay.get())

        self._build()
        self.after(60, self.connect)
        self.guard.start()          # 立刻起，首次采样会等界面忙完（suspended）
        self.after(260, self._guard_poll)

    # ---------------- 对外的小接口（给补丁窗口用） ----------------
    def ensure_proc(self):
        """拿一个可写句柄。已经连着游戏就复用，否则新开一个。"""
        if self.studio:
            return self.studio.proc
        return M.Proc(readonly=False)

    def rebuild_studio(self, done=None):
        """补丁装完之后必须重读一次四张表：表地址和行数都变了。

        不重建的话，界面还按「24 行 / 45 行」在算，45 以上的槽位根本看不见。
        读表放后台，完事回主线程渲染；调用方要等界面到位就传 done。
        """
        if self._busy:
            # 已经有任务在跑（连接 / 刷新 / 上一次重建），等它收尾再来
            n = getattr(self, '_rb_wait', 0)
            if n < 40:
                self._rb_wait = n + 1
                self.after(150, lambda: self.rebuild_studio(done))
                return True
        self._rb_wait = 0

        def work():
            st = collect.Studio(readonly=False)
            rows, miss, absent = self._build_rows(st)
            return st, rows, miss, absent

        def ok(res):
            st, rows, _miss, absent = res
            self.studio = st
            self.rows = rows
            self._show_absent(absent)
            self.lbl_game.configure(
                text='已连接 %s (pid %d)' % (config.EXE_NAME, st.proc.pid),
                foreground=COL_OK)
            self.apply_filter()
            self.refresh_open_details()
            self.refresh_numwin()
            self.status.set('表格已重读：共 %d 位武将。%s%s'
                            % (len(rows), self._offline_note(),
                               self._absent_hint(absent)))
            if done:
                done()

        def bad(e, tb):
            self.studio = None
            self.lbl_game.configure(text='连接失败', foreground=COL_BAD)
            self.status.set('重建数据失败：%s' % e)
            from core import crashlog
            crashlog.log(tb)
            if done:
                done()

        bg.Task(work, ok, bad).start(self)
        return True

    def number_label(self, num_text):
        return catalog.number_label(num_text)

    # ---------------- 读档守护 ----------------
    def _guard_log(self, msg, tag=None):
        """守护线程调这个。只入队 —— 后台线程碰控件会崩，一个字都不许改。"""
        self._guard_msgs.put((msg, tag))

    def _guard_poll(self):
        """主线程每 260ms 取一次守护的消息和事件。"""
        try:
            while True:
                kind, payload = self.guard.events.get_nowait()
                self._guard_event(kind, payload)
        except queue.Empty:
            pass
        try:
            while True:
                msg, tag = self._guard_msgs.get_nowait()
                self._guard_msg(msg, tag)
        except queue.Empty:
            pass
        try:
            self.after(260, self._guard_poll)
        except Exception:
            pass

    def _guard_msg(self, msg, tag=None):
        self.status.set(msg)
        win = getattr(self, '_patch_win', None)
        if win is not None:
            try:
                if win.winfo_exists():
                    win.log_bg(msg, tag)
            except Exception:
                pass

    def _guard_event(self, kind, payload):
        if kind == 'replayed':
            reason, msg = payload
            if self.guard.redos:
                self._guard_state('已重放 %d 次' % self.guard.redos, COL_GUARD)
            else:
                self._guard_state('监听中', COL_GUARD)
            head = '读档已自动重放' if reason == '读档' else '守护已就绪，配置已重放'
            # 重放改了声型，主表的「语音行」列要跟着变
            self.rebuild_studio(
                done=lambda: self.status.set('%s：%s' % (head, msg)))
        elif kind == 'relaunch':
            self._guard_state('重连中', COL_GUARD)
            self.status.set('检测到游戏重开，正在补齐补丁…')
        elif kind == 'table':
            # 自建武将区（1000..1228）被填上或清空：进/出「登錄新武將」名单、
            # 或者刚读了个档。列表得跟着重读，否则用户以为人丢了。
            names = payload or ()
            if names:
                tail = '自建武将已读出：%s' % '、'.join(names[:4])
                if len(names) > 4:
                    tail += ' 等 %d 位' % len(names)
            else:
                tail = '自建武将被游戏清空了（多半退出了「登錄新武將」名单）'
            self.rebuild_studio(done=lambda: self.status.set(tail + '，列表已刷新。'))
        elif kind == 'lost':
            self._guard_state('待机', COL_DIM)
            self.lbl_game.configure(text='游戏已退出', foreground=COL_BAD)
        elif kind == 'error':
            self._guard_state('出错', COL_BAD)

    def _guard_state(self, text, color=COL_DIM):
        try:
            self.lbl_guard.configure(text='守护：%s' % text, foreground=color)
        except Exception:
            pass

    def set_guard(self, on):
        """开关自动重放，并记住选择。"""
        on = bool(on)
        try:
            self.auto_replay.set(on)
        except Exception:
            pass
        self.guard.enabled = on
        self.cfg['auto_replay'] = on
        try:
            config.save_config(self.cfg)
        except Exception:
            pass
        self._guard_state('开' if on else '关', COL_GUARD if on else COL_DIM)
        self.status.set('读档后自动重放已%s。' % ('打开' if on else '关闭'))

    def report_callback_exception(self, exc, val, tb):
        """Tk 回调里的异常默认只往 stderr 打，pythonw 下等于丢掉。

        这里改成落盘 + 弹一次提示，不然某个按钮点了没反应时完全无从排查。
        """
        import traceback

        from core import crashlog
        crashlog.log(''.join(traceback.format_exception(exc, val, tb)))
        crashlog.alert_once(
            '%s: %s' % (exc.__name__, val),
            '界面操作出错',
            '%s: %s\n\n完整信息已写入：\n%s' % (exc.__name__, val, crashlog.LOG),
        )

    # ---------------- 界面骨架 ----------------
    def _build(self):
        style = ttk.Style(self)
        try:
            style.theme_use('vista')
        except tk.TclError:
            pass
        style.configure('Treeview', font=FONT, rowheight=24)
        style.configure('Treeview.Heading', font=FONT_B)
        style.configure('TLabel', font=FONT)
        style.configure('TButton', font=FONT)
        style.configure('TCheckbutton', font=FONT)

        top = ttk.Frame(self, padding=(10, 8))
        top.pack(fill='x')

        ttk.Label(top, text=TITLE, font=FONT_T).pack(side='left')
        ttk.Label(top, text=AUTHOR, font=FONT_A,
                  foreground=COL_AUTHOR).pack(side='left', padx=(12, 0))

        self.btn_refresh = ttk.Button(top, text='刷新', width=8, command=self.reload)
        self.btn_refresh.pack(side='right', padx=(6, 0))
        self.btn_reset = ttk.Button(top, text='恢复全部为默认', width=16,
                                    command=self.reset_all)
        self.btn_reset.pack(side='right', padx=(6, 0))
        ttk.Checkbutton(top, text='显示全部列', variable=self.show_all_cols,
                        command=self.rebuild_columns).pack(side='right', padx=(6, 0))
        self.btn_patch = ttk.Button(top, text='补丁与语音包…', width=15,
                                    command=self.open_patch)
        self.btn_patch.pack(side='right', padx=(6, 0))
        # 自定义编号的名称 / 备注。只依赖磁盘扫描，不连游戏也能用。
        self.btn_nums = ttk.Button(top, text='编号管理…', width=11,
                                   command=self.open_numwin)
        self.btn_nums.pack(side='right', padx=(6, 0))
        # 编号下的语音文件：替换 / 新增 / 试听 / 恢复，同样只依赖磁盘扫描。
        self.btn_voice = ttk.Button(top, text='语音文件…', width=11,
                                    command=self.open_voicewin)
        self.btn_voice.pack(side='right', padx=(6, 0))
        # 读档守护的开关。默认开着 —— 玩这游戏就是反复读档，
        # 每次手动点「重放我的配置」纯属折磨。
        ttk.Checkbutton(top, text='读档自动重放', variable=self.auto_replay,
                        command=lambda: self.set_guard(self.auto_replay.get())
                        ).pack(side='right', padx=(6, 0))

        bar = ttk.Frame(self, padding=(10, 0, 10, 8))
        bar.pack(fill='x')
        ttk.Label(bar, text='搜索').pack(side='left')
        ent = ttk.Entry(bar, textvariable=self.keyword, width=28)
        ent.pack(side='left', padx=(6, 6))
        ent.bind('<KeyRelease>', lambda e: self.apply_filter())
        ttk.Label(bar, text='（简繁都可，输入 098 也能按编号搜）',
                  foreground=COL_DIM).pack(side='left')
        self.lbl_count = ttk.Label(bar, text='')
        self.lbl_count.pack(side='right')

        # 自建武将没被游戏加载时的常驻提示条。平时 pack_forget 不占位置，
        # 不能塞状态栏 —— 那条会被守护的「已重放」消息刷掉。
        self.lbl_warn = ttk.Label(self, text='', foreground=COL_AUTHOR,
                                  background='#fff8e1', anchor='w',
                                  wraplength=940, padding=(12, 5))

        wrap = ttk.Frame(self, padding=(10, 0))
        wrap.pack(fill='both', expand=True)
        self._wrap = wrap
        self.tree = ttk.Treeview(wrap, show='headings', selectmode='browse')
        ys = ttk.Scrollbar(wrap, orient='vertical', command=self.tree.yview)
        xs = ttk.Scrollbar(wrap, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        ys.grid(row=0, column=1, sticky='ns')
        xs.grid(row=1, column=0, sticky='ew')
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.tree.bind('<Double-1>', self.open_detail)
        self.tree.bind('<Return>', self.open_detail)
        self.tree.tag_configure('bad', foreground=COL_BAD)
        self.tree.tag_configure('custom', foreground='#7a4ecd')

        sb = ttk.Frame(self, padding=(10, 6))
        sb.pack(fill='x')
        ttk.Label(sb, textvariable=self.status, foreground=COL_DIM).pack(side='left')
        self.lbl_game = ttk.Label(sb, text='', foreground=COL_DIM)
        self.lbl_game.pack(side='right')
        # 守护状态：待机 / 监听中 / 已重放 N 次 / 关
        self.lbl_guard = ttk.Label(sb, text='守护：启动中', foreground=COL_DIM)
        self.lbl_guard.pack(side='right', padx=(0, 12), before=self.lbl_game)
        # 转圈条：证明确实还在干活。没有它，长任务期间窗口一片死寂，
        # 用户会以为程序挂了去点右上角的叉。空闲时收起来，免得留个绿块在状态栏。
        self.pb = ttk.Progressbar(sb, mode='indeterminate', length=120)
        self.pb.pack(side='right', padx=(0, 12), before=self.lbl_guard)
        self.pb.pack_forget()

        self.rebuild_columns()

    # ---------------- 忙闲 ----------------
    def _set_busy(self, text=None):
        """占住/放开界面。text 非空表示正在忙，会同时禁用会重入的按钮。"""
        self._busy = bool(text)
        # 界面在读写内存时，守护别插队 —— 两边同时挂起游戏线程会互相卡住
        try:
            if self._busy and not getattr(self, '_held', False):
                self.guard.hold()
                self._held = True
            elif not self._busy and getattr(self, '_held', False):
                self.guard.release()
                self._held = False
        except Exception:
            pass
        state = 'disabled' if self._busy else 'normal'
        for b in (getattr(self, 'btn_refresh', None),
                  getattr(self, 'btn_reset', None),
                  getattr(self, 'btn_patch', None),
                  getattr(self, 'btn_nums', None)):
            if b is not None:
                try:
                    b.configure(state=state)
                except Exception:
                    pass
        try:
            self.configure(cursor='watch' if self._busy else '')
        except Exception:
            pass
        if self._busy:
            self.status.set(text)
            self.pb.pack(side='right', padx=(0, 12), before=self.lbl_guard)
            self.pb.start(14)
        else:
            self.pb.stop()
            try:
                self.pb.pack_forget()
            except Exception:
                pass

    def rebuild_columns(self):
        if self.show_all_cols.get():
            cols = [('name', '姓名(简)', 92), ('num', '编号', 60), ('row', '行', 46)]
            for tag, label, specs in S.GROUPS:
                for _c, nm, use in specs:
                    cols.append(('%s%d' % (tag, _c), '%s·%s' % (label, use), 150))
            cols.append(('sp', '技能文件池', 260))
        else:
            cols = [('name', '姓名(简)', 110), ('num', '编号', 66), ('row', '语音行', 60),
                    ('via', '来源', 94), ('a', '内政', 76), ('b', '战场', 70),
                    ('c', '单挑', 70), ('sp', '技能', 62), ('miss', '缺失', 56)]
        self.tree.configure(columns=[c[0] for c in cols])
        for key, title, width in cols:
            self.tree.heading(key, text=title,
                              command=lambda k=key: self.sort_by(k))
            self.tree.column(key, width=width, anchor='w', stretch=False)
        self._cols = cols
        self.apply_filter()

    # ---------------- 连接 ----------------
    def connect(self):
        """连游戏 + 读表 + 算主表。

        全部放后台：这一步原先在主线程里要跑 7 秒多，窗口会被 Windows
        标成「未响应」，用户只能强关。
        """
        if self._busy:
            return
        self._set_busy('正在读取游戏数据…')
        bg.Task(self._work_connect, self._done_connect, self._fail_connect).start(self)

    def _work_connect(self):
        st = collect.Studio(readonly=False)
        applied, skipped = self.mods.apply_to(st)
        rows, miss, absent = self._build_rows(st)
        return st, applied, skipped, rows, miss, absent

    def _done_connect(self, res):
        self._set_busy()
        st, applied, skipped, rows, miss, absent = res
        self._applied = (applied, skipped)
        self.studio = st
        self.rows = rows
        self._show_absent(absent)
        self.lbl_game.configure(
            text='已连接 %s (pid %d)' % (config.EXE_NAME, st.proc.pid),
            foreground=COL_OK)
        if self.guard.enabled:
            self._guard_state('监听中', COL_GUARD)
        self.apply_filter()
        tail = ('双击任意武将可查看并试听它的每一条语音。' +
                self._offline_note() + self._absent_hint(absent))
        if applied or skipped:
            self.status.set('已自动恢复上次的 %d 处改动%s。%s'
                            % (applied,
                               '，%d 处跳过' % len(skipped) if skipped else '',
                               tail))
        else:
            self.status.set('共 %d 位武将，其中文件缺失 %d 处。%s' % (len(rows), miss, tail))

    def _fail_connect(self, e, tb):
        self._set_busy()
        self.studio = None
        if isinstance(e, M.GameNotRunning):
            self.lbl_game.configure(text='未连接', foreground=COL_BAD)
            self.status.set(str(e))
            self._offer_retry()
        elif isinstance(e, OSError):
            self.lbl_game.configure(text='连接失败', foreground=COL_BAD)
            self.status.set('%s' % (e[1] if len(e) > 1 else e))
            self._offer_retry()
        else:
            from core import crashlog
            crashlog.log(tb)
            self.lbl_game.configure(text='连接失败', foreground=COL_BAD)
            self.status.set('读取游戏数据失败：%s' % e)
            self._offer_retry()

    def _offer_retry(self):
        if getattr(self, '_retry_win', None) and self._retry_win.winfo_exists():
            return
        w = tk.Toplevel(self)
        self._retry_win = w
        w.title('需要先启动游戏')
        w.resizable(False, False)
        w.transient(self)
        f = ttk.Frame(w, padding=18)
        f.pack(fill='both', expand=True)
        ttk.Label(f, text='没有连接到《三国志12 PK》', font=FONT_B).pack(anchor='w')
        ttk.Label(f, text='本工具直接读写游戏内存，请先启动游戏并进入游戏内\n'
                          '（进入剧本或武将编辑界面均可），再点击下方按钮。',
                  foreground=COL_DIM, justify='left').pack(anchor='w', pady=(6, 12))
        row = ttk.Frame(f)
        row.pack(anchor='w')
        ttk.Button(row, text='重新连接', command=lambda: (w.destroy(), self.connect())
                   ).pack(side='left')
        ttk.Button(row, text='退出', command=self.destroy).pack(side='left', padx=(8, 0))
        w.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() - w.winfo_width()) // 2
        y = self.winfo_y() + 120
        w.geometry('+%d+%d' % (max(0, x), max(0, y)))

    # ---------------- 补丁窗口 ----------------
    def open_patch(self):
        from ui.patchwin import PatchWindow
        win = getattr(self, '_patch_win', None)
        if win is not None and win.winfo_exists():
            win.lift()
            win.focus_set()
            return
        self._patch_win = PatchWindow(self)

    # ---------------- 编号管理窗口 ----------------
    def open_numwin(self):
        """语音编号管理：给自定义编号补名称 / 备注。单实例，重复点就切过去。"""
        from ui.numwin import NumWindow
        win = getattr(self, '_num_win', None)
        if win is not None and win.winfo_exists():
            win.deiconify()
            win.lift()
            try:
                win.focus_force()
            except Exception:
                pass
            win.reload()
            return win
        self._num_win = NumWindow(self)
        return self._num_win

    def open_voicewin(self, num_text=None):
        """编号语音文件：单实例，重复点就切过去（可指定跳到哪个编号）。"""
        from ui.voicewin import VoiceWindow
        win = getattr(self, '_voice_win', None)
        if win is not None and win.winfo_exists():
            if num_text:
                win._reload_options(num_text)
            win.reload()
            win.deiconify()
            win.lift()
            try:
                win.focus_force()
            except Exception:
                pass
            return win
        self._voice_win = VoiceWindow(self, num_text)
        return self._voice_win

    def refresh_names(self):
        """编号名称改动后，把各处显示名字的界面刷一遍。

        名称只在 core.catalog.number_label 里解析，所以各界面重读一次数据
        就会拿到新名字；开着却没刷的窗口会一直显示旧名称，看起来像没保存成功。
        """
        self.refresh_open_details()
        self.refresh_numwin()
        win = getattr(self, '_patch_win', None)
        if win is not None and win.winfo_exists():
            try:
                win.refresh_names()
            except Exception:
                pass

    def refresh_numwin(self):
        win = getattr(self, '_num_win', None)
        if win is not None and win.winfo_exists():
            try:
                win.refresh_from_app()
            except Exception:
                pass
        vw = getattr(self, '_voice_win', None)
        if vw is not None and vw.winfo_exists():
            try:
                vw.refresh_from_app()
            except Exception:
                pass

    # ---------------- 数据 ----------------
    def reload(self, first=False):
        if self._busy:
            return
        if not self.studio:
            self.connect()
            return
        self._set_busy('正在刷新数据…')
        bg.Task(lambda: self._work_reload(first),
                self._done_reload, self._fail_reload).start(self)

    def _work_reload(self, first):
        if not first:
            self.studio.refresh()
        return self._build_rows(self.studio)

    def _done_reload(self, res):
        self._set_busy()
        rows, miss, absent = res
        self.rows = rows
        self._show_absent(absent)
        self.lbl_game.configure(
            text='已连接 %s (pid %d)' % (config.EXE_NAME, self.studio.proc.pid),
            foreground=COL_OK)
        self.apply_filter()
        self.refresh_numwin()
        self.status.set('数据已刷新。共 %d 位武将，其中文件缺失 %d 处。%s%s%s'
                        % (len(rows), miss, '双击任意武将可查看并试听它的每一条语音。',
                           self._offline_note(), self._absent_hint(absent)))

    def _fail_reload(self, e, tb):
        self._set_busy()
        from core import crashlog
        crashlog.log(tb)
        self.status.set('刷新失败：%s' % e)

    def _build_rows(self, st):
        """纯计算：把 studio 的四张表摊成主表要的行。不碰任何控件。

        放在 _work_* 里跑（后台线程），所以这里不能设 status、不能 configure。
        """
        out = []
        miss_total = 0
        for g in st.named():
            items = st.items(g)
            filled = sum(1 for it in items if not it.empty)
            miss = sum(1 for it in items if not it.empty and not it.exists)
            miss_total += miss
            sp_files = set()
            sp_miss = 0
            for k in range(config.SP_TYPES):
                row = st._snap['SP'][k][g.row] if g.row < len(st._snap['SP'][k]) else None
                for gid in (row or []):
                    if gid and gid > 0:
                        fn = st.db.file_of(gid)
                        if fn:
                            sp_files.add(fn)
                            if not st.db.exists(gid):
                                sp_miss += 1
            out.append({
                'g': g,
                'name': hanzi.to_simplified(g.name),
                'name_tw': g.name,
                'num': st.number_of(g),
                'row': str(g.row),
                'via': ('自建' if g.loaded else '自建·离线') if g.via == 'byid'
                       else ('声型' if g.loaded else '离线'),
                'items': items,
                'a': '%d/%d' % (sum(1 for it in items if it.tag == 'A' and not it.empty),
                                sum(1 for it in items if it.tag == 'A')),
                'b': '%d/%d' % (sum(1 for it in items if it.tag == 'B' and not it.empty),
                                sum(1 for it in items if it.tag == 'B')),
                'c': '%d/%d' % (sum(1 for it in items if it.tag == 'C' and not it.empty),
                                sum(1 for it in items if it.tag == 'C')),
                'filled': filled,
                'sp': str(len(sp_files)),
                'miss': miss + sp_miss,
                'sp_items': None,
            })
        # 登记过「按名字重定向」、但这条内存里根本没有 —— 典型是游戏停在
        # 标题/主菜单：那会儿自建武将（登录武将）还没被读进 1000+ 的槽位。
        have = set(r['name_tw'] for r in out)
        absent = [n for n in (getattr(st, 'byid', None) or {}) if n not in have]
        return out, miss_total, absent

    @staticmethod
    def _absent_hint(absent):
        """登记过、却哪儿都找不到的武将（多半是名字被改过或存档目录换了）。"""
        if not absent:
            return ''
        return '另有 %d 位登记过的武将在新武将文件里也找不到。' % len(absent)

    def _offline_note(self):
        """自建武将现在从 MakeData.s12 离线读取，列表里能看能改，不必再提示去读档。"""
        n = sum(1 for r in (getattr(self, 'rows', None) or [])
                if not getattr(r['g'], 'loaded', True))
        return '其中 %d 位自建武将为离线读取（可直接编辑）。' % n if n else ''

    def _show_absent(self, absent):
        """常驻提示条：**只**在「登记过却哪儿都找不到」时出现。

        自建武将以前只能在读档后才出现，主菜单下要挂一条黄条提醒；现在名单
        直接从存档目录的 MakeData.s12 读，列表里已经能看到（来源列标「离线」），
        黄条就没必要了 —— 它只在真异常（文件读不到 / 武将已删除）时兜底。
        """
        self._absent = list(absent or [])
        try:
            if self._absent:
                self.lbl_warn.configure(
                    text='　⚠ 有 %d 位登记过的武将不在武将表里，也不在新武将文件中 —— '
                         '可能名字被改过，或存档目录变了（可到「补丁与语音包 → 语音包」'
                         '重新指派）。' % len(self._absent))
                if not self.lbl_warn.winfo_ismapped():
                    self.lbl_warn.pack(fill='x', before=self._wrap)
            else:
                self.lbl_warn.pack_forget()
        except Exception:
            pass

    def _load_rows(self):
        """同步版本，留着给调试 / 兼容用。正式路径走 _build_rows。"""
        self.rows, miss, absent = self._build_rows(self.studio)
        self._show_absent(absent)
        self.status.set('共 %d 位武将，其中文件缺失 %d 处。%s%s'
                        % (len(self.rows), miss, self._offline_note(),
                           self._absent_hint(absent)))

    def apply_filter(self):
        kw = (self.keyword.get() or '').strip()
        if not kw:
            self.shown = self.rows
        else:
            key = kw.replace(' ', '').lower()
            simp = hanzi.search_key(kw)
            self.shown = [r for r in self.rows
                          if key in r['name_tw'].lower().replace(' ', '')
                          or simp in r['name']
                          or key in r['num']
                          or key == r['row']]
        self.fill_tree()
        if kw and not self.shown:
            # 自建武将是游戏里新加的，工具开机时读一次，不刷新就看不到
            gone = [n for n in self._absent
                    if kw in n or n in kw or hanzi.search_key(kw) in hanzi.search_key(n)]
            if gone:
                self.lbl_count.configure(
                    text='显示 0 / %d　·　「%s」哪儿都没找到（见上方提示）'
                         % (len(self.rows), gone[0]))
            else:
                self.lbl_count.configure(
                    text='显示 0 / %d　·　若为游戏内新建武将，请点击「刷新」后重新查找'
                         % len(self.rows))
        else:
            self.lbl_count.configure(text='显示 %d / %d' % (len(self.shown), len(self.rows)))

    def fill_tree(self):
        self.tree.delete(*self.tree.get_children())
        all_cols = self.show_all_cols.get()
        for r in self.shown:
            if all_cols:
                vals = [r['name'], r['num'], r['row']]
                for it in r['items']:
                    vals.append(it.file.replace('.g1l', '') or '—')
                sp = []
                for k in range(config.SP_TYPES):
                    row = self.studio._snap['SP'][k][r['g'].row] \
                        if r['g'].row < len(self.studio._snap['SP'][k]) else None
                    for gid in (row or []):
                        fn = self.studio.db.file_of(gid).replace('.g1l', '')
                        if fn and fn not in sp:
                            sp.append(fn)
                vals.append(' '.join(sp))
            else:
                vals = [r['name'], r['num'], r['row'], r['via'], r['a'], r['b'],
                        r['c'], r['sp'], (str(r['miss']) if r['miss'] else '')]
            tags = []
            if r['miss']:
                tags.append('bad')
            if r['via'] == '自建':
                tags.append('custom')
            self.tree.insert('', 'end', iid=str(r['g'].index), values=vals,
                             tags=tuple(tags))

    def sort_by(self, key):
        idx = {'name': 'name', 'num': 'num', 'row': 'row', 'via': 'via',
               'a': 'a', 'b': 'b', 'c': 'c', 'sp': 'sp', 'miss': 'miss'}.get(key)
        if not idx:
            return
        if idx in ('row', 'miss', 'sp'):
            self.shown.sort(key=lambda r: (len(r[idx]), r[idx]))
        else:
            self.shown.sort(key=lambda r: r[idx])
        self.fill_tree()

    # ---------------- 动作 ----------------
    def open_detail(self, event=None):
        sel = self.tree.selection()
        if not sel or not self.studio:
            return None
        idx = int(sel[0])
        row = next((r for r in self.rows if r['g'].index == idx), None)
        if not row:
            return None
        return self.show_detail(idx, row)

    def show_detail(self, idx, row):
        """打开某位武将的编辑窗口；已有就切换到它，不再新建一层。

        保留非模态（不 grab_set）：编辑窗口开着的时候仍可回主窗口查别的武将、
        装补丁、重放配置 —— 那些操作完会顺手刷新已开的编辑窗口
        （见 refresh_open_details）。重复窗口的限制按「武将」而不是「全局」，
        因此关羽和张飞可以各开一个窗口并排比较。
        """
        wins = getattr(self, '_detail_wins', None)
        if wins is None:
            wins = self._detail_wins = {}
        w = wins.get(idx)
        if w is not None:
            if w.winfo_exists():
                w.deiconify()          # 最小化过的话先还原
                w.lift()
                try:
                    w.focus_force()
                except Exception:
                    pass
                w.refresh_from_app()   # 再点一次就是想看最新值，顺手重读内存
                w.nudge()
                return w
            wins.pop(idx, None)        # 已经关掉了，去掉残留登记
        from ui.dialogs import DetailWindow
        w = DetailWindow(self, row)
        wins[idx] = w
        return w

    def refresh_open_details(self):
        """主窗口重读表格后（装补丁 / 重放配置 / 恢复默认），把开着的编辑窗口也刷一遍。

        不刷的话那些窗口还拿着旧 Studio 的表地址，看着像是数据没变。
        """
        wins = getattr(self, '_detail_wins', None) or {}
        for idx, w in list(wins.items()):
            if not w.winfo_exists():
                wins.pop(idx, None)
                continue
            try:
                w.refresh_from_app()
            except Exception:
                pass

    def reset_all(self):
        if not self.studio or self._busy:
            return
        from tkinter import messagebox
        if not messagebox.askyesno(
                '确认', '要把全部武将的所有语音恢复成游戏原版默认吗？\n\n'
                        '这一步会覆盖当前所有自定义配置，需要重新设置。',
                icon='warning', parent=self):
            return
        self._set_busy('正在恢复原版默认…')

        def work():
            from core import repair as R, defaults as D
            snap = D.load()
            if snap is None:
                snap = D.capture(self.studio.proc, self.studio.tables)
            n = R.restore_all(self.studio, snap)
            self.mods.clear_all()
            self.studio.refresh()
            rows, miss, absent = self._build_rows(self.studio)
            return n, rows, miss, absent

        def ok(res):
            n, rows, _miss, absent = res
            self._show_absent(absent)
            self._set_busy()
            self.rows = rows
            self.apply_filter()
            self.status.set('已恢复 %d 行到原版默认。' % n)

        def bad(e, tb):
            self._set_busy()
            from core import crashlog
            crashlog.log(tb)
            messagebox.showerror('恢复失败', str(e), parent=self)

        bg.Task(work, ok, bad).start(self)
