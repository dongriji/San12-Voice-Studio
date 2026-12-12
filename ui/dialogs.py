# -*- coding: utf-8 -*-
"""详情弹窗（逐条列出每个语音 + 试听 + 替换）与语音选择对话框。"""
import os
import tkinter as tk
from tkinter import messagebox, ttk

from core import catalog, config, hanzi, number, pack as PACK, slots as S
from ui import util

FONT = ('Microsoft YaHei UI', 9)
FONT_B = ('Microsoft YaHei UI', 9, 'bold')
FONT_T = ('Microsoft YaHei UI', 12, 'bold')
COL_DIM = '#6b7280'
COL_BAD = '#c0392b'
COL_OK = '#1a7f37'

CAT_ALL = '（全部类别）'

# 批量替换的范围：显示名 -> 涉及哪几张表
# 说明：技能是 10 类型 x 5 变体位 = 50 格，所以「全部」最多 44+12+12+50 = 118 格
SCOPE_TAGS = {
    '全部': ('A', 'B', 'C', 'SP'),
    '内政 44': ('A',),
    '战场 12': ('B',),
    '单挑 12': ('C',),
    '技能 50': ('SP',),
}
SCOPE_VALUES = ['全部', '当前页', '内政 44', '战场 12', '单挑 12', '技能 50']
BATCH_FILE = 'last_batch.json'


def _logline(msg):
    """选择窗里每一步也记一行，result=None 这类「点确定没反应」才有据可查。"""
    try:
        import time as _t
        with open(os.path.join(config.DATA_DIR, 'last_edit.log'),
                  'a', encoding='utf-8') as f:
            f.write('%s  选择窗：%s\n' % (_t.strftime('%Y-%m-%d %H:%M:%S'), msg))
    except Exception:
        pass


def _fmt_ms(ms):
    return '%.1f 秒' % (ms / 1000.0) if ms else ''


