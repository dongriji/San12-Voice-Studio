# -*- coding: utf-8 -*-
"""语音编号管理：给自定义编号起名称、写备注。

为什么需要这个窗口
------------------
内置名称来自 data/number_names.json（从「文件信息表」提取的 46 个：098 关羽、
984 年轻男 …）。玩家自己录 / 找来的语音包只有编号没有名字，界面上只能显示
「未知」，批量替换的下拉里也是一串数字，选谁全靠背。

这里给这些编号补上名称（≤ 5 字）与备注（≤ 20 字），存进 data/number_meta.json：
· 名称在**所有界面**生效 —— 武将详情的「对应语音」列、批量替换下拉、
  换语音列表、语音包页；
· 备注只在**本窗口**显示 —— 它是给自己看的备忘，别处没有它的位置。

游戏内置的编号（关羽 098、年轻男 984 …）名称是只读的：它们是游戏声音表里
固定的一批，改了名只会让"内置/自定义"分不清，所以本窗口只允许给它们加备注。

列表数据全部来自磁盘扫描（core.pack.scan_dir），不需要连上游戏，
所以游戏没启动时也能整理名称。
"""
import tkinter as tk
from tkinter import messagebox, ttk

from core import catalog, config, number, nummeta
from core import pack as packmod
from core import voiceedit as VE
from ui import util

FONT = ('Microsoft YaHei UI', 9)
FONT_B = ('Microsoft YaHei UI', 9, 'bold')
FONT_T = ('Microsoft YaHei UI', 12, 'bold')
COL_DIM = '#6b7280'
COL_OWN = '#7a4ecd'          # 自定义名称：和主表的「自建武将」同色，一眼认得出
COL_BAD = '#c0392b'

TITLE = '语音编号管理'


