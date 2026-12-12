# -*- coding: utf-8 -*-
"""补丁与语音包窗口。

两块内容
--------
「补丁」 把游戏内存里的 12 步补丁做成勾选清单：装了什么、缺什么、一键补齐。
        这一步不做，武将就只能用原版那 45 个声型，自定义编号根本无处落脚。
「语音包」 扫一个目录，认出里面的编号，然后一键复制进游戏、登记、逐格绑定，
        最后把武将指到这个槽位。这是「换整套语音」的主路径。

为什么要放后台线程
------------------
这些操作动辄几秒：写游戏内存要挂起目标进程全部线程，复制整套语音包是几百个文件，
首次装补丁还要往游戏里分配扩展表。在主线程里跑，Windows 几秒后就把窗口标成
「未响应」，用户只会想到点关闭。

现在的分工是：worker 线程只做内存/磁盘的活，日志往队列里投；主线程定时把队列
抽出来贴到 Text 上，同时按钮保持禁用，防止连点两次。
"""
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core import config, number, pack as packmod, patch as patchmod
from ui import bg, util

FONT = ('Microsoft YaHei UI', 9)
FONT_B = ('Microsoft YaHei UI', 9, 'bold')
FONT_T = ('Microsoft YaHei UI', 12, 'bold')

COL_DIM = '#6b7280'
COL_OK = '#1a7f37'
COL_BAD = '#c0392b'
COL_WARN = '#b26a00'

MARK = {'ok': '✔ 已装', 'off': '✘ 未装', 'part': '▲ 部分', 'na': '— 不可用'}