class DetailWindow(tk.Toplevel):
    def __init__(self, app, row):
        super().__init__(app)
        self.app = app
        self.st = app.studio
        self.g = row['g']
        self.simp = row['name']
        self.title('武将语音 - %s' % self.simp)
        self.geometry('980x640')
        self.transient(app)
        self.configure(padx=0, pady=0)
        self.cat = catalog.Catalog(self.st.db)
        self._trees = {}
        self.batch_var = tk.StringVar()
        self.scope_var = tk.StringVar(value='全部')
        self.fill_empty = tk.BooleanVar(value=False)
        self._batch_nums = []
        self._build()
        self._fill_batch()
        self.bind('<Control-z>', self.undo_batch)
        self.bind('<Control-Z>', self.undo_batch)
        self.reload()

    # ---------- 布局 ----------
    def _build(self):
        head = ttk.Frame(self, padding=(14, 10))
        head.pack(fill='x')
        tw = '（原版 %s）' % self.g.name if self.g.name != self.simp else ''
        ttk.Label(head, text=self.simp + tw, font=FONT_T).pack(side='left')
        desc = '自建武将·按名字重定向' if self.g.via == 'byid' else '原版声型'
        if not getattr(self.g, 'loaded', True):
            desc += '（名单读自新武将文件，本局未加载）'
        ttk.Label(head, text='编号 %s   语音行 %d   %s'
                  % (self.st.number_of(self.g), self.g.row, desc),
                  foreground=COL_DIM).pack(side='left', padx=(14, 0))

        nb = ttk.Notebook(self)
        nb.pack(fill='both', expand=True, padx=14)
        self.nb = nb
        for tag, label, specs in S.GROUPS:
            nb.add(self._page(tag, specs), text='%s（%d）' % (label, len(specs)))
        nb.add(self._sp_page(), text='技能（10×5）')

        # 底部两行：第一行是提示，第二行是操作条。
        # 「试听选中」「换成别的语音…」两个按钮去掉了 —— 行尾▶和双击本来就是它们，
        # 腾出来的位置给批量替换（一次把整套语音换成别人的）。
        foot = ttk.Frame(self, padding=(14, 8))
        foot.pack(fill='x')

        self.lbl_tip = ttk.Label(
            foot, foreground=COL_DIM, wraplength=930, justify='left',
            text=self._default_tip())
        self.lbl_tip.pack(anchor='w')

        bar = ttk.Frame(foot)
        bar.pack(fill='x', pady=(8, 0))

        ttk.Label(bar, text='批量替换成').pack(side='left')
        self.cb_batch = ttk.Combobox(bar, textvariable=self.batch_var, width=17,
                                     state='readonly')
        self.cb_batch.pack(side='left', padx=(6, 0))
        self.cb_batch.bind('<<ComboboxSelected>>', lambda e: self._on_batch_pick())

        self.cb_scope = ttk.Combobox(bar, textvariable=self.scope_var, width=8,
                                     state='readonly', values=SCOPE_VALUES)
        self.cb_scope.pack(side='left', padx=(6, 0))
        self.cb_scope.bind('<<ComboboxSelected>>', lambda e: self._on_batch_pick())

        self.chk_fill = ttk.Checkbutton(bar, text='同时填充空格',
                                        variable=self.fill_empty,
                                        command=self._on_batch_pick)
        self.chk_fill.pack(side='left', padx=(8, 0))

        ttk.Button(bar, text='执行替换', command=self.batch_replace).pack(
            side='left', padx=(8, 0))

        ttk.Button(bar, text='关闭', command=self.destroy).pack(side='right')
        ttk.Button(bar, text='全部恢复默认',
                   command=self.reset_general).pack(side='right', padx=(0, 6))
        ttk.Button(bar, text=' 本格恢复默认 ',
                   command=self.reset_cell).pack(side='right', padx=(0, 6))

    def _page(self, tag, specs):
        f = ttk.Frame(self)
        cols = ('slot', 'use', 'file', 'who', 'dur', 'st', 'play')
        titles = ('槽位', '用途', '当前文件', '对应语音', '时长', '状态', '试听')
        widths = (92, 146, 184, 184, 60, 96, 62)
        tv = self._mk_tree(f, cols, titles, widths, ('use', 'who'))
        tv.bind('<Double-1>', lambda e, t=tag: self._dbl(e, t))
        tv.bind('<Button-1>', lambda e, t=tag: self._click(e, t))
        tv.bind('<Return>', lambda e, t=tag: self.play_sel(t))
        self._trees[tag] = tv
        return f

    def _sp_page(self):
        f = ttk.Frame(self)
        cols = ('type', 'var', 'file', 'who', 'st', 'play')
        titles = ('战法类型', '变体位', '当前文件', '对应语音', '状态', '试听')
        widths = (108, 68, 196, 196, 96, 62)
        tv = self._mk_tree(f, cols, titles, widths, ('who',))
        tv.bind('<Double-1>', lambda e: self._dbl(e, 'SP'))
        tv.bind('<Button-1>', lambda e: self._click(e, 'SP'))
        tv.bind('<Return>', lambda e: self.play_sel('SP'))
        self._trees['SP'] = tv
        return f

    def _mk_tree(self, parent, cols, titles, widths, stretch_cols):
        tv = ttk.Treeview(parent, columns=cols, show='headings', selectmode='browse')
        for c, t, w in zip(cols, titles, widths):
            tv.heading(c, text=t)
            if c == 'play':
                tv.column(c, width=w, minwidth=w, anchor='center', stretch=False)
            else:
                tv.column(c, width=w, anchor='w', stretch=(c in stretch_cols))
        ys = ttk.Scrollbar(parent, orient='vertical', command=tv.yview)
        tv.configure(yscrollcommand=ys.set)
        tv.pack(side='left', fill='both', expand=True)
        ys.pack(side='right', fill='y')
        tv.tag_configure('bad', foreground=COL_BAD)
        return tv

    # ---------- 行内「▶ 试听」 ----------

    def _hit_play(self, tv, ev):
        """点击是否落在「试听」那一格；是则返回该行 iid。"""
        if tv.identify_region(ev.x, ev.y) != 'cell':
            return None
        if tv.identify_column(ev.x) != '#%d' % len(tv['columns']):
            return None
        return tv.identify_row(ev.y) or None

    def _click(self, ev, tag):
        tv = self._trees[tag]
        iid = self._hit_play(tv, ev)
        if not iid:
            return None
        tv.selection_set(iid)
        tv.focus(iid)
        self.play_item(tag, iid)
        return 'break'           # 别让默认处理再把选中状态改掉

    def _dbl(self, ev, tag):
        tv = self._trees[tag]
        if self._hit_play(tv, ev):
            return 'break'       # 双击「试听」格不要弹出换语音窗
        self.edit_sel(tag)
        return None

    # ---------- 数据 ----------
    def nudge(self):
        """主窗口重复点了同一位武将：窗口已经存在，给个明确的反馈。"""
        try:
            self.lbl_tip.configure(text='该武将的编辑窗口已打开，已切换到本窗口')
            self.bell()
        except Exception:
            pass

    def refresh_from_app(self):
        """主窗口重读过表格之后调用：换上最新的 Studio，再刷一遍列表。"""
        self._sync_studio()
        self.reload()

    def destroy(self):
        # 注销登记，否则主窗口会以为这个武将的窗口还开着，再点「详情」只做 lift
        wins = getattr(self.app, '_detail_wins', None)
        if wins:
            for k, v in list(wins.items()):
                if v is self:
                    wins.pop(k, None)
        super().destroy()

    def reload(self):
        st = self.st
        items = st.items(self.g)
        by_tag = {}
        for it in items:
            by_tag.setdefault(it.tag, []).append(it)
        for tag in ('A', 'B', 'C'):
            tv = self._trees[tag]
            tv.delete(*tv.get_children())
            for it in by_tag.get(tag, []):
                tv.insert('', 'end', iid=it.slot, values=self._cells(it),
                          tags=('bad',) if (it.file and not it.exists) else ())
        tv = self._trees['SP']
        tv.delete(*tv.get_children())
        for row in st.sp(self.g):
            for it in row:
                tv.insert('', 'end', iid='SP-%d-%d' % (it.sp_type, it.sp_var),
                          values=('%d · %s' % (it.sp_type + 1, '战法类型%d' % (it.sp_type + 1)),
                                  '变体 %d' % (it.sp_var + 1),
                                  it.file.replace('.g1l', '') or '—',
                                  self._who(it),
                                  '文件缺失' if (it.file and not it.exists) else '',
                                  self._play_cell(it)),
                          tags=('bad',) if (it.file and not it.exists) else ())
        self._autofit()

    def _autofit(self):
        """「对应语音」列按内容自适应：内置名最多 3 字，自定义名称可以到 5 字，
        再拼上「（016）」，固定 184 px 就会把末字切成「…」。"""
        for tag, base in (('A', 184), ('B', 184), ('C', 184), ('SP', 196)):
            tv = self._trees.get(tag)
            if tv is None:
                continue
            util.fit_column(tv, 'who', [tv.set(i, 'who') for i in tv.get_children()],
                            base, FONT)

    def _who(self, it):
        if not it.num_text:
            return ''
        name = catalog.number_label(it.num_text)
        return '%s（%s）' % (name, it.num_text) if name else '（%s）' % it.num_text

    def _cells(self, it):
        return (it.slot, it.use,
                it.file.replace('.g1l', '') or '—',
                self._who(it),
                _fmt_ms(self.app.player.duration_ms(it.abs)) if it.file else '',
                '文件缺失' if (it.file and not it.exists) else '',
                '▶' if it.file else '')

    @staticmethod
    def _play_cell(it):
        return '▶' if it.file else ''

    # ---------- 取选中 ----------
    def _cur_tag(self):
        idx = self.nb.index(self.nb.select())
        return ('A', 'B', 'C', 'SP')[idx]

    def _sel(self, tag=None):
        tag = tag or self._cur_tag()
        tv = self._trees[tag]
        sel = tv.selection()
        if not sel:
            return tag, None
        return tag, sel[0]

    def _item_at(self, tag, iid):
        if tag == 'SP':
            _, t, v = iid.split('-')
            return self.st.sp(self.g)[int(t)][int(v)]
        for it in self.st.items(self.g):
            if it.tag == tag and it.slot == iid:
                return it
        return None

    # ---------- 动作 ----------
    def _sync_studio(self):
        """守住「弹窗开着的时候守护重连过」：写之前跟上最新的 Studio。

        游戏重开后补丁会重新分配扩展表，旧 Studio 里的表地址就作废了，
        照着旧地址写会写到别处（读回来对不上 → 看起来就是「改了没反应」）。
        """
        cur = getattr(self.app, 'studio', None)
        if cur is None or cur is self.st:
            return False
        self.st = cur
        self.cat = catalog.Catalog(cur.db)
        return True

    def play_item(self, tag, iid):
        it = self._item_at(tag, iid)
        if not it or not it.file:
            self.lbl_tip.configure(text='该格没有语音文件')
            return
        ok, msg = self.app.player.play(it.abs)
        self.lbl_tip.configure(text=('正在播放 %s' % it.file) if ok else msg)

    def play_sel(self, tag=None):
        tag, iid = self._sel(tag)
        if not iid:
            self.lbl_tip.configure(text='请先选中一行，或单击行末「▶」')
            return
        self.play_item(tag, iid)

    # ---------- 批量替换（整套语音换成别人的） ----------
    def _fill_batch(self):
        """编号下拉：写成「098 关羽」，光看编号认不出是谁的。"""
        nums = self.cat.numbers()
        self._batch_nums = [n for (n, _nm, _cnt) in nums]
        vals = []
        for n, nm, _cnt in nums:
            who = nm if nm and nm != '未知' else '未命名'
            vals.append('%s %s' % (n, who))
        self.cb_batch.configure(values=vals)
        # 下拉宽度跟着最长的「编号 + 名称」走（自定义名称最长 5 字）
        self.cb_batch.configure(width=min(26, max([len(v) for v in vals] + [17]) + 1))
        cur = self.st.number_of(self.g)
        if cur in self._batch_nums:
            self.cb_batch.current(self._batch_nums.index(cur))
        elif vals:
            self.cb_batch.current(0)

    def _scope_tags(self, scope):
        if scope == '当前页':
            return (self._cur_tag(),)
        return SCOPE_TAGS.get(scope) or ('A', 'B', 'C', 'SP')

    def _src_row(self, num_text):
        """编号 -> 源行。

        idmode 补丁之后行号就是编号（诸葛亮 289 的行就是第 289 行），
        所以「换成 289」= 把第 289 行整行抄过来 —— 游戏自己的槽位对应关系
        （含技能池 10 类型各用哪一条）原样保留，比逐格按文件类别猜要准。
        但自己加的语音包（016 之类）绑在 45 以上的槽位行，行号 != 编号；
        一律按 int(编号) 找会抄到错误的内置行（016 -> 第 16 行 = 张飞原版），
        中文配音根本没用上。判断统一交给 Studio.source_row()。
        没打补丁时退回 DEFAULT_MAP 反查原版声型行。
        """
        return self.st.source_row(num_text)

    def _plan_batch(self, src, tags, override=None):
        """先算出「哪一格 -> 哪个 gid」，这一步不碰内存。

        override: 出厂基线行（Studio.baseline_rows()）。目标行就是源行时
        必须传入，否则读的是被改坏的当前行，会变成自己抄自己。
        """
        st = self.st
        plan = []
        cnt = {'src_empty': 0, 'cur_empty': 0, 'same': 0}
        rows = {}
        for tag in ('A', 'B', 'C'):
            if tag in tags:
                rows[tag] = ((override or {}).get(tag)
                             if override is not None else None)
                if rows[tag] is None:
                    rows[tag] = st.tables.row(tag, src)
        sp_src = (override or {}).get('SP') if override is not None else None
        if sp_src is None:
            sp_src = ([st.tables.sp_row(k, src) for k in range(config.SP_TYPES)]
                      if 'SP' in tags else [])
        for it in st.items(self.g):
            if it.tag not in tags:
                continue
            r = rows.get(it.tag)
            if not r or it.col >= len(r):
                continue
            gid = r[it.col]
            if gid <= 0:
                cnt['src_empty'] += 1          # 源编号这一格本来就是空的
                continue
            if it.gid == gid:
                cnt['same'] += 1
                continue
            if it.gid <= 0 and not self.fill_empty.get():
                cnt['cur_empty'] += 1
                continue
            plan.append((it.tag, it, gid))
        if 'SP' in tags:
            for k, rowitems in enumerate(st.sp(self.g)):
                vals = sp_src[k] if k < len(sp_src) else None
                if not vals:
                    continue
                for j, it in enumerate(rowitems):
                    gid = vals[j] if j < len(vals) else 0
                    if gid <= 0:
                        cnt['src_empty'] += 1
                        continue
                    if it.gid == gid:
                        cnt['same'] += 1
                        continue
                    if it.gid <= 0 and not self.fill_empty.get():
                        cnt['cur_empty'] += 1
                        continue
                    plan.append(('SP', it, gid))
        return plan, cnt

    def _on_batch_pick(self):
        """选定编号后先算出将替换多少格，避免执行后才发现无变化。"""
        i = self.cb_batch.current()
        if i < 0:
            return
        num = self._batch_nums[i]
        name = catalog.number_label(num) or '未命名'
        src = self._src_row(num)
        if src is None:
            self.lbl_tip.configure(text='%s %s：未找到对应的语音行，无法批量替换'
                                        % (num, name))
            return
        # 目标行恰好是源行（例如张角 403 行被换成别的编号后想「改回 403」）
        # 时，读当前行就是自己抄自己。改用出厂基线当源，才能真正改回来。
        restore = src == self.g.row
        override = self.st.baseline_rows(num) if restore else None
        if restore and override is None:
            self.lbl_tip.configure(text='当前已是 %s %s，无需替换' % (num, name))
            return
        plan, cnt = self._plan_batch(src, self._scope_tags(self.scope_var.get()),
                                    override)
        self.lbl_tip.configure(
            text='%s %s：本次将%s %d 格（源编号对应位置为空 %d 格、当前为空 %d 格、'
                 '内容相同 %d 格）' % (num, name, '恢复为出厂基线' if restore else '替换',
                                      len(plan), cnt['src_empty'],
                                      cnt['cur_empty'], cnt['same']))

    def _default_tip(self):
        """底部提示：本局未加载、又还没开独立槽位时，先把「共用行」说清楚。"""
        if not getattr(self.g, 'loaded', True) and self.g.row < PACK.SLOT_MIN:
            return ('%s 本局未加载（名单读自新武将文件），语音仍挂在原版共用行 %s 上；'
                    '该行由大量武将共用，逐格修改前请先到「补丁与语音包 → 语音包」'
                    '为它绑定一个编号。' % (self.simp, self.st.number_of(self.g)))
        return '单击行末「▶」可试听；双击某行可单独更换；下方「批量替换成」可整套更换'

    def _allow_shared_write(self):
        """未加载、且还挂在原版共用行上的自建武将：先拦住。

        行 0..44 是原版声型行（984 年轻男一行上千位武将共用），往这里写会
        波及所有共用者。自建武将绑定语音包之后才有自己的槽位行 —— 那时
        row >= 45，本函数直接放行。
        """
        if getattr(self.g, 'loaded', True) or self.g.row >= PACK.SLOT_MIN:
            return True
        messagebox.showinfo(
            '该武将还没有独立语音行',
            '「%s」本局未加载（名单读自新武将文件），语音仍挂在原版共用行 %s 上。\n\n'
            '这一行由大量武将共用，直接修改会同时改到他们。请先给它开一个独立槽位：\n\n'
            '  右上角「补丁与语音包」→ 语音包页 → 选一个编号 →\n'
            '  武将选「%s」→「应用到该武将」\n\n'
            '绑定后回到本窗口即可逐格修改；进入剧本或读档时由守护自动接上，'
            '无需其他操作。' % (self.simp, self.st.number_of(self.g), self.simp),
            parent=self)
        return False

    def _mods_key(self, tag, it):
        if tag == 'SP':
            return 'SP:%d:%d:%d' % (it.sp_type, self.g.row, it.sp_var)
        return '%s:%d:%d' % (tag, self.g.row, it.col)

    def _live_gid(self, tag, it):
        """直接从游戏内存读这一格现在的 gid（写完读回核对用）。"""
        row = self.g.row
        try:
            if tag == 'SP':
                r = self.st.tables.sp_row(it.sp_type, row) or []
                return r[it.sp_var] if it.sp_var < len(r) else None
            r = self.st.tables.row(tag, row) or []
            return r[it.col] if it.col < len(r) else None
        except Exception:
            return None

    def batch_replace(self):
        """将整套语音替换为指定编号（单次最多 118 格）。"""
        self._sync_studio()
        i = self.cb_batch.current()
        if i < 0:
            self.lbl_tip.configure(text='请先在「批量替换成」中选择目标编号')
            return
        num = self._batch_nums[i]
        name = catalog.number_label(num) or '未命名'
        if not self._allow_shared_write():
            return
        scope = self.scope_var.get()
        tags = self._scope_tags(scope)
        src = self._src_row(num)
        if src is None:
            messagebox.showerror(
                '该编号无法用于批量替换',
                '未找到 %s 对应的语音行。\n\n'
                '可能该编号仅有零散录音，没有可用的整套语音。' % num, parent=self)
            return
        # 源行 == 目标行时不能再拦截「无需替换」：这一行可能早被换成别的
        # 编号（张角 403 行被填成 016），用户正是想把它改回本行所属编号。
        restore = src == self.g.row
        override = self.st.baseline_rows(num) if restore else None
        if restore and override is None:
            self.lbl_tip.configure(text='当前已是 %s %s，无需替换' % (num, name))
            return
        plan, cnt = self._plan_batch(src, tags, override)
        if not plan:
            self.lbl_tip.configure(
                text='没有需要替换的格子：源编号对应位置为空，或内容已相同')
            return
        skip = cnt['src_empty'] + cnt['cur_empty'] + cnt['same']
        msg = (('确认将 %s 的 %d 格语音恢复为 %s %s 的出厂基线？\n\n'
                if restore else
                '确认将 %s 的 %d 格语音替换为 %s %s？\n\n')
               % (self.simp, len(plan), num, name))
        msg += ('范围：%s\n'
                '此操作将覆盖现有语音。另有 %d 格不参与替换（源编号对应位置为空 %d 格、'
                '当前为空 %d 格、内容相同 %d 格）。\n'
                % (scope, skip, cnt['src_empty'], cnt['cur_empty'], cnt['same']))
        if restore:
            msg += '\n当前这一行并不是 %s 的内容，将按补丁登记的原版基线恢复。\n' % num
        if self.g.row > 44:
            msg += ('\n注意：当前为语音包槽位行（第 %d 行），替换后将覆盖现有语音包；\n'
                    '如需还原，请到「补丁与语音包」页重新应用该编号。\n' % self.g.row)
        msg += '\n替换完成后可在本窗口按 Ctrl+Z 撤销。'
        if not messagebox.askyesno('确认批量替换', msg, parent=self):
            self._log('批量替换：用户取消（%s -> %s %s）' % (self.simp, num, name))
            return

        row = self.g.row
        keys = [self._mods_key(tag, it) for tag, it, _g in plan]
        old_gid = {self._mods_key(tag, it): it.gid for tag, it, _g in plan}
        old_mods = {k: self.app.mods.cells[k] for k in keys
                    if k in self.app.mods.cells}

        for tag, it, gid in plan:
            try:
                if tag == 'SP':
                    self.st.tables.set_sp_cell(it.sp_type, row, it.sp_var, gid)
                else:
                    self.st.tables.set_cell(tag, row, it.col, gid)
            except Exception as e:
                self._log('批量替换：%s 写入异常 %s: %s'
                          % (it.slot, type(e).__name__, e))

        # 一律读回核对：WriteProcessMemory 说成功也可能写到别处
        self.st.refresh()
        done, bad = [], []
        for tag, it, gid in plan:
            (done if self._live_gid(tag, it) == gid else bad).append((tag, it, gid))

        try:
            if restore:
                # 基线由 step_idmode / step_sptab_map 保证，不需要逐格改动
                # 再盖一层；清掉旧记录，免得读档重放又把 016 写回来。
                self.app.mods.clear_general(row)
            else:
                self.app.mods.set_many([(tag, row, it.col, gid, it.sp_type, it.sp_var)
                                        for tag, it, gid in done])
        except Exception as e:
            self._log('批量替换：记录改动失败 %s: %s' % (type(e).__name__, e))
        self._save_undo(row, num, done, old_gid, keys, old_mods)

        self.reload()
        self.app.reload()
        txt = '已将 %d 格替换为 %s %s' % (len(done), num, name)
        if bad:
            txt += '；%d 格写入失败' % len(bad)
        txt += '。可按 Ctrl+Z 撤销'
        self.lbl_tip.configure(text=txt)
        self._log('批量替换：%s -> %s %s，成功 %d 格、失败 %d 格（范围 %s）'
                  % (self.simp, num, name, len(done), len(bad), scope))
        if bad:
            messagebox.showerror(
                '%d 格写入失败' % len(bad),
                '上述格子读回后仍为原值。常见原因：游戏已关闭，\n'
                '或该行不在当前存档的语音表中。\n\n'
                '详细信息参见 data\\last_edit.log。', parent=self)

    def _save_undo(self, row, num, done, old_gid, keys, old_mods):
        """留一个撤销点：批量换整套是个大动作，得能一键退回。"""
        import json
        import time
        cells = []
        for tag, it, _gid in done:
            cells.append({'tag': tag, 'col': it.col,
                          'sp_type': it.sp_type, 'sp_var': it.sp_var,
                          'gid': old_gid.get(self._mods_key(tag, it), it.gid)})
        data = {'row': row, 'general': self.g.name, 'number': num,
                'time': time.strftime('%Y-%m-%d %H:%M:%S'),
                'cells': cells, 'keys': keys, 'old_mods': old_mods}
        try:
            path = os.path.join(config.DATA_DIR, BATCH_FILE)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=1)
        except Exception as e:
            self._log('批量替换：撤销点保存失败 %s: %s' % (type(e).__name__, e))

    def undo_batch(self, ev=None):
        """Ctrl+Z：撤销上一次批量替换（含改动记录）。"""
        import json
        path = os.path.join(config.DATA_DIR, BATCH_FILE)
        if not os.path.exists(path):
            self.lbl_tip.configure(text='当前没有可撤销的批量替换')
            return 'break'
        try:
            with open(path, encoding='utf-8') as f:
                d = json.load(f)
        except Exception:
            self.lbl_tip.configure(text='撤销记录无法读取，本次操作已忽略')
            return 'break'
        if d.get('row') != self.g.row:
            self.lbl_tip.configure(text='上次批量替换的对象是「%s」，请打开该武将的窗口后撤销'
                                        % d.get('general'))
            return 'break'
        self._sync_studio()
        row = self.g.row
        n = 0
        for c in d.get('cells') or []:
            try:
                if c['tag'] == 'SP':
                    ok = self.st.tables.set_sp_cell(c['sp_type'], row,
                                                    c['sp_var'], c['gid'])
                else:
                    ok = self.st.tables.set_cell(c['tag'], row, c['col'], c['gid'])
            except Exception:
                ok = False
            if ok:
                n += 1
        m = self.app.mods
        for k in d.get('keys') or []:
            m.cells.pop(k, None)
        m.cells.update(d.get('old_mods') or {})
        try:
            m.save()
        except Exception:
            pass
        self.st.refresh()
        self.reload()
        self.app.reload()
        try:
            os.remove(path)
        except Exception:
            pass
        self.lbl_tip.configure(text='已撤销 %d 格，恢复至批量替换前' % n)
        self._log('批量替换：Ctrl+Z 撤销 %d 格（%s）' % (n, self.simp))
        return 'break'

    def edit_sel(self, tag=None):
        tag, iid = self._sel(tag)
        if not iid:
            self.lbl_tip.configure(text='请先选中一行')
            self._log('替换：%s 没选中行，放弃' % tag)
            return
        it = self._item_at(tag, iid)
        if not it:
            self._log('替换：%s/%s 找不到对应格子，放弃' % (tag, iid))
            return
        if not self._allow_shared_write():
            return
        self._log('替换：打开选择窗 %s %s（col %s）当前 gid=%s'
                  % (tag, it.slot, it.col, it.gid))
        self._sync_studio()
        dlg = PickDialog(self, self.st, self.cat, it)
        # 关键：PickDialog 只 grab_set（输入模态），并不会阻塞这里。
        # 不等它关掉就去读 result，读到的永远是刚构造出来的 None ——
        # 表现就是「我明明选好了点确定，替换却从没发生过」。
        self.wait_window(dlg)
        self._log('替换：选择窗关闭，result=%s' % dlg.result)
        if dlg.result is None:
            self.lbl_tip.configure(text='未做修改：选择窗口已取消，或未选中语音')
            return
        ok = self._apply(tag, it, dlg.result)
        self._log('替换：_apply -> %s' % ok)
        if not ok:
            return
        self.reload()
        want = (self.st.db.file_of(dlg.result) or '').replace('.g1l', '')
        got = self._cell_file(tag, iid)
        self._log('替换：reload 后这一格显示 %r（期望 %r）' % (got, want))
        if want and want not in got:
            # 缓存理论上已经同步过了，走到这里说明还有别的东西在改快照
            # （守护重连 / 主界面后台 refresh 同时跑）。直接重读内存兜底。
            self._log('替换：列表没跟上，强制 refresh 后重试')
            try:
                self.st.refresh()
            except Exception as e:
                self._log('替换：refresh 也失败了 %s: %s' % (type(e).__name__, e))
            self.reload()
            got = self._cell_file(tag, iid)
            self._log('替换：二次 reload 后显示 %r' % got)
            self.lbl_tip.configure(text='已写入游戏内存：%s' % (want or dlg.result))
        self.app.reload()

    @staticmethod
    def _log(msg):
        """把替换这条链路的每一步记一行，出问题不用再猜断在哪。"""
        try:
            import time as _t
            path = os.path.join(config.DATA_DIR, 'last_edit.log')
            with open(path, 'a', encoding='utf-8') as f:
                f.write('%s  %s\n' % (_t.strftime('%Y-%m-%d %H:%M:%S'), msg))
        except Exception:
            pass

    def _cell_file(self, tag, iid):
        """取某一格现在显示的文件名（不含 .g1l），用于核对刷新是否生效。"""
        try:
            vals = self._trees[tag].item(iid, 'values')
        except Exception:
            return ''
        return vals[2] if len(vals) > 2 else ''

    def _log_edit(self, tag, it, row, old, new, ok, back, err):
        """每次改写都记一行，出了问题能查（data/last_edit.log）。"""
        try:
            import time as _t
            path = os.path.join(config.DATA_DIR, 'last_edit.log')
            with open(path, 'a', encoding='utf-8') as f:
                f.write('%s  %s(idx %s)  %s:%s  col/slot=%s  %s -> %s  '
                        'write=%s  readback=%s%s\n'
                        % (_t.strftime('%Y-%m-%d %H:%M:%S'),
                           self.g.name or self.simp, self.g.index,
                           tag, row, it.col if tag != 'SP'
                           else '%d-%d' % (it.sp_type, it.sp_var),
                           old, new, ok, back,
                           ('  err=' + err) if err else ''))
        except Exception:
            pass

    def _apply(self, tag, it, gid):
        """写内存 → 读回核对 → 记到 mods。返回 True 表示内存里确实已是 gid。"""
        self._sync_studio()
        st = self.st
        row = self.g.row
        old = it.gid
        err = ''
        try:
            if tag == 'SP':
                ok = bool(st.tables.set_sp_cell(it.sp_type, row, it.sp_var, gid))
            else:
                ok = bool(st.tables.set_cell(tag, row, it.col, gid))
        except Exception as e:                      # 进程没了 / 句柄失效
            ok, err = False, '%s: %s' % (type(e).__name__, e)
        # WriteProcessMemory 返回成功也可能是写到了别处，一律读回来对一遍
        back = None
        if ok:
            try:
                r = (st.tables.sp_row(it.sp_type, row) if tag == 'SP'
                     else st.tables.row(tag, row))
                if r:
                    back = r[it.sp_var if tag == 'SP' else it.col]
            except Exception as e:
                err = '%s: %s' % (type(e).__name__, e)
        good = ok and back == gid
        self._log_edit(tag, it, row, old, gid, ok, back, err)
        if not good:
            messagebox.showerror(
                '该格写入未生效',
                '写入后立即读回核对，游戏内存中该格当前为：\n'
                '    %s\n所需值为：\n    %s\n\n'
                '常见原因：\n'
                '· 游戏已关闭，或读档时该行被覆盖回原值；\n'
                '· 该位置不在当前存档的语音表中。\n\n'
                '详细信息已记入 data\\last_edit.log。重新启动游戏并重放配置后可再次尝试。'
                % (back if back is not None else '（读取失败）',
                   st.db.file_of(gid) or gid),
                parent=self)
            return False
        # 快照同步：不然弹窗重新读表时还是旧值，看着就像没改上
        if tag == 'SP':
            st.note_sp_cell(it.sp_type, row, it.sp_var, gid)
        else:
            st.note_cell(tag, row, it.col, gid)
        try:
            self.app.mods.set(tag, row, it.col, gid,
                              sp_type=it.sp_type, sp_var=it.sp_var)
        except Exception as e:
            self.lbl_tip.configure(
                text='已写入内存，但改动未能保存（下次启动游戏将丢失）：%s' % e)
            return True
        self.lbl_tip.configure(text='已替换为 %s' % st.db.file_of(gid))
        return True

    def _orig_snd(self):
        """这位武将的「原版声型行」，供查快照默认值用。

        idmode 补丁后武将声型字段存的是编号（关羽 98 / 黄忠 134 / 袁绍 18），
        直接拿去查 24/45 行的原版快照会越界、兜到第 0 行（984）——
        早期「关羽恢复默认变成年轻男」就是这么来的。这里先反查回声型行。
        """
        from core import defaults as D
        if self.st.tables.a_rows > 45:      # A 表扩过容 = idmode 在用
            return D.orig_snd_row(self.g.row)
        return self.g.row

    def reset_cell(self, tag=None):
        from core import defaults as D
        tag, iid = self._sel(tag)
        if not iid:
            self.lbl_tip.configure(text='请先选中一行')
            return
        it = self._item_at(tag, iid)
        snap = D.load() or D.capture(self.st.proc, self.st.tables)
        snd = self._orig_snd()
        if not (0 <= snd <= 44):
            self.lbl_tip.configure(
                text='该行为语音包槽位（第 %d 行），没有原版默认值；'
                     '如需恢复请到「补丁与语音包」重新应用该编号' % self.g.row)
            self._log('恢复默认：行%d 是语音包槽位，跳过（防止把语音包写成 984）' % self.g.row)
            return
        if tag == 'SP':
            dflt = D.default_sp(snap, it.sp_type, snd)
            val = dflt[it.sp_var] if dflt and it.sp_var < len(dflt) else 0
        elif tag == 'A':
            dflt = D.default_a(snap, snd)
            val = dflt[it.col] if dflt and it.col < len(dflt) else 0
        else:
            dflt = D.default_bc(snap, tag, snd)
            val = dflt[it.col] if dflt and it.col < len(dflt) else 0
        if self._apply(tag, it, val):
            try:
                self.app.mods.clear_cell(tag, self.g.row, it.col,
                                         sp_type=it.sp_type, sp_var=it.sp_var)
            except Exception:
                pass
            self.reload()
            self.app.reload()

    def reset_general(self):
        from core import defaults as D
        self._sync_studio()          # 守护重连过的话旧表地址已作废
        snap = D.load() or D.capture(self.st.proc, self.st.tables)
        snd = self._orig_snd()
        if not (0 <= snd <= 44):
            # 45 行以上是语音包槽位（袁术 45 / 杨逊 46…），没有原版数据。
            # 老版本会兜到第 0 行把整行写成 984 —— 等于毁掉语音包，必须拦。
            messagebox.showinfo(
                '该行没有原版默认值',
                '%s 使用的是语音包槽位（第 %d 行），没有「原版默认」可恢复。\n\n'
                '如需恢复为语音包刚应用时的状态：\n'
                '右上角「补丁与语音包」→ 语音包页 → 重新应用该编号。'
                % (self.g.name or self.simp, self.g.row), parent=self)
            self._log('恢复默认：%s 行%d 是语音包槽位，已拦截（防写成 984）'
                      % (self.g.name, self.g.row))
            return
        n = 0
        for tag in ('A', 'B', 'C'):
            dflt = D.default_a(snap, snd) if tag == 'A' \
                else D.default_bc(snap, tag, snd)
            if not dflt:
                continue
            for col, gid in enumerate(dflt):
                if self.st.tables.set_cell(tag, self.g.row, col, gid):
                    n += 1
        for k in range(config.SP_TYPES):
            dflt = D.default_sp(snap, k, snd)
            if not dflt:
                continue
            for j, gid in enumerate(dflt):
                if self.st.tables.set_sp_cell(k, self.g.row, j, gid):
                    n += 1
        try:
            self.app.mods.clear_general(self.g.row)
        except Exception:
            pass
        # 批量直写内存绕过了 _apply，快照没跟上 —— reload 读的是快照，
        # 不重读一次的话要关掉弹窗再开才能看到恢复效果。
        try:
            self.st.refresh()
        except Exception as e:
            self._log('恢复默认：refresh 失败 %s: %s' % (type(e).__name__, e))
        self.reload()
        self.app.reload()
        self.lbl_tip.configure(text='已将 %d 格恢复为原版默认值' % n)


