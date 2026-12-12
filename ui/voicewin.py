# -*- coding: utf-8 -*-
"""编号下的语音文件管理：看清单、试听、替换、新增、批量导入、恢复。

从「语音编号管理」窗口的「语音文件…」进入，也可以由主窗口直接打开。
两种准备语音的方式在这里合流：

  模式一  自己把转好的 g1l 丢进游戏 SND\\VOICE —— 点「重新扫描」就看得到
  模式二  给一个 mp3 / wav / ogg —— 点「替换为…」或「批量导入」自动转成 g1l

本工具动过的文件会打「已改 / 新增」标记并记录在 data/voice_edit.json，
替换前把原文件备份到 data/voice_backup/，「恢复」一键还原。

只操作**磁盘文件**，改完自动把新文件补链到游戏内存表（core/voicelink.py）；
没连上游戏时只写磁盘，连上后点一次「重新扫描」就会补上。
"""
import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from core import catalog, config, number, sndenc, voiceedit as V
from core import pack as packmod
from core import patch as patchmod, voicelink
from ui import util

FONT = ('Microsoft YaHei UI', 9)
FONT_B = ('Microsoft YaHei UI', 9, 'bold')
FONT_T = ('Microsoft YaHei UI', 12, 'bold')
COL_DIM = '#6b7280'
COL_CHANGED = '#7a4ecd'
COL_ADDED = '#1a7f5a'
COL_BAD = '#c0392b'

AUDIO_TYPES = [
    ('音频 / 游戏语音',
     '*.mp3 *.wav *.ogg *.oga *.flac *.aif *.aiff *.au *.caf '
     '*.m4a *.aac *.wma *.g1l *.kvs'),
    ('所有文件', '*.*'),
]


def number_options():
    """编号下拉：内置名称 + 磁盘上扫到的 + 自定义名称 + 本工具加过文件的。"""
    store = {}

    def put(txt):
        n = number.to_int(txt)
        if n >= 0:
            store.setdefault(number.pad3(n), txt)

    for k in catalog.number_names():
        put(k)
    try:
        packs, _u = packmod.scan_dir(config.voice_dir())
        for k in packs:
            put(k)
    except Exception:
        pass
    try:
        from core import nummeta
        for k in nummeta.items():
            put(k)
    except Exception:
        pass
    for rec in V.items().values():
        put(str(rec.get('num', '')))
    out = []
    for key in sorted(store, key=number.sort_key):
        name = catalog.number_label(store[key]) or ''
        out.append((store[key], ('%s %s' % (store[key], name)).rstrip()))
    return out