class NumWindow(tk.Toplevel):
    """编号清单：编号 / 名称 / 备注 / 文件数 / 覆盖 / 来源。"""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title(TITLE)
        self.geometry('920x620')
        self.minsize(780, 460)
        self.transient(app)
        self._packs = {}
        self._rows = []
        self.kw = tk.StringVar()
        self._build()
        self.reload()

    # ---------------- 布局 ----------------
    def _build(self):
        head = ttk.Frame(self, padding=(14, 10, 14, 2))
        head.pack(fill='x')
        ttk.Label(head, text='语音编号管理', font=FONT_T).pack(side='left')
        ttk.Label(head, text='为自定义编号补上名称与备注',
                  foreground=COL_DIM).pack(side='left', padx=(12, 0))

        ttk.Label(self, padding=(14, 0, 14, 6), foreground=COL_DIM,
                  wraplength=880, justify='left',
                  text='游戏内置语音的名称固定，不可更改，只能添加备注；'
                       '其余编号可自定义名称，名称在所有界面显示，备注仅在本窗口显示。'
                       '名称限 %d 字，备注限 %d 字。'
                       % (nummeta.NAME_LIMIT, nummeta.NOTE_LIMIT)).pack(fill='x')

        bar = ttk.Frame(self, padding=(14, 0))
        bar.pack(fill='x')
        ttk.Label(bar, text='查找').pack(side='left')
        ent = ttk.Entry(bar, textvariable=self.kw, width=24)
        ent.pack(side='left', padx=(6, 6))
        ent.bind('<KeyRelease>', lambda e: self._fill())
        ttk.Label(bar, text='可输入编号、名称或备注', foreground=COL_DIM).pack(side='left')
        self.btn_refresh = ttk.Button(bar, text='重新扫描', width=10,
                                      command=self.reload)
        self.btn_refresh.pack(side='right')
        self.lbl_count = ttk.Label(bar, text='', foreground=COL_DIM)
        self.lbl_count.pack(side='right', padx=(0, 10))

        wrap = ttk.Frame(self, padding=(14, 8, 14, 0))
        wrap.pack(fill='both', expand=True)
        cols = ('num', 'name', 'note', 'files', 'cover', 'edited', 'src')
        self.tree = ttk.Treeview(wrap, columns=cols, show='headings',
                                 selectmode='browse')
        for c, t, w in zip(cols, ('编号', '名称', '备注', '文件数', '覆盖',
                                  '改动', '来源'),
                           (90, 150, 250, 80, 130, 70, 120)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor='w',
                             stretch=(c in ('name', 'note')))
        ys = ttk.Scrollbar(wrap, orient='vertical', command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
        self.tree.pack(side='left', fill='both', expand=True)
        ys.pack(side='right', fill='y')
        self.tree.tag_configure('own', foreground=COL_OWN)
        self.tree.bind('<Double-1>', lambda e: self.edit())
        self.tree.bind('<Return>', lambda e: self.edit())
        self.tree.bind('<<TreeviewSelect>>', lambda e: self._update_buttons())

        foot = ttk.Frame(self, padding=(14, 8, 14, 10))
        foot.pack(fill='x')
        self.btn_edit = ttk.Button(foot, text='编辑名称与备注…', width=16,
                                   command=self.edit)
        self.btn_edit.pack(side='left')
        self.btn_voice = ttk.Button(foot, text='语音文件…', width=12,
                                    command=self.open_voice)
        self.btn_voice.pack(side='left', padx=(8, 0))
        self.btn_clear = ttk.Button(foot, text='清除自定义', width=12,
                                    command=self.clear_own)
        self.btn_clear.pack(side='left', padx=(8, 0))
        ttk.Button(foot, text='关闭', width=8,
                   command=self.destroy).pack(side='right')
        ttk.Label(foot, text='语音文件… 可替换 / 新增 / 试听 / 恢复；'
                             '也可自己把 g1l 放进 SND\\VOICE 后重新扫描。',
                  foreground=COL_DIM, wraplength=470, justify='left').pack(
            side='left', padx=(14, 0))

    # ---------------- 数据 ----------------
    def reload(self):
        """扫一遍磁盘，重算编号清单。不碰游戏进程，所以什么时候都能点。"""
        self.configure(cursor='watch')
        VE.reload()
        try:
            packs, _unknown = packmod.scan_dir(config.voice_dir())
        except Exception:
            packs = {}
        self._packs = {num: packmod.Pack(num, items) for num, items in packs.items()}
        self._gather()
        self._fill()
        self.configure(cursor='')

    @staticmethod
    def _rec(store, n):
        r = store.get(n)
        if r is None:
            r = store[n] = {'key': '', 'disk': '', 'builtin': '',
                            'own_name': '', 'own_note': '',
                            'files': 0, 'cells': 0, 'types': 0}
        return r

    def _gather(self):
        """合并三个来源：内置名称、磁盘上的编号、玩家自定义名称。"""
        store = {}
        for k, nm in catalog.number_names().items():
            n = number.to_int(k)
            if n < 0:
                continue
            r = self._rec(store, n)
            r['builtin'] = nm
            r['key'] = r['key'] or k
        for num, p in self._packs.items():
            n = number.to_int(num)
            if n < 0:
                continue
            r = self._rec(store, n)
            r['disk'] = num
            r['files'] = len(p)
            cells, types = p.covers
            r['cells'], r['types'] = len(cells), len(types)
        for k, rec in nummeta.items().items():
            n = number.to_int(k)
            if n < 0:
                continue
            r = self._rec(store, n)
            r['own_name'] = rec.get('name') or ''
            r['own_note'] = rec.get('note') or ''

        # 旧版本允许给内置编号改名，那些记录留着只会让人以为还能改回去：
        # 就地清掉名称、只留备注（写不成也不影响显示，下面照样以内置名为准）。
        for n, r in store.items():
            if r['builtin'] and r['own_name']:
                try:
                    nummeta.set_meta(number.pad3(n), '', r['own_note'])
                except Exception:
                    pass
                r['own_name'] = ''

        rows = []
        for n in sorted(store):
            r = store[n]
            text = r['disk'] or r['key'] or number.pad3(n)
            name = r['builtin'] or r['own_name']
            # 内置编号只有备注算自定义，名称不算（它改不了）
            own = bool(r['own_note'] or (r['own_name'] and not r['builtin']))
            if r['builtin']:
                src = '内置'
            elif own:
                src = '自定义'
            else:
                src = '未命名'
            rows.append({'num_text': text, 'num': n,
                         'name': name or '—', 'name_raw': name,
                         'note': r['own_note'], 'files': r['files'],
                         'cover': ('%d 格 / %d 类' % (r['cells'], r['types']))
                         if r['files'] else '',
                         'src': src, 'own': own,
                         'builtin': r['builtin'],
                         'own_name': r['own_name'], 'own_note': r['own_note']})
        self._rows = rows

    def _shown(self):
        kw = (self.kw.get() or '').strip().lower()
        if not kw:
            return self._rows
        return [r for r in self._rows
                if kw in r['num_text'].lower()
                or kw in (r['name_raw'] or '').lower()
                or kw in (r['note'] or '').lower()
                or kw in r['src']]

    def _fill(self):
        rows = self._shown()
        tv = self.tree
        tv.delete(*tv.get_children())
        for r in rows:
            edited = VE.edit_count(r['num_text'])
            tv.insert('', 'end', iid=r['num_text'],
                      values=(r['num_text'], r['name'], r['note'],
                              r['files'] or '', r['cover'],
                              edited or '', r['src']),
                      tags=('own',) if r['own'] else ())
        # 列宽跟着内容走：自定义名称可以有 5 个字，固定宽度会把末字切掉
        util.fit_column(tv, 'name', [r['name'] for r in self._rows], 150, FONT)
        util.fit_column(tv, 'note', [r['note'] for r in self._rows], 250, FONT)
        util.fit_column(tv, 'src', [r['src'] for r in self._rows], 120, FONT)
        own = sum(1 for r in self._rows if r['own'])
        edits = sum(VE.edit_count(r['num_text']) for r in self._rows)
        self.lbl_count.configure(
            text='共 %d 个编号 · 自定义 %d 个 · 改过 %d 条语音'
                 % (len(self._rows), own, edits))
        self._update_buttons()

    def _update_buttons(self):
        row = self._sel_row()
        state = 'normal' if row else 'disabled'
        # 内置编号只能改备注，按钮文字跟着选中行走，别让人误以为能改名
        builtin = bool(row and row['builtin'])
        try:
            self.btn_edit.configure(
                state=state,
                text='编辑备注…' if builtin else '编辑名称与备注…')
            self.btn_clear.configure(
                state=state,
                text='清除备注' if builtin else '清除自定义')
            self.btn_voice.configure(state=state)
        except Exception:
            pass

    def open_voice(self):
        """打开「编号语音文件」窗口，带上当前选中的编号。"""
        row = self._sel()
        if not row:
            return
        return self.app.open_voicewin(row['num_text'])

    # ---------------- 编辑 ----------------
    def _sel_row(self):
        sel = self.tree.selection()
        if not sel:
            return None
        return next((r for r in self._rows if r['num_text'] == sel[0]), None)

    def _sel(self):
        row = self._sel_row()
        if row is None:
            messagebox.showinfo('请先选择编号', '请先在上方列表中选择一行。', parent=self)
        return row

    def edit(self):
        row = self._sel()
        if not row:
            return
        dlg = NumEdit(self, row)
        self.wait_window(dlg)
        if dlg.saved:
            self.reload()
            self.app.refresh_names()

    def clear_own(self):
        row = self._sel()
        if not row:
            return
        if row['builtin']:
            if not row['own_note']:
                messagebox.showinfo('无需清除', '编号 %s 是游戏内置语音，名称固定，'
                                    '且没有备注。' % row['num_text'], parent=self)
                return
            if not messagebox.askyesno(
                    '确认清除',
                    '要清除编号 %s（%s）的备注吗？\n\n名称不受影响。'
                    % (row['num_text'], row['builtin']), parent=self):
                return
            nummeta.clear(row['num_text'])
            self.reload()
            self.app.refresh_names()
            return
        if not row['own']:
            messagebox.showinfo('无需清除', '编号 %s 没有自定义名称或备注。'
                                % row['num_text'], parent=self)
            return
        if not messagebox.askyesno(
                '确认清除',
                '要清除编号 %s 的自定义名称与备注吗？\n\n'
                '清除后回到%s。' % (
                    row['num_text'],
                    '内置名称「%s」' % row['builtin'] if row['builtin']
                    else '「未命名」'),
                parent=self):
            return
        nummeta.clear(row['num_text'])
        self.reload()
        self.app.refresh_names()

    def refresh_from_app(self):
        """主窗口重读过数据之后（装补丁 / 重放配置）跟着重扫一遍。"""
        self.reload()


class NumEdit(tk.Toplevel):
    """名称 / 备注编辑框。模态：grab_set 之后必须 wait_window 才拿得到结果，
    否则读到的还是 None（这个坑在「换成别的语音」窗口里踩过一次）。

    游戏内置编号（row['builtin'] 非空）走另一条路：名称栏只读显示内置名，
    只能填备注，标题与提示语也相应变化。
    """

    def __init__(self, parent, row):
        super().__init__(parent)
        self.parent_win = parent
        self.row = row
        self.builtin = bool(row['builtin'])
        self.saved = False
        self.title('编号 %s 的备注' % row['num_text'] if self.builtin
                   else '编号 %s 的名称与备注' % row['num_text'])
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        self.name = tk.StringVar(
            value=row['builtin'] if self.builtin else (row['own_name'] or ''))
        self.note = tk.StringVar(value=row['own_note'] or '')
        self._build()
        self._limit(self.name, nummeta.NAME_LIMIT)
        self._limit(self.note, nummeta.NOTE_LIMIT)
        self._sync()

    def _build(self):
        f = ttk.Frame(self, padding=16)
        f.pack(fill='both', expand=True)

        ttk.Label(f, text='编号 %s' % self.row['num_text'], font=FONT_T).pack(anchor='w')
        if self.builtin:
            sub = '游戏内置语音：%s（名称不可更改）' % self.row['builtin']
        else:
            sub = '内置名称：无（自定义编号）'
        ttk.Label(f, text=sub, foreground=COL_DIM).pack(anchor='w', pady=(2, 10))

        r1 = ttk.Frame(f)
        r1.pack(fill='x')
        ttk.Label(r1, text='名称', width=6).pack(side='left')
        self.ent_name = ttk.Entry(r1, textvariable=self.name, width=22, font=FONT)
        self.ent_name.pack(side='left')
        if self.builtin:
            # readonly 而不是 disabled：字看得清、能选中复制，但改不了
            self.ent_name.configure(state='readonly')
        self.lbl_name_cnt = ttk.Label(r1, text='', foreground=COL_DIM)
        self.lbl_name_cnt.pack(side='left', padx=(8, 0))

        r2 = ttk.Frame(f)
        r2.pack(fill='x', pady=(8, 0))
        ttk.Label(r2, text='备注', width=6).pack(side='left')
        self.ent_note = ttk.Entry(r2, textvariable=self.note, width=30, font=FONT)
        self.ent_note.pack(side='left')
        self.lbl_note_cnt = ttk.Label(r2, text='', foreground=COL_DIM)
        self.lbl_note_cnt.pack(side='left', padx=(8, 0))

        self.lbl_hint = ttk.Label(f, text='', foreground=COL_DIM, wraplength=400,
                                  justify='left')
        self.lbl_hint.pack(fill='x', pady=(10, 0))

        foot = ttk.Frame(f)
        foot.pack(fill='x', pady=(12, 0))
        ttk.Button(foot, text='保存', width=8, command=self._ok).pack(side='right')
        ttk.Button(foot, text='取消', width=8,
                   command=self.destroy).pack(side='right', padx=(0, 8))
        ttk.Button(foot, text='清除备注' if self.builtin else '清除自定义', width=12,
                   command=self._clear).pack(side='left')

        self.bind('<Return>', lambda e: self._ok())
        self.bind('<Escape>', lambda e: self.destroy())

    def _limit(self, var, limit):
        """按字符截断。用 trace 而不是 validate，中文输入法组字时才不会被拦。"""
        def cb(*_a):
            v = var.get()
            if len(v) > limit:
                var.set(v[:limit])
            self._sync()
        var.trace_add('write', cb)

    def _sync(self):
        if self.builtin:
            self.lbl_name_cnt.configure(text='内置名称，不可更改')
        else:
            self.lbl_name_cnt.configure(
                text='%d / %d' % (len(self.name.get()), nummeta.NAME_LIMIT))
        self.lbl_note_cnt.configure(
            text='%d / %d' % (len(self.note.get()), nummeta.NOTE_LIMIT))
        if self.builtin:
            self.lbl_hint.configure(
                text='当前编号为游戏内置语音，名称不可更改；备注仅在本窗口显示，'
                     '限 %d 字。' % nummeta.NOTE_LIMIT,
                foreground=COL_DIM)
            return
        name = self.name.get().strip()
        hint = '名称在所有界面显示，备注只在本窗口显示；名称留空则沿用内置名称。'
        dup = self._dup_of(name)
        if dup:
            hint = '⚠ 编号 %s 也叫「%s」，两处在下拉里会分不清。' % dup
        elif name and not self.row['builtin'] and name == self.row['num_text']:
            hint = '名称与编号相同，起不到区分作用。'
        self.lbl_hint.configure(
            text=hint, foreground=COL_BAD if dup else COL_DIM)

    def _dup_of(self, name):
        """同一名称是否已经被别的编号用了。"""
        if not name:
            return None
        for r in self.parent_win._rows:
            if r['num_text'] == self.row['num_text']:
                continue
            if (r['name_raw'] or '') == name:
                return r['num_text']
        return None

    def _ok(self):
        # 内置编号的名称取自 number_names.json，不落进 number_meta.json
        name = '' if self.builtin else self.name.get().strip()
        note = self.note.get().strip()
        if not name and not note:
            self._clear()
            return
        try:
            nummeta.set_meta(self.row['num_text'], name, note)
        except Exception as e:
            messagebox.showerror('保存失败', str(e), parent=self)
            return
        self.saved = True
        self.destroy()

    def _clear(self):
        try:
            nummeta.clear(self.row['num_text'])
        except Exception as e:
            messagebox.showerror('清除失败', str(e), parent=self)
            return
        self.saved = True
        self.destroy()