class PatchWindow(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title('补丁与语音包')
        self.geometry('1000x700')
        self.minsize(820, 560)
        self.transient(app)
        self.pt = None
        self.packs = {}
        self.unknown = []
        self.pack_dir = tk.StringVar(value=app.cfg.get('pack_dir') or '')
        self.slot_var = tk.StringVar()
        self.general_var = tk.StringVar()
        self.new_num = tk.StringVar()
        self.fill_var = tk.BooleanVar(value=True)
        self._labels = {}
        self._busy = False
        self._build()
        # 后台线程的日志先入队，这里定时抽出来写进 Text（Text 只能主线程碰）
        self._logp = bg.LogPump(self, self.log)
        self._logp.start()
        self.after(80, self.ensure_patch)
        self.after(1500, self._ensure_names)

    # ---------------- 布局 ----------------
    def _build(self):
        head = ttk.Frame(self, padding=(14, 10, 14, 4))
        head.pack(fill='x')
        ttk.Label(head, text='补丁与语音包', font=FONT_T).pack(side='left')
        ttk.Label(head, text='安装一次后，每次启动游戏时点击「一键安装」即可',
                  foreground=COL_DIM).pack(side='left', padx=(12, 0))

        nb = ttk.Notebook(self)
        nb.pack(fill='both', expand=True, padx=14, pady=(6, 0))
        self.nb = nb
        self.tab_patch = ttk.Frame(nb, padding=10)
        self.tab_pack = ttk.Frame(nb, padding=10)
        nb.add(self.tab_patch, text='  补丁  ')
        nb.add(self.tab_pack, text='  语音包  ')
        self._build_patch_tab()
        self._build_pack_tab()

        foot = ttk.Frame(self, padding=(14, 6, 14, 10))
        foot.pack(fill='both')
        self.log_box = tk.Text(foot, height=7, font=('Consolas', 9), wrap='none',
                               relief='solid', borderwidth=1, bg='#fbfbfb')
        ys = ttk.Scrollbar(foot, orient='vertical', command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=ys.set, state='disabled')
        self.log_box.pack(side='left', fill='both', expand=True)
        ys.pack(side='right', fill='y')
        self.log_box.tag_configure('err', foreground=COL_BAD)
        self.log_box.tag_configure('ok', foreground=COL_OK)
        self.log_box.tag_configure('warn', foreground=COL_WARN)

    def _build_patch_tab(self):
        f = self.tab_patch
        ttk.Label(f, text='游戏内存补丁。游戏关闭后即失效，因此每次启动游戏后需点击一次「一键安装」。',
                  foreground=COL_DIM).pack(anchor='w', pady=(0, 8))

        cols = ('item', 'state', 'detail')
        tv = ttk.Treeview(f, columns=cols, show='headings', height=11)
        for c, t, w in zip(cols, ('项目', '状态', '说明'), (330, 90, 300)):
            tv.heading(c, text=t)
            tv.column(c, width=w, anchor='w', stretch=(c != 'state'))
        tv.pack(fill='both', expand=True)
        tv.tag_configure('ok', foreground=COL_OK)
        tv.tag_configure('off', foreground=COL_BAD)
        tv.tag_configure('part', foreground=COL_WARN)
        tv.tag_configure('na', foreground=COL_DIM)
        self.tree_patch = tv

        row = ttk.Frame(f)
        row.pack(fill='x', pady=(10, 0))
        self.btn_install = ttk.Button(row, text='一键安装全部补丁', width=18,
                                      command=lambda: self.do_install(False))
        self.btn_install.pack(side='left')
        self.btn_missing = ttk.Button(row, text='只补缺的', width=12,
                                      command=lambda: self.do_install(True))
        self.btn_missing.pack(side='left', padx=(8, 0))
        self.btn_replay = ttk.Button(row, text='重放我的配置', width=14,
                                     command=self.do_replay)
        self.btn_replay.pack(side='left', padx=(8, 0))
        self.btn_check = ttk.Button(row, text='重新检测', width=10,
                                    command=self.refresh_status)
        self.btn_check.pack(side='left', padx=(8, 0))
        self.btn_restore = ttk.Button(row, text='还原补丁', width=10,
                                      command=self.do_uninstall)
        self.btn_restore.pack(side='right')

        # 技能语音轮流播放：勾上才生效，默认不勾。
        # 前提是游戏已连接且补丁已装，缺了会先自动补。
        self.var_spcycle = tk.BooleanVar(
            value=bool((patchmod.load_json('spcycle.json', {}) or {}).get('on')))
        ttk.Checkbutton(
            f, variable=self.var_spcycle, command=self.on_spcycle,
            text='技能语音轮流播放 —— 自定义语音包的战法语音按 01→02→03 顺序轮流播放'
                 '（游戏内置语音不受影响）').pack(anchor='w', pady=(8, 0))

        ttk.Label(f, text='说明：「重放我的配置」用于游戏内读取存档 / 更换剧本之后 —— '
                          '存档会将武将声型写回原版值，需重新执行一次方可恢复已设置的语音。',
                  foreground=COL_DIM, wraplength=900, justify='left').pack(anchor='w', pady=(8, 0))

    def _build_pack_tab(self):
        f = self.tab_pack
        top = ttk.Frame(f)
        top.pack(fill='x')
        ttk.Label(top, text='语音包目录').pack(side='left')
        e = ttk.Entry(top, textvariable=self.pack_dir)
        e.pack(side='left', fill='x', expand=True, padx=(8, 6))
        ttk.Button(top, text='浏览…', width=8, command=self.pick_dir).pack(side='left')
        self.btn_scan = ttk.Button(top, text='扫描', width=8, command=self.do_scan)
        self.btn_scan.pack(side='left', padx=(6, 0))
        # 自定义编号的名称与备注在「语音编号管理」里维护，这里给个入口，
        # 省得用户先回主窗口再找按钮。
        ttk.Button(top, text='名称与备注…', width=12,
                   command=self.app.open_numwin).pack(side='left', padx=(6, 0))
        # 扫完语音包目录，常要顺手改某一句 / 补几条语音，给个直达入口
        ttk.Button(top, text='语音文件…', width=11,
                   command=self.app.open_voicewin).pack(side='left', padx=(6, 0))

        cols = ('num', 'who', 'files', 'cover', 'bound')
        tv = ttk.Treeview(f, columns=cols, show='headings', height=8)
        for c, t, w in zip(cols, ('编号', '中文名', '文件数', '覆盖', '当前绑定'),
                           (90, 160, 80, 160, 260)):
            tv.heading(c, text=t)
            tv.column(c, width=w, anchor='w', stretch=(c in ('who', 'bound')))
        tv.pack(fill='both', expand=True, pady=(8, 0))
        tv.bind('<<TreeviewSelect>>', lambda e: self._on_pick())
        self.tree_pack = tv

        box = ttk.LabelFrame(f, text='指派给武将', padding=(10, 8))
        box.pack(fill='x', pady=(10, 0))
        r1 = ttk.Frame(box)
        r1.pack(fill='x')
        ttk.Label(r1, text='武将').pack(side='left')
        self.cb_gen = ttk.Combobox(r1, textvariable=self.general_var, width=26)
        self.cb_gen.pack(side='left', padx=(6, 12))
        self.cb_gen.bind('<Button-1>', self._ensure_names)
        self.cb_gen.bind('<<ComboboxSelected>>', lambda e: self._auto_slot())
        ttk.Label(r1, text='槽位').pack(side='left')
        e2 = ttk.Entry(r1, textvariable=self.slot_var, width=8)
        e2.pack(side='left', padx=(6, 6))
        ttk.Label(r1, text='（45 起；留空自动分配）', foreground=COL_DIM).pack(side='left')
        ttk.Checkbutton(r1, text='未录音的格子用同族语音补齐',
                        variable=self.fill_var).pack(side='right')

        r2 = ttk.Frame(box)
        r2.pack(fill='x', pady=(8, 0))
        self.btn_bind = ttk.Button(r2, text='应用到该武将', width=16, command=self.do_bind)
        self.btn_bind.pack(side='left')
        ttk.Label(r2, text='把选中编号的整套文件复制进游戏、登记、逐格绑定，'
                           '并把武将声型指过去',
                  foreground=COL_DIM).pack(side='left', padx=(10, 0))

        r3 = ttk.Frame(f)
        r3.pack(fill='x', pady=(10, 0))
        ttk.Label(r3, text='整套换编号：把选中编号的整套语音改成').pack(side='left')
        ttk.Entry(r3, textvariable=self.new_num, width=8).pack(side='left', padx=6)
        self.btn_retag = ttk.Button(r3, text='执行换号', width=12, command=self.do_retag)
        self.btn_retag.pack(side='left')
        ttk.Label(r3, text='（文件复制一份改名，原文件保留）',
                  foreground=COL_DIM).pack(side='left', padx=(8, 0))

    # ---------------- 基础 ----------------
    def log(self, msg, tag=None):
        """写日志。**只能在主线程调用**（Text 控件不是线程安全的）。"""
        self.log_box.configure(state='normal')
        self.log_box.insert('end', msg.rstrip() + '\n', tag or ())
        self.log_box.see('end')
        self.log_box.configure(state='disabled')

    def _log_bg(self, msg, tag=None):
        """thread-safe：后台线程用这个，只入队，由主线程的 pump 落盘。"""
        self._logp.log_bg(msg, tag)

    def _clear_log(self):
        self.log_box.configure(state='normal')
        self.log_box.delete('1.0', 'end')
        self.log_box.configure(state='disabled')

    def _busy_on(self, on):
        self._busy = on
        # 让读档守护别在这个窗口写内存时插一脚（两边都要挂起游戏线程）
        guard = getattr(self.app, 'guard', None)
        if guard is not None:
            try:
                if on and not getattr(self, '_held', False):
                    guard.hold()
                    self._held = True
                elif not on and getattr(self, '_held', False):
                    guard.release()
                    self._held = False
            except Exception:
                pass
        state = 'disabled' if on else 'normal'
        for b in (self.btn_install, self.btn_missing, self.btn_replay,
                  getattr(self, 'btn_check', None), getattr(self, 'btn_restore', None),
                  getattr(self, 'btn_scan', None),
                  self.btn_bind, self.btn_retag):
            if b is None:
                continue
            try:
                b.configure(state=state)
            except Exception:
                pass
        try:
            self.configure(cursor='watch' if on else '')
        except Exception:
            pass

    # ---------------- 补丁 ----------------
    def ensure_patch(self):
        try:
            proc = self.app.ensure_proc()
            # log 走队列：install_all / apply_user 都在后台线程里跑，
            # 直接写 Text 会踩 Tk 的线程安全线。
            self.pt = patchmod.Patch(proc, log=self._log_bg)
            if self.pt.migrated:
                self.log('已从旧脚本目录继承配置：%s' % '、'.join(self.pt.migrated), 'ok')
        except Exception as e:
            self.log('连不上游戏：%s' % e, 'err')
            self.pt = None
        self.refresh_status(retry=False)

    def refresh_status(self, retry=True):
        """重读 12 项状态。

        retry：手上还没有 Patch（比如先开了这个窗口、游戏是之后才启动的）
        就现场连一次，别让清单一直空着。
        """
        self.tree_patch.delete(*self.tree_patch.get_children())
        if not self.pt:
            if retry:
                self.ensure_patch()          # 内部会再调 refresh_status(retry=False)
            return
        try:
            items = self.pt.status()
        except Exception as e:
            self.log('检测失败：%s' % e, 'err')
            return
        for it in items:
            self.tree_patch.insert('', 'end', iid=it['key'],
                                   values=(it['label'], MARK[it['state']], it['detail']),
                                   tags=(it['state'],))
        off = [it for it in items if it['state'] in ('off', 'part')]
        if not off:
            self.log('补丁已全部就位。', 'ok')
        else:
            self.log('尚缺 %d 项：%s' % (len(off), '、'.join(x['label'] for x in off)), 'warn')

    def do_install(self, only_missing):
        if not self.pt or self._busy:
            return
        install = self.pt
        self._busy_on(True)
        self._clear_log()
        self.log('开始安装补丁…（游戏内线程将短暂挂起，属正常现象）')

        def work():
            res = install.install_all(only_missing=only_missing)
            if not [r for r in res if not r[1]]:
                self._log_bg('\n补丁全部就位，接着重放你的语音配置…')
                install.apply_user()
            return res

        def ok(res):
            bad = [r for r in res if not r[1]]
            if bad:
                self.log('\n安装中断于「%s」：%s' % (bad[0][0], bad[0][2]), 'err')
                self._busy_on(False)
                self.refresh_status()
                messagebox.showerror('安装中断', '补丁安装未完成：\n\n%s\n\n%s'
                                     % (bad[0][0], bad[0][2]), parent=self)
                return
            self.log('\n安装完成，正在重读表格…', 'ok')
            self.app.rebuild_studio(done=self._after_table)

        def bad(e, tb):
            self._busy_on(False)
            self.log('安装出错：%s' % e, 'err')
            from core import crashlog
            crashlog.log(tb)

        bg.Task(work, ok, bad).start(self)

    def _after_table(self):
        """主窗口重读完表格之后收尾（install / replay 共用）。"""
        self._busy_on(False)
        self.refresh_status()

    def do_replay(self, silent=False):
        if not self.pt or self._busy:
            return
        apply = self.pt
        self._busy_on(True)
        if not silent:
            self.log('正在重放语音配置…')

        def work():
            return apply.apply_user()

        def ok(res):
            if silent:
                self._busy_on(False)
                return
            for _key, good, msg in (res or []):
                self.log('  %s' % msg, 'ok' if good else 'err')
            self.log('重放完成，正在重读表格…', 'ok')
            self.app.rebuild_studio(done=self._after_replay)

        def bad(e, tb):
            self._busy_on(False)
            self.log('重放出错：%s' % e, 'err')
            from core import crashlog
            crashlog.log(tb)

        bg.Task(work, ok, bad).start(self)

    # ---------------- 技能语音轮流播放 ----------------
    def on_spcycle(self):
        """复选框：勾=开（填池+点亮），取消=关（池回到每类型一条）。"""
        on = self.var_spcycle.get()
        if self._busy:
            self.log('有任务正在进行，稍后再切换。', 'warn')
            self.var_spcycle.set(not on)
            return
        if not self.pt:
            self.ensure_patch()
        if not self.pt:
            self.log('未连接游戏进程，无法切换技能语音轮流播放。', 'err')
            self.var_spcycle.set(not on)
            return
        patcher = self.pt
        self._busy_on(True)
        self.log('正在%s技能语音轮流播放…（需先安装全部补丁，缺了会自动补）'
                 % ('开启' if on else '关闭'))

        def work():
            if on:
                res = patcher.install_all(only_missing=True)
                bad = [r for r in res if not r[1]]
                if bad:
                    return ('fail', '补丁未就位「%s」：%s' % (bad[0][0], bad[0][2]))
                rows = patcher.spcycle_fill()
                return ('on', rows)
            n = patcher.spcycle_restore()
            return ('off', n)

        def ok(res):
            kind, val = res
            self._busy_on(False)
            if kind == 'fail':
                self.log(val, 'err')
                self.var_spcycle.set(False)
                messagebox.showerror('技能语音轮流播放', val, parent=self)
                return
            if kind == 'on':
                self.log('已开启：%d 个槽位行轮流播放（第一次放战法播 01，'
                         '依次 02、03…读档后请点「重放我的配置」）。' % len(val), 'ok')
                for slot, n in val:
                    self.log('  槽位 %d：%d 条技能语音参与轮流' % (slot, n))
            else:
                self.log('已关闭：%d 个槽位行恢复为每类型固定一条。' % val, 'ok')
            self.refresh_status(retry=False)

        def bad(e, tb):
            self._busy_on(False)
            self.log('切换技能语音轮流播放出错：%s' % e, 'err')
            self.var_spcycle.set(not on)
            from core import crashlog
            crashlog.log(tb)

        bg.Task(work, ok, bad).start(self)

    def _after_replay(self):
        self._busy_on(False)
        self.refresh_status()
        self.log('完成。请进入游戏试听；读取存档后需再次点击此处重放配置。', 'ok')

    def do_uninstall(self):
        if not self.pt or self._busy:
            return
        if not messagebox.askyesno(
                '确认还原', '要把所有补丁从游戏内存里撤掉吗？\n\n'
                            '撤掉后武将只剩原版 45 个声型，你的自定义语音会全部失效。\n'
                            '而且已经写进扩展表的内容不会回来 —— 还原后建议直接重开游戏。',
                icon='warning', parent=self):
            return
        un = self.pt
        self._busy_on(True)

        def work():
            return un.uninstall()

        def ok(done):
            self._busy_on(False)
            self.log('已还原 %d 处补丁点。' % len(done), 'ok')
            guard = getattr(self.app, 'guard', None)
            if guard is not None and guard.enabled:
                self.app.set_guard(False)
                self.log('已同时关掉「读档自动重放」—— 否则守护下次检测会把这套补丁重新装上。',
                         'warn')
            self.refresh_status()
            self.app.rebuild_studio()

        def bad(e, tb):
            self._busy_on(False)
            self.log('还原失败：%s' % e, 'err')
            from core import crashlog
            crashlog.log(tb)

        bg.Task(work, ok, bad).start(self)

    # ---------------- 语音包 ----------------
    def pick_dir(self):
        d = filedialog.askdirectory(title='选择语音包所在目录',
                                    initialdir=self.pack_dir.get() or config.game_dir(),
                                    parent=self)
        if d:
            self.pack_dir.set(d)
            self.do_scan()

    def do_scan(self):
        root = self.pack_dir.get().strip()
        if not root or not os.path.isdir(root):
            messagebox.showwarning('目录无效', '请选择一个有效的目录。', parent=self)
            return
        if self._busy:
            return
        self._busy_on(True)
        self._clear_log()
        self.log('扫描 %s …' % root)

        def work():
            return packmod.scan_dir(root)

        def ok(res):
            packs, unknown = res
            self.packs = {k: packmod.Pack(k, v) for k, v in packs.items()}
            self.unknown = unknown
            self.app.cfg['pack_dir'] = root
            try:
                config.save_config(self.app.cfg)
            except Exception:
                pass
            self._fill_pack_tree()
            self._general_names()
            self.log('识别到 %d 个编号：' % len(self.packs), 'ok')
            for num in sorted(self.packs, key=number.sort_key):
                p = self.packs[num]
                cells, types = p.covers
                self.log('  编号 %-6s %3d 个文件   覆盖 %d 格 + %d 类技能'
                         % (num, len(p), len(cells), len(types)))
            if unknown:
                self.log('有 %d 个文件认不出来（已跳过）：' % len(unknown), 'warn')
                for path, why in unknown[:8]:
                    self.log('  %s —— %s' % (os.path.basename(path), why))
                if len(unknown) > 8:
                    self.log('  …')
            self._busy_on(False)

        def bad(e, tb):
            self._busy_on(False)
            self.log('扫描失败：%s' % e, 'err')

        bg.Task(work, ok, bad).start(self)

    def _bound_map(self):
        """编号 -> 绑定的槽位/武将（供表格显示）。"""
        out = {}
        for rec in patchmod.load_json('packs.json', []) or []:
            out[str(rec.get('num'))] = rec
        return out

    def _fill_pack_tree(self):
        tv = self.tree_pack
        tv.delete(*tv.get_children())
        bound = self._bound_map()
        names = []
        for num in sorted(self.packs, key=number.sort_key):
            p = self.packs[num]
            cells, types = p.covers
            who = self.app.number_label(num) or ''
            names.append(who)
            rec = bound.get(str(num))
            if rec:
                b = '槽位 %s（%s）' % (rec.get('slot'), rec.get('name') or '未指派')
            else:
                b = ''
            tv.insert('', 'end', iid=str(num),
                      values=(num, who, len(p), '%d 格 / %d 类' % (len(cells), len(types)), b))
        # 自定义名称可以到 5 字，固定 160 px 会被切掉末字
        util.fit_column(tv, 'who', names, 160, FONT)

    def refresh_names(self):
        """编号名称改过之后重填表格（「中文名」那一列）。"""
        try:
            self._fill_pack_tree()
        except Exception:
            pass

    def _sel_num(self):
        sel = self.tree_pack.selection()
        return sel[0] if sel else None

    def _on_pick(self):
        num = self._sel_num()
        if not num or num not in self.packs:
            return
        p = self.packs[num]
        miss = p.missing()
        if miss:
            self.log('编号 %s 缺少 %d 格（不影响使用，缺失部分将保持原样或按同族补齐）'
                     % (num, len(miss)), 'warn')
        self.slot_var.set('')

    def _general_names(self):
        """下拉里的武将名。重名时补上索引，避免选错人。"""
        labels = []
        seen = {}
        for r in self.app.rows:
            seen[r['name']] = seen.get(r['name'], 0) + 1
        for r in self.app.rows:
            nm = r['name']
            lab = '%s#%d' % (nm, r['g'].index) if seen.get(nm, 0) > 1 else nm
            if not getattr(r['g'], 'loaded', True):
                lab += '（未加载）'
            labels.append(lab)
        self._labels = {lab: r for lab, r in zip(labels, self.app.rows)}
        self.cb_gen.configure(values=labels)
        return labels

    def _ensure_names(self, event=None):
        """主窗口可能比这个窗口晚加载完，所以每次点下拉都重取一次（695 条，很快）。

        如果主窗口还没连上游戏（rows 是空的），就让它在后台重读一次，
        读完再回来填下拉 —— 补丁装完后主窗口本来就要重建，
        否则下拉一直是空的，用户以为程序坏了。
        """
        if not self.app.rows:
            self.app.rebuild_studio(done=self._general_names)
            return
        self._general_names()

    def _picked_general(self):
        lab = (self.general_var.get() or '').strip()
        if lab in self._labels:
            return self._labels[lab]
        for k, r in self._labels.items():
            if k == lab or r['name'] == lab:
                return r
        return None

    def _auto_slot(self):
        """选了武将就把它的行号填进槽位（原版行 0..44 不填，交给自动分配）。"""
        g = self._picked_general()
        if g is not None and g['g'].row >= packmod.SLOT_MIN:
            self.slot_var.set(str(g['g'].row))

    def do_bind(self):
        num = self._sel_num()
        if not num:
            messagebox.showinfo('请先选择编号', '请先在上方表格中选择一行。', parent=self)
            return
        if not self.pt or self._busy:
            return
        p = self.packs[num]
        gen = self._picked_general()

        slot_txt = self.slot_var.get().strip()
        if slot_txt:
            slot = number.to_int(slot_txt)
            if slot < 0:
                messagebox.showwarning('槽位无效', '槽位必须为数字。', parent=self)
                return
        elif gen is not None and gen['g'].row >= packmod.SLOT_MIN:
            slot = gen['g'].row
        else:
            slot = self._free_slot()
        if not (packmod.SLOT_MIN <= slot <= packmod.SLOT_MAX):
            messagebox.showwarning(
                '槽位不能用',
                '槽位必须在 %d..%d。\n\n0..44 是原版占用的（14 种通用声线 + 31 位名将的源行），'
                '写进去会盖掉原版声音。' % (packmod.SLOT_MIN, packmod.SLOT_MAX), parent=self)
            return
        self.slot_var.set(str(slot))

        if not messagebox.askyesno(
                '确认应用',
                '编号 %s（%d 个文件）\n绑定到槽位 %d%s\n\n'
                '文件会复制进游戏目录，然后逐格写入内存。继续吗？'
                % (num, len(p), slot,
                   ('，并指派给「%s」' % gen['name']) if gen else ''),
                parent=self):
            return

        if not self.app.studio:
            messagebox.showwarning('尚未连接游戏',
                                   '主窗口尚未读取武将表。请关闭本窗口，返回主窗口点击「刷新」后重试。',
                                   parent=self)
            return

        self._busy_on(True)
        self._clear_log()
        self.log('应用编号 %s -> 槽位 %d …' % (num, slot))
        binder = packmod.Binder(self.app.studio, self.pt)
        fill = self.fill_var.get()
        gen_name = gen['g'].name if gen else ''

        def work():
            stat = binder.bind(p, slot, fill=fill, log=self._log_bg)
            if gen:
                binder.assign(gen_name, slot, log=self._log_bg)
            return stat

        def ok(stat):
            self.log('登记 %d 个文件；内政 %d 格、战场 %d 格、单挑 %d 格、技能 %d 类'
                     % (stat['reg'], stat['a'], stat['b'], stat['c'], stat['sp']), 'ok')
            if stat.get('dup'):
                self.log('重复操作已跳过：%s' % ', '.join(stat['dup'][:5]), 'warn')
            self._record(num, slot, gen_name)
            self.log('正在重读表格…')
            self.app.rebuild_studio(done=self._after_bind)

        def bad(e, tb):
            self._busy_on(False)
            self.log('失败：%s' % e, 'err')
            from core import crashlog
            crashlog.log(tb)
            messagebox.showerror('应用失败', str(e), parent=self)

        bg.Task(work, ok, bad).start(self)

    def _after_bind(self):
        self._busy_on(False)
        self._fill_pack_tree()
        self.log('完成。请进入游戏试听；读取存档后请点击「补丁 → 重放我的配置」。', 'ok')

    def _free_slot(self):
        used = set()
        for rec in patchmod.load_json('packs.json', []) or []:
            used.add(int(rec.get('slot') or 0))
        for r in self.app.rows:
            if r['g'].row >= packmod.SLOT_MIN:
                used.add(r['g'].row)
        s = packmod.SLOT_MIN
        while s in used:
            s += 1
        return s

    def _record(self, num, slot, name):
        data = patchmod.load_json('packs.json', []) or []
        data = [d for d in data if str(d.get('num')) != str(num)]
        data.append({'num': str(num), 'slot': int(slot), 'name': name,
                     'dir': self.pack_dir.get(), 'count': len(self.packs[num])})
        patchmod.save_json('packs.json', data)

    def do_retag(self):
        num = self._sel_num()
        if not num:
            messagebox.showinfo('请先选择编号', '请先在上方表格中选择一行。', parent=self)
            return
        new = self.new_num.get().strip()
        if not number.is_number(new):
            messagebox.showwarning('编号无效', '新编号必须为数字。', parent=self)
            return
        if number.equal(num, new):
            messagebox.showinfo('无变化', '新旧编号相同。', parent=self)
            return
        rec = self._bound_map().get(str(num)) or {}
        slot = number.to_int(rec.get('slot'))
        if slot < packmod.SLOT_MIN:
            messagebox.showwarning(
                '还没有绑定',
                '编号 %s 还没绑定到槽位，没法换号。\n先「应用到该武将」。' % num, parent=self)
            return
        if not messagebox.askyesno(
                '确认换编号',
                '把槽位 %d 当前用到的整套语音，从编号 %s 改成 %s。\n\n'
                '做法：每个文件按新编号复制一份（原文件保留不动），再重新登记绑定。\n'
                '如果游戏目录里已经有同名文件，会直接复用，不会覆盖。'
                % (slot, num, new), parent=self):
            return
        if not self.app.studio:
            messagebox.showwarning('尚未连接游戏',
                                   '主窗口尚未读取武将表。请关闭本窗口，返回主窗口点击「刷新」后重试。',
                                   parent=self)
            return
        self._busy_on(True)
        binder = packmod.Binder(self.app.studio, self.pt)
        name = rec.get('name') or ''

        def work():
            return binder.retag(slot, new, log=self._log_bg)

        def ok(r):
            self._record(new, slot, name)
            self.log('换号完成：复制 %d 个、重绑 %d 格，正在刷新…'
                     % (r['copied'], r['rebound']), 'ok')
            self.app.rebuild_studio(done=self._after_retag)

        def bad(e, tb):
            self._busy_on(False)
            self.log('换号失败：%s' % e, 'err')
            from core import crashlog
            crashlog.log(tb)
            messagebox.showerror('换号失败', str(e), parent=self)

        bg.Task(work, ok, bad).start(self)

    def _after_retag(self):
        self._busy_on(False)
        self.do_scan()          # 目录里多了一批新编号，重扫一次