class VoiceWindow(tk.Toplevel):
    """一个编号下所有语音格的清单与改动。"""

    def __init__(self, app, num_text=None):
        super().__init__(app)
        self.app = app
        self.title('编号语音文件')
        self.geometry('1040x660')
        self.minsize(860, 480)
        self.transient(app)
        self._slots = []
        self._opts = []
        self.num = tk.StringVar()
        self.kw = tk.StringVar()
        self.only = tk.StringVar(value='全部')
        self.lbl_info = None
        self._busy = False
        self._build()
        self._reload_options(num_text)
        self.reload()

    # ---------------- 布局 ----------------
    def _build(self):
        head = ttk.Frame(self, padding=(14, 10, 14, 2))
        head.pack(fill='x')
        ttk.Label(head, text='编号语音文件', font=FONT_T).pack(side='left')
        ttk.Label(head, text='替换 / 新增 / 备份 / 恢复',
                  foreground=COL_DIM).pack(side='left', padx=(12, 0))

        ttk.Label(self, padding=(14, 0, 14, 6), foreground=COL_DIM,
                  wraplength=1000, justify='left',
                  text='两种模式：① 自己把转好的 g1l 放进游戏 SND\\VOICE，点「重新扫描」即可列出；'
                       '② 直接给 mp3 / wav / ogg，工具转成游戏 g1l 放进去。'
                       '替换前自动备份原文件，纯新增按游戏命名规律生成文件名。'
                       '选好文件即替换，改完自动同步到游戏内存表（未连游戏时只写磁盘，'
                       '连上后点「重新扫描」补上）。'
                       '双击某行 = 选音频替换 / 新增，点行末「▶」试听。'
                  ).pack(fill='x')

        bar = ttk.Frame(self, padding=(14, 0))
        bar.pack(fill='x')
        ttk.Label(bar, text='编号').pack(side='left')
        self.cb_num = ttk.Combobox(bar, textvariable=self.num, width=24,
                                   state='readonly', font=FONT)
        self.cb_num.pack(side='left', padx=(6, 10))
        self.cb_num.bind('<<ComboboxSelected>>', lambda e: self.reload())
        ttk.Button(bar, text='重新扫描', width=10,
                   command=self.rescan).pack(side='left')
        ttk.Label(bar, text='查找').pack(side='left', padx=(14, 0))
        e = ttk.Entry(bar, textvariable=self.kw, width=16)
        e.pack(side='left', padx=(6, 4))
        e.bind('<KeyRelease>', lambda ev: self._fill())
        cb = ttk.Combobox(bar, textvariable=self.only, width=12,
                          state='readonly', values=('全部', '只看改动', '只看已有',
                                                    '只看缺失'))
        cb.pack(side='left', padx=(6, 0))
        cb.bind('<<ComboboxSelected>>', lambda ev: self._fill())
        self.lbl_count = ttk.Label(bar, text='', foreground=COL_DIM)
        self.lbl_count.pack(side='right')

        wrap = ttk.Frame(self, padding=(14, 8, 14, 0))
        wrap.pack(fill='both', expand=True)
        cols = ('file', 'where', 'state', 'dur', 'size', 'src', 'play')
        self.tree = ttk.Treeview(wrap, columns=cols, show='headings',
                                 selectmode='extended')
        for c, t, w in zip(cols, ('文件名', '游戏位置', '状态', '时长', '大小',
                                  '来源音频', '试听'),
                           (230, 190, 80, 80, 90, 260, 62)):
            self.tree.heading(c, text=t)
            if c == 'play':
                self.tree.column(c, width=w, minwidth=w, anchor='center',
                                 stretch=False)
            else:
                self.tree.column(c, width=w, anchor='w',
                                 stretch=(c in ('file', 'src')))
        ys = ttk.Scrollbar(wrap, orient='vertical', command=self.tree.yview)
        xs = ttk.Scrollbar(wrap, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        ys.grid(row=0, column=1, sticky='ns')
        xs.grid(row=1, column=0, sticky='ew')
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)
        self.tree.tag_configure('changed', foreground=COL_CHANGED)
        self.tree.tag_configure('added', foreground=COL_ADDED)
        self.tree.tag_configure('missing', foreground=COL_DIM)
        self.tree.bind('<Button-1>', lambda ev: self._click(ev))
        self.tree.bind('<Double-1>', lambda ev: self._dbl(ev))
        self.tree.bind('<Return>', lambda ev: self.play_sel())
        self.tree.bind('<<TreeviewSelect>>', lambda ev: self._update_buttons())

        tip = ttk.Frame(self, padding=(14, 4))
        tip.pack(fill='x')
        self.lbl_info = ttk.Label(tip, text='', foreground=COL_DIM,
                                  wraplength=1000, justify='left')
        self.lbl_info.pack(fill='x')

        foot = ttk.Frame(self, padding=(14, 4, 14, 10))
        foot.pack(fill='x')
        self.btn_play = ttk.Button(foot, text='试听', width=8,
                                   command=self.play_sel)
        self.btn_play.pack(side='left')
        self.btn_one = ttk.Button(foot, text='替换为音频…', width=14,
                                  command=self.replace_one)
        self.btn_one.pack(side='left', padx=(8, 0))
        ttk.Button(foot, text='批量导入文件…', width=15,
                   command=lambda: self.batch(files=True)).pack(side='left', padx=(8, 0))
        ttk.Button(foot, text='批量导入文件夹…', width=17,
                   command=lambda: self.batch(files=False)).pack(side='left', padx=(8, 0))
        self.btn_restore = ttk.Button(foot, text='恢复选中', width=11,
                                      command=self.restore_sel)
        self.btn_restore.pack(side='left', padx=(8, 0))
        ttk.Button(foot, text='恢复全部改动', width=14,
                   command=self.restore_all).pack(side='left', padx=(8, 0))
        ttk.Button(foot, text='关闭', width=8,
                   command=self.destroy).pack(side='right')

    # ---------------- 数据 ----------------
    def _reload_options(self, num_text=None):
        self._opts = number_options()
        self.cb_num['values'] = [label for _n, label in self._opts]
        want = str(num_text or self.num.get() or '')
        if want:
            for n, label in self._opts:
                if number.equal(n, want) or label.startswith(want + ' '):
                    self.num.set(label)
                    return
        if self._opts and not self.num.get():
            self.num.set(self._opts[0][1])

    def _cur_num(self):
        label = (self.num.get() or '').strip()
        for n, lab in self._opts:
            if lab == label:
                return n
        return label.split(' ')[0] if label else ''

    def reload(self):
        if self._busy:
            return
        V.reload()
        self._reload_options()
        num = self._cur_num()
        if not num:
            self._slots = []
            self._fill()
            return
        self.configure(cursor='watch')
        try:
            self._slots = V.slots_for(num)
        except Exception as e:
            self._say('读取语音清单失败：%s' % e, COL_BAD)
            self._slots = []
        self.configure(cursor='')
        self._fill()

    def rescan(self):
        """重新扫描 = 重读磁盘清单 + 补一次可能欠着的自动同步。"""
        self.reload()
        msg = self._auto_sync()
        if msg:
            self._say(msg)

    def _say(self, text, color=None):
        if self.lbl_info is not None:
            self.lbl_info.configure(text=text,
                                    foreground=color or COL_DIM)

    def _sync_disk(self):
        """磁盘上增删了语音文件，让已连接的游戏 studio 别再用旧的存在性缓存。"""
        try:
            st = getattr(self.app, 'studio', None)
            if st is not None and getattr(st, 'db', None) is not None:
                st.db.refresh_disk()
        except Exception:
            pass

    def _shown(self):
        kw = (self.kw.get() or '').strip().lower()
        only = self.only.get()
        out = []
        for s in self._slots:
            if only == '只看改动' and s.state not in ('已改', '新增'):
                continue
            if only == '只看已有' and not s.exists:
                continue
            if only == '只看缺失' and s.exists:
                continue
            if kw and kw not in s.filename.lower() and kw not in s.where.lower():
                continue
            out.append(s)
        return out

    def _fill(self):
        rows = self._shown()
        tv = self.tree
        tv.delete(*tv.get_children())
        for s in rows:
            rec = s.edit or {}
            src = os.path.basename(rec.get('src', '')) if rec else ''
            tv.insert('', 'end', iid=s.filename,
                      values=(s.filename, s.where, s.state,
                              ('%.2f 秒' % s.duration) if s.exists else '',
                              ('%d KB' % (s.size // 1024)) if s.exists else '',
                              src,
                              '▶' if s.exists else ''),
                      tags=({'已改': 'changed', '新增': 'added',
                             '缺失': 'missing'}.get(s.state),))
        util.fit_column(tv, 'file', [s.filename for s in rows], 230, FONT)
        changed = sum(1 for s in self._slots if s.state in ('已改', '新增'))
        exist = sum(1 for s in self._slots if s.exists)
        self.lbl_count.configure(
            text='共 %d 格 · 已有 %d · 本工具改动 %d' % (len(self._slots), exist, changed))
        self._update_buttons()

    def _update_buttons(self):
        sel = self.tree.selection()
        slots = [s for s in self._slots if s.filename in sel]
        try:
            self.btn_play.configure(state='normal' if any(s.exists for s in slots)
                                    else 'disabled')
            self.btn_one.configure(state='normal' if len(slots) == 1 else 'disabled')
            self.btn_restore.configure(
                state='normal' if any(s.can_restore for s in slots) else 'disabled')
        except Exception:
            pass

    def _sel_slots(self):
        sel = set(self.tree.selection())
        return [s for s in self._slots if s.filename in sel]

    # ---------------- 行内「▶ 试听」 ----------------
    def _hit_play(self, ev):
        """点击是否落在最右「试听」那一格；是则返回该行 iid。"""
        tv = self.tree
        if tv.identify_region(ev.x, ev.y) != 'cell':
            return None
        if tv.identify_column(ev.x) != '#%d' % len(tv['columns']):
            return None
        return tv.identify_row(ev.y) or None

    def _click(self, ev):
        iid = self._hit_play(ev)
        if not iid:
            return None
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.play_sel()
        return 'break'           # 别让默认处理再把选中状态改掉

    def _dbl(self, ev):
        if self._hit_play(ev):
            return 'break'       # 双击「试听」格只是播放，不要弹选文件窗
        self.replace_one()       # 双击其它格 = 选音频文件替换 / 新增
        return None

    # ---------------- 试听 ----------------
    def play_sel(self):
        slots = [s for s in self._sel_slots() if s.exists]
        if not slots:
            self._say('请先选中一条已有的语音，或点行末「▶」试听')
            return
        s = slots[0]
        ok, msg = self.app.player.play(s.path)
        self._say(('正在播放 %s' % s.filename) if ok else msg,
                  None if ok else COL_BAD)

    # ---------------- 单条替换 ----------------
    def replace_one(self):
        slots = self._sel_slots()
        if len(slots) != 1:
            self._say('请选中一条语音')
            return
        s = slots[0]
        path = filedialog.askopenfilename(
            parent=self, title='选一个音频文件替换 %s' % s.filename,
            filetypes=AUDIO_TYPES)
        if not path:
            return
        self._run_one(s, path)          # 选好文件就替换，不再二次确认

    def _run_one(self, s, path):
        self._busy = True
        self.configure(cursor='watch')
        try:
            info = V.apply_one(self._cur_num(), s.prefix, s.var, path)
            self._sync_disk()
            msg = '%s 完成：%s（%s，%.2f 秒 / %d Hz / %d 声道）' % (
                '替换' if info['kind'] == 'replace' else '新增',
                info['filename'], info['codec'], info['duration'],
                info['rate'], info['channels'])
            tail = self._auto_sync()
            self._say(msg + ('；' + tail if tail else ''))
        except Exception as e:
            messagebox.showerror('转换失败', '%s\n\n%s' % (s.filename, e),
                                 parent=self)
            self._say('失败：%s' % e, COL_BAD)
        finally:
            self._busy = False
            self.configure(cursor='')
            self._sync_disk()
            self.reload()

    # ---------------- 批量 ----------------
    def batch(self, files=True):
        if not sndenc.available():
            messagebox.showerror(
                '缺少编码组件',
                '找不到 libsndfile_x64.dll，无法把音频转成游戏格式。\n'
                '请确认程序完整（exe 里已打包这个组件）。', parent=self)
            return
        if files:
            paths = filedialog.askopenfilenames(
                parent=self, title='选多个音频文件（按文件名自动对应语音格）',
                filetypes=AUDIO_TYPES)
        else:
            d = filedialog.askdirectory(parent=self,
                                        title='选一个装音频文件的文件夹')
            paths = [d] if d else []
        if not paths:
            return
        num = self._cur_num()
        hit, miss, dup = V.plan_batch(num, paths)
        if not hit:
            messagebox.showinfo(
                '没有匹配的文件',
                '没找到能对应到编号 %s 的音频。\n\n'
                '文件名请写成 B_SP_%s_01.mp3（完整目标名，编号要对得上），'
                '或 B_SP_01.mp3（省编号，按当前编号补）。\n\n'
                '不认识的：%s' % (num, num,
                               '、'.join(os.path.basename(x) for x in miss[:6])),
                parent=self)
            return
        # 选完文件直接导入，不再弹确认清单（命中/未匹配情况在结果里一并给出）
        self._busy = True
        self.configure(cursor='watch')
        try:
            def prog(done, total, fn):
                self._say('正在转换 %d / %d：%s' % (done, total, fn))
                self.update_idletasks()
            ok, bad = V.apply_batch(hit, progress=prog)
            msg = '批量完成：成功 %d 条' % len(ok)
            if bad:
                msg += '，失败 %d 条（%s）' % (
                    len(bad), '；'.join('%s %s' % (f, e) for f, e in bad[:3]))
            if miss:
                msg += '；未匹配 %d 个' % len(miss)
            if dup:
                msg += '；重复文件名 %d 个（只取第一个）' % len(dup)
            self._sync_disk()
            tail = self._auto_sync()
            self._say(msg + ('；' + tail if tail else ''),
                      COL_BAD if bad else None)
        finally:
            self._busy = False
            self.configure(cursor='')
            self._sync_disk()
            self.reload()

    # ---------------- 改动后自动同步到游戏内存表 ----------------
    def _auto_sync(self, num=None):
        """磁盘改完立即补链，没有按钮也不确认；返回结果文字（无需同步时为 ''）。

        语音文件窗口只改磁盘；游戏里哪一格用哪个文件是另一套数据。新增的
        文件没有格子引用时，武将编辑页和游戏里都还是老声音（通用声线）。
        """
        num = str(num or self._cur_num() or '')
        if not num:
            return ''
        st = getattr(self.app, 'studio', None)
        if st is None:
            return ('未连接游戏：文件已写入磁盘；连上游戏后点「重新扫描」'
                    '即可同步到内存表')
        try:
            pt = patchmod.Patch(st.proc)
            out = voicelink.apply(st, num, pt,
                                  modstore=getattr(self.app, 'mods', None))
        except Exception as e:
            return '自动同步失败：%s' % e
        finally:
            try:
                self.app.rebuild_studio()
            except Exception:
                pass
        if not out['planned']:
            return ''                       # 全都已挂好，不啰嗦
        txt = ('自动同步：第 %d 行改写 %d 格，登记新语音 %d 个'
               % (out['row'], out['done'], out['registered']))
        if out['bad']:
            txt += '，失败 %d 条（%s）' % (
                len(out['bad']), '；'.join('%s %s' % (x[0], x[1])
                                          for x in out['bad'][:3]))
        if out['skip']:
            txt += '；跳过 %d 格（已是目标文件或别人专属）' % out['skip']
        return txt

    # ---------------- 恢复 ----------------
    def restore_sel(self):
        slots = [s for s in self._sel_slots() if s.can_restore]
        if not slots:
            self._say('选中的行里没有本工具改过的文件')
            return
        if not messagebox.askyesno(
                '确认恢复',
                '恢复 %d 条？\n\n替换过的还原最初备份，新增的直接删掉。'
                % len(slots), parent=self):
            return
        ok, bad = 0, []
        for s in slots:
            try:
                V.restore(s.filename)
                ok += 1
            except Exception as e:
                bad.append((s.filename, str(e)))
        self._say('恢复 %d 条%s' % (ok, ('，失败 %d' % len(bad)) if bad else ''),
                  COL_BAD if bad else None)
        self._sync_disk()
        tail = self._auto_sync()
        if tail:
            self._say('恢复 %d 条；%s' % (ok, tail), COL_BAD if bad else None)
        self.reload()

    def restore_all(self):
        num = self._cur_num()
        n = sum(1 for s in self._slots if s.can_restore)
        if not n:
            self._say('编号 %s 没有需要恢复的改动' % num)
            return
        if not messagebox.askyesno(
                '确认恢复全部',
                '把编号 %s 下本工具改过的 %d 条语音全部还原？' % (num, n),
                parent=self):
            return
        ok, bad = V.restore_all(num)
        msg = '恢复 %d 条%s' % (ok, ('，失败 %d' % len(bad)) if bad else '')
        self._sync_disk()
        tail = self._auto_sync()
        self._say(msg + ('；' + tail if tail else ''), COL_BAD if bad else None)
        self.reload()

    def refresh_from_app(self):
        self.reload()