class PickDialog(tk.Toplevel):
    """选择要换成哪一条语音。result 为选中的 gid，取消则为 None。"""

    def __init__(self, parent, st, cat, item):
        super().__init__(parent)
        self.st = st
        self.cat = cat
        self.item = item
        self.result = None
        self.title('换成别的语音')
        self.geometry('660x580')     # 多了一行「查找」，整体加高一点，列表不被挤
        self.transient(parent.winfo_toplevel())
        self.grab_set()
        self.mode = tk.StringVar(value='builtin')
        self.cat_var = tk.StringVar()
        self.custom = tk.StringVar()
        self.info = tk.StringVar()
        self._build()
        self._load_cats()

    def _build(self):
        f = ttk.Frame(self, padding=14)
        f.pack(fill='both', expand=True)

        ttk.Label(f, text='当前：%s' % (self.item.file.replace('.g1l', '') or '（空）'),
                  font=FONT_B).pack(anchor='w')
        ttk.Label(f, text='用途：%s   槽位：%s' % (self.item.use or '—', self.item.slot),
                  foreground=COL_DIM).pack(anchor='w', pady=(2, 10))

        ttk.Radiobutton(f, text='使用游戏内置语音', value='builtin',
                        variable=self.mode, command=self._switch).pack(anchor='w')
        box1 = ttk.Frame(f)
        box1.pack(fill='both', expand=True, padx=(20, 0), pady=(4, 10))
        self.box1 = box1
        row = ttk.Frame(box1)
        row.pack(fill='x')
        ttk.Label(row, text='类别').pack(side='left')
        self.cb_cat = ttk.Combobox(row, textvariable=self.cat_var, width=16,
                                   state='readonly')
        self.cb_cat.pack(side='left', padx=(6, 0))
        self.cb_cat.bind('<<ComboboxSelected>>', lambda e: self._fill_list())

        # 搜索：类别只列当前格那 40 条，想换别的武将（诸葛亮在 S_OR_01）根本
        # 翻不到 —— 加了这一行，输编号或人名都跨全部类别找。
        row2 = ttk.Frame(box1)
        row2.pack(fill='x', pady=(6, 0))
        ttk.Label(row2, text='查找').pack(side='left')
        self.kw = tk.StringVar()
        self.ent_kw = ttk.Entry(row2, textvariable=self.kw, width=22)
        self.ent_kw.pack(side='left', padx=(6, 6))
        self.ent_kw.bind('<KeyRelease>', lambda ev: self._fill_list())
        ttk.Label(row2, text='可输入编号（如 289）或人名（如 诸葛），自动跨全部类别',
                  foreground=COL_DIM).pack(side='left')

        self.lst = tk.Listbox(box1, font=FONT, activestyle='none')
        lb = ttk.Scrollbar(box1, orient='vertical', command=self.lst.yview)
        self.lst.configure(yscrollcommand=lb.set)
        self.lst.pack(side='left', fill='both', expand=True, pady=(6, 0))
        lb.pack(side='right', fill='y', pady=(6, 0))
        self.lst.bind('<Double-1>', lambda e: self._ok())
        self.lst.bind('<<ListboxSelect>>', lambda e: self._preview())

        ttk.Radiobutton(f, text='使用自定义编号', value='custom',
                        variable=self.mode, command=self._switch).pack(anchor='w')
        box2 = ttk.Frame(f)
        box2.pack(fill='x', padx=(20, 0), pady=(4, 8))
        self.box2 = box2
        ttk.Label(box2, text='编号').pack(side='left')
        e = ttk.Entry(box2, textvariable=self.custom, width=10)
        e.pack(side='left', padx=(6, 6))
        e.bind('<KeyRelease>', lambda ev: self._check_custom())
        self.ent_custom = e
        ttk.Label(box2, text='例如 016、099；会检查是否与已有语音重名、文件是否齐全',
                  foreground=COL_DIM).pack(side='left')

        ttk.Label(f, textvariable=self.info, foreground=COL_DIM,
                  wraplength=560, justify='left').pack(fill='x', pady=(2, 8))

        foot = ttk.Frame(f)
        foot.pack(fill='x')
        self.btn_ok = ttk.Button(foot, text='确定替换', command=self._ok)
        self.btn_ok.pack(side='right')
        ttk.Button(foot, text='取消', command=self.destroy).pack(side='right', padx=(0, 8))
        ttk.Button(foot, text='试听', command=self._audition).pack(side='left')

    def _load_cats(self):
        cats = sorted(self.cat.categories())
        self.cb_cat.configure(values=[CAT_ALL] + cats)
        cur = self.item.file
        guess = None
        if cur:
            from core import sounddb
            c, _n, _i = sounddb.split_name_text(cur)
            guess = c if c in cats else None
        self.cat_var.set(guess or (cats[0] if cats else CAT_ALL))
        self._fill_list()
        self._switch()

    @staticmethod
    def _hit(row, kw):
        """这一条是否匹配关键词：编号（289）或人名（诸葛）都能命中。"""
        _c, num, _idx, _path, label = row
        k = kw.lower()
        if k in label.lower():
            return True
        if number.is_number(k) and number.to_int(k) == number.to_int(num):
            return True
        return False

    def _fill_list(self):
        self.lst.delete(0, 'end')
        kw = self.kw.get().strip()
        cat = self.cat_var.get()
        if kw:
            # 有关键词就跨类别找，类别下拉在这一刻不参与筛选
            rows = [r for r in self.cat.candidates(None) if self._hit(r, kw)]
            # 同类别的排前面：用户是从「S_MV_01 这格」进来的，换同类的最贴
            cur_cat = cat if cat != CAT_ALL else ''
            rows.sort(key=lambda r: (0 if r[0] == cur_cat else 1, r[0],
                                     number.sort_key(r[1]), number.sort_key(r[2])))
        else:
            rows = self.cat.candidates(None if cat == CAT_ALL else cat)
        self._rows = rows
        for _c, num, _idx, _path, label in rows:
            self.lst.insert('end', '%-10s %s' % (num, label))
        if kw:
            same = sum(1 for r in rows if r[0] == (cat if cat != CAT_ALL else ''))
            self.info.set('搜索「%s」：全部类别 %d 条，其中同类（%s）%d 条，已排在最前。'
                          % (kw, len(rows), cat, same))
            return          # 搜索时不自动选，免得不看列表就点确定
        if cat == CAT_ALL:
            self.info.set('全部类别共 %d 条，建议使用上方「查找」筛选' % len(rows))
        # 定位到与当前相同的编号（同一条，方便看「我现在用的是哪个」）
        for i, (_c, _num, _idx, path, _label) in enumerate(rows):
            if self.item.file and os.path.basename(path) == self.item.file:
                self.lst.selection_set(i)
                self.lst.see(i)
                break

    def _switch(self):
        on = self.mode.get() == 'builtin'
        # Frame 没有 state 选项，只能逐个真实控件设置
        self.lst.configure(state='normal' if on else 'disabled')
        self.cb_cat.configure(state='readonly' if on else 'disabled')
        self.ent_kw.configure(state='normal' if on else 'disabled')
        self.ent_custom.configure(state='disabled' if on else 'normal')
        self.info.set('')
        if not on:
            self._check_custom()

    def _preview(self):
        sel = self.lst.curselection()
        if not sel:
            return
        c, num, idx, path, label = self._rows[sel[0]]
        info = '已选 %s · %s（%s-%s）' % (c, catalog.number_label(num) or '未知', num, idx)
        from core import g1l
        p = g1l.probe(path)
        self.info.set(info + '   ' + p.get('reason', ''))

    def _check_custom(self):
        txt = self.custom.get().strip()
        if not txt:
            self.info.set('')
            return False
        if not number.is_number(txt):
            self.info.set('编号只能为数字')
            return False
        n = number.to_int(txt)
        exists = self.cat.numbers()
        same = [x for x in exists if number.to_int(x[0]) == n]
        files = self.cat.seqs_of(txt)
        total = sum(len(v) for v in files.values())
        if total == 0:
            self.info.set('编号 %s 在语音目录中没有任何文件。\n'
                          '请先将录音放入 SND\\VOICE\\Battle / Strategy，'
                          '文件名形如 B_OK_%s_01.g1l。' % (txt, txt.rjust(3, '0')))
            return False
        who = same[0][1] if same else ''
        parts = ['编号 %s 共 %d 个文件' % (txt, total)]
        if who and who != '未知':
            if number.to_int(txt) < 98 or who in ('内政报告', '战斗报告'):
                parts.append('属于通用声型「%s」' % who)
            else:
                parts.append('属于「%s」的专属语音' % who)
        miss = []
        for c, idxs in sorted(files.items()):
            for idx in idxs:
                if not os.path.exists(os.path.join(config.voice_dir(
                        'Battle' if c.startswith('B_') or c.startswith('DUEL') else 'Strategy'),
                        '%s_%s_%s.g1l' % (c, txt, idx))):
                    miss.append('%s_%s_%s' % (c, txt, idx))
        if miss:
            parts.append('其中 %d 格将找不到对应文件：%s'
                         % (len(miss), ', '.join(miss[:4])))
        self.info.set('；'.join(parts))
        return True

    def _audition(self):
        if self.mode.get() == 'builtin':
            sel = self.lst.curselection()
            if not sel:
                return
            path = self._rows[sel[0]][3]
        else:
            files = self.cat.seqs_of(self.custom.get().strip())
            path = ''
            for c, idxs in files.items():
                for idx in idxs:
                    cand = os.path.join(
                        config.voice_dir('Battle' if (c.startswith('B_') or c.startswith('DUEL'))
                                         else 'Strategy'),
                        '%s_%s_%s.g1l' % (c, self.custom.get().strip(), idx))
                    if os.path.exists(cand):
                        path = cand
                        break
                if path:
                    break
        if not path:
            self.info.set('没有可试听的语音文件')
            return
        ok, msg = self.app_player().play(path)
        self.info.set(('正在播放 %s' % os.path.basename(path)) if ok else msg)

    def app_player(self):
        w = self.master
        while w is not None and not hasattr(w, 'player'):
            w = w.master
        return w.player

    def _ok(self):
        _logline('点确定：mode=%s 查找=%r 类别=%r 选中=%s 列表=%d 条'
                 % (self.mode.get(), self.kw.get().strip(), self.cat_var.get(),
                    self.lst.curselection(), len(self._rows)))
        if self.mode.get() == 'builtin':
            sel = self.lst.curselection()
            if not sel:
                self.info.set('尚未选中任何条目，请先在列表中选择一条，再点击「确定替换」。')
                _logline('确定作废：列表里没选中任何一条')
                return
            path = self._rows[sel[0]][3]
        else:
            txt = self.custom.get().strip()
            if not self._check_custom():
                _logline('确定作废：自定义编号 %r 没通过检查' % txt)
                return
            files = self.cat.seqs_of(txt)
            path = ''
            want_cat = self.cat_var.get()
            order = [want_cat] + [c for c in files if c != want_cat]
            for c in order:
                for idx in files.get(c, []):
                    sub = 'Battle' if (c.startswith('B_') or c.startswith('DUEL')) else 'Strategy'
                    cand = os.path.join(config.voice_dir(sub),
                                        '%s_%s_%s.g1l' % (c, txt, idx))
                    if os.path.exists(cand):
                        path = cand
                        break
                if path:
                    break
        if not path:
            self.info.set('没有可用的语音文件')
            _logline('确定作废：没有可用的文件')
            return
        gid = self.cat.db.gid_of(os.path.basename(path))
        if not gid:
            _logline('确定作废：语音表里没登记 %s' % os.path.basename(path))
            messagebox.showerror(
                '游戏语音表中尚未登记该文件',
                '游戏语音表中未登记 %s。\n\n'
                '该文件虽已放入目录，但尚未被游戏加载。\n'
                '处理方法：重启游戏，或先将文件放入语音目录后重启游戏再试。'
                % os.path.basename(path), parent=self)
            return
        if gid == self.item.gid:
            # 默认会选中「当前正在用的这条」，不看列表直接点确定就是空转，
            # 看起来像「改了没反应」。这里说清楚，顺手把怎么找诸葛亮也提示了。
            self.info.set('所选条目与当前条目相同（%s），替换不会产生变化。\n'
                          '如需更换为其他语音，请在「查找」中输入编号或人名，'
                          '例如 289 或 诸葛。' % os.path.basename(path))
            _logline('确定作废：选中的还是当前这条 %s' % os.path.basename(path))
            return
        _logline('确定生效：%s -> %s（gid %s）'
                 % (self.item.file, os.path.basename(path), gid))
        self.result = gid
        self.destroy()
