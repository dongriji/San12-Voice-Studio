# -*- coding: utf-8 -*-
"""把「武将 / 表 / soundID」拼成一份可以直接喂给界面的数据。

对每个武将产出：
    row        实际生效的语音行（声型，自建武将则是名字重定向的槽位）
    num        从关联文件名里反推出来的「文件编号」（如 098、984、016）
    entries[]  内政 44 + 战场 12 + 单挑 12 = 68 个格，逐格给出 gid / 文件名
    sp[][]     技能：10 个类型 x 5 个变体位
"""
import collections
import struct

from . import config, generals as G, makedata, number, slots as S, sounddb, tables as TB


class Item(object):
    """一个语音格。"""
    __slots__ = ('group', 'tag', 'col', 'slot', 'use', 'gid', 'file', 'path',
                 'abs', 'exists', 'sp_type', 'sp_var', 'num_text', 'idx_text')

    def __init__(self, group, tag, col, slot, use, gid, db):
        self.group = group
        self.tag = tag
        self.col = col
        self.slot = slot
        self.use = use
        self.gid = gid
        self.sp_type = None
        self.sp_var = None
        # 文件名 / 编号 / 序号直接从 soundID 表项上取，不再重复算一遍：
        # 一屏 695 位武将 x 68 格 = 4.7 万个 Item，省下的都是真时间。
        e = db.get(gid) if gid and gid > 0 else None
        if e is None:
            self.path = ''
            self.file = ''
            self.abs = ''
            self.exists = False
            self.num_text = ''
            self.idx_text = ''
        else:
            self.path = e.path
            self.file = e.file
            # 游戏表里存的是相对路径，播放/检查存在性必须用绝对路径
            self.abs = db.abs_path(gid)
            self.exists = db.exists(gid)
            num = getattr(e, 'num_text', None)
            if num is None:
                _cat, num, idx = sounddb.split_name_text(self.file)
                self.num_text, self.idx_text = num, idx
            else:
                self.num_text, self.idx_text = num, e.idx_text

    @property
    def empty(self):
        return not self.file

    @property
    def number(self):
        """本格文件对应的文件编号，保留原文（'098' 不会变成 98）。空则 ''。"""
        return self.num_text

    def as_dict(self):
        return {'group': self.group, 'tag': self.tag, 'col': self.col,
                'slot': self.slot, 'use': self.use, 'gid': self.gid,
                'file': self.file, 'path': self.path, 'abs': self.abs,
                'exists': self.exists,
                'sp_type': self.sp_type, 'sp_var': self.sp_var,
                'num_text': self.num_text, 'idx_text': self.idx_text}


class Studio(object):
    def __init__(self, readonly=False):
        from . import mem as M
        self.proc = M.Proc(readonly=readonly)
        self.tables = TB.Tables(self.proc)
        self.db = sounddb.SoundDB(self.proc)
        self._num_row_cache = {}
        self.refresh()

    def refresh(self):
        """一次性把四张表读进内存，之后所有查询都在本地算。

        696 个武将 x 68 格 = 4.7 万次查询，逐格读内存要十几秒；
        整表读一次只有约 0.5 MB，瞬间完成。
        """
        self.base, self.generals = G.load_all(self.proc)
        self._num_row_cache = {}
        self.byid = G.load_byid(self.proc)
        G.apply_byid(self.generals, self.byid)
        # 自建武将本局没进内存总表时，从存档目录的 MakeData.s12 补进来（loaded=False）。
        # 这样主菜单下也能看见、能编辑；改动走「按名字重定向」，进剧本自动接上。
        self.offline = makedata.attach(self.generals, self.byid)
        self._snap = {}
        p = self.proc
        for tag in ('A', 'B', 'C'):
            rows = self.tables.rows(tag)
            cols = self.tables.cols(tag)
            raw = p.read(self.tables.base(tag), rows * cols * 4)
            if raw and len(raw) >= rows * cols * 4:
                flat = struct.unpack('<%di' % (rows * cols), raw)
                self._snap[tag] = [list(flat[r * cols:(r + 1) * cols])
                                   for r in range(rows)]
            else:
                self._snap[tag] = [None] * rows
        self._snap['SP'] = []
        for k in range(config.SP_TYPES):
            rows = self.tables.sp_rows
            ptr = self.tables.sp_ptrs[k]
            raw = p.read(ptr, rows * config.SP_COLS * 4)
            if raw and len(raw) >= rows * config.SP_COLS * 4:
                flat = struct.unpack('<%di' % (rows * config.SP_COLS), raw)
                self._snap['SP'].append(
                    [list(flat[r * config.SP_COLS:(r + 1) * config.SP_COLS])
                     for r in range(rows)])
            else:
                self._snap['SP'].append([None] * rows)
        self.db.refresh_disk()

    def _row(self, tag, row):
        rows = self._snap.get(tag) or []
        if 0 <= row < len(rows):
            return rows[row]
        return None

    # ---------- 写了内存以后同步本地快照 ----------
    def note_cell(self, tag, row, col, gid):
        """内存写入成功后调用。

        快照是 `refresh()` 时整表读的一份副本，`items()` / `sp()` 都从它出。
        不在这里改一下，弹窗 reload 时读回的还是旧值 —— 表现就是
        「点确定替换没反应，列表还是原来的」。
        """
        rows = self._snap.get(tag)
        if rows and 0 <= row < len(rows) and rows[row] and 0 <= col < len(rows[row]):
            rows[row][col] = gid
            return True
        return False

    def note_sp_cell(self, sp_type, row, var, gid):
        try:
            rows = self._snap['SP'][sp_type]
        except (KeyError, IndexError):
            return False
        if 0 <= row < len(rows) and rows[row] and 0 <= var < len(rows[row]):
            rows[row][var] = gid
            return True
        return False

    # ---------- 单个武将 ----------
    def items(self, g):
        """内政 44 + 战场 12 + 单挑 12。"""
        out = []
        for tag, label, specs in S.GROUPS:
            row = self._row(tag, g.row)
            for col, name, use in specs:
                gid = row[col] if row and col < len(row) else 0
                it = Item(label, tag, col, name, use, gid, self.db)
                out.append(it)
        return out

    def sp(self, g):
        """技能：[[5 个 Item], ...] x 10 类型。"""
        out = []
        for k in range(config.SP_TYPES):
            rows = self._snap['SP'][k] if k < len(self._snap['SP']) else []
            vals = rows[g.row] if 0 <= g.row < len(rows) and rows[g.row] else [0] * config.SP_COLS
            row = []
            for j, gid in enumerate(vals):
                it = Item('技能', 'SP', j, '技能%d' % (k + 1), '', gid, self.db)
                it.sp_type = k
                it.sp_var = j
                row.append(it)
            out.append(row)
        return out

    def number_of(self, g):
        """武将的「文件编号」，返回**字符串原文**，与语音目录里的写法一致。

        关羽 -> '098'（不是 98），袁绍 -> '18'（目录里就是 2 位，没有 018），
        袁术 -> '016'。详见 core/number.py：编号不能当数字处理。

        45 行以内直接用游戏自己的官方编号（与对照表一致）；
        45 行以上（袁术 45 / 杨逊 46 这类新建的）从实际文件里反推。
        """
        from . import defaults as D
        if g.via != 'byid' and g.row in D.DEFAULT_MAP:
            return self.db.text_of_number(D.DEFAULT_MAP[g.row])
        return self._dominant_number(g)

    def number_int(self, g):
        """编号的数值形式，仅用于排序/比较，不要拿去拼文件名。"""
        return number.to_int(self.number_of(g), 0)

    def _slot_numbers(self):
        """语音包槽位行 -> 编号，只读 `slotrows.json` 的绑定快照。

        绝不能拿当前内存行内容反推：用户一旦批量替换过某个槽位，
        那一行的 dominant number 就变了，编号->源行会跟着漂移，
        甚至出现「目标行自己被当成源行」的死循环。绑定时存的整行
        是稳定的，用它反推才靠得住。
        """
        import json
        import os
        from . import config as C
        try:
            with open(os.path.join(C.DATA_DIR, 'patch', 'slotrows.json'),
                      encoding='utf-8') as f:
                data = json.load(f)
        except Exception:
            return {}
        out = {}
        for k, v in (data or {}).items():
            c = collections.Counter()
            for tag in ('A', 'B', 'C'):
                for gid in (v.get(tag) or []):
                    e = self.db.get(gid)
                    if e is not None and getattr(e, 'num_text', None):
                        c[e.num_text] += 1
            if c:
                out[int(k)] = c.most_common(1)[0][0]
        return out

    def row_of_number(self, num_text):
        """编号 -> 语音包槽位行；没绑在槽位上返回 None。

        内置编号（289 诸葛亮 / 660 吕布 / 403 张角）经 `step_idmode` 落在
        「行号 = 编号」的行，直接 `int(编号)` 就是源行。但用户自己加的语音包
        （016 绑 45 行、099 绑 46 行）行号与编号毫无关系 —— 批量替换若还按
        `int(编号)` 找源行，选 016 会抄到第 16 行（张飞原版语音）。

        判等走 `number.equal`（按数值），所以 '016' / '16' 归一；只在
        `slotrows.json` 登过记的槽位行里找，不会撞上内置名将的编号行，
        也不会因为某一行被改过内容而漂移。
        """
        k = str(num_text)
        if k in self._num_row_cache:
            return self._num_row_cache[k]
        found = None
        for row, num in self._slot_numbers().items():
            if number.equal(num, k):
                found = row
                break
        self._num_row_cache[k] = found
        return found

    def source_row(self, num_text):
        """批量替换的源行：语音包槽位优先，内置编号回退到「行号 = 编号」。

        集中放在 core 里，界面和自检共用同一套判断，免得两处各写一遍又跑偏。
        """
        n = number.to_int(num_text)
        if n < 0:
            return None
        if self.tables.a_rows > 45:
            row = self.row_of_number(num_text)
            if row is not None:
                return row
            return n if n < self.tables.a_rows else None
        from . import defaults as D
        return D.inv_map().get(n)

    def baseline_rows(self, num_text):
        """这个编号的出厂基线整行，供「把本行改回该编号」使用。

        批量替换的目标行恰好就是源行时（张角 403 行被换成 016 之后想改回
        403），绝不能读被改过的当前行当源，否则是自己抄自己，
        界面永远提示「当前已是该编号，无需替换」。

        基线来源与补丁一致，不受当前内存状态影响：
          * 内置编号：`sptab.json` 的 borrow（403 -> 源行 38），
            A/B/C 取原版快照折回结果，SP 取原版 10 张技能组表第 src 行；
          * 语音包槽位：`slotrows.json` 绑定快照 + `sptab.json` explicit。
        返回 {'A': [...], 'B': [...], 'C': [...], 'SP': [[5 格] x 10]}，失败 None。
        """
        import json
        import os
        import struct
        from . import config as C, defaults as D
        n = number.to_int(num_text)
        if n < 0:
            return None
        pdir = os.path.join(C.DATA_DIR, 'patch')
        try:
            with open(os.path.join(pdir, 'sptab.json'), encoding='utf-8') as f:
                spt = json.load(f)
        except Exception:
            spt = {}
        borrow = spt.get('borrow') or {}
        explicit = spt.get('explicit') or {}
        slot = self.row_of_number(num_text)
        if slot is not None and str(slot) in explicit:
            try:
                with open(os.path.join(pdir, 'slotrows.json'), encoding='utf-8') as f:
                    rows = (json.load(f) or {}).get(str(slot)) or {}
            except Exception:
                rows = {}
            out = {t: [int(x) for x in (rows.get(t) or [])]
                   for t in ('A', 'B', 'C')}
            gids = [int(x) for x in explicit[str(slot)]]
            out['SP'] = [[gids[k] if k < len(gids) else -1] + [-1] * (C.SP_COLS - 1)
                         for k in range(C.SP_TYPES)]
            return out
        src = borrow.get(str(n))
        if src is None:
            return None
        snap = D.load()
        if not snap:
            return None
        src = int(src)
        out = {'A': list(D.default_a(snap, src) or []),
               'B': list(D.default_bc(snap, 'B', src) or []),
               'C': list(D.default_bc(snap, 'C', src) or [])}
        sp = []
        for k in range(C.SP_TYPES):
            raw = self.proc.read(C.SP_ORIG_PTRS[k] + src * C.SP_COLS * 4,
                                 C.SP_COLS * 4)
            sp.append(list(struct.unpack('<%di' % C.SP_COLS, raw))
                      if raw and len(raw) == C.SP_COLS * 4
                      else [-1] * C.SP_COLS)
        out['SP'] = sp
        return out

    def _dominant_number(self, g):
        """从这位武将实际指向的文件里取占多数的编号（保留原文写法）。"""
        c = collections.Counter()
        for it in self.items(g):
            if it.num_text:
                c[it.num_text] += 1
        for k in range(config.SP_TYPES):
            rows = self._snap['SP'][k] if k < len(self._snap['SP']) else []
            vals = rows[g.row] if 0 <= g.row < len(rows) and rows[g.row] else []
            for gid in vals:
                if gid and gid > 0:
                    e = self.db.get(gid)      # 走本地快照，别再读一次内存
                    if e is not None and e.num_text:
                        c[e.num_text] += 1
        return c.most_common(1)[0][0] if c else str(g.row)

    def summary(self, g):
        items = self.items(g)
        filled = sum(1 for it in items if not it.empty)
        missing = sum(1 for it in items if not it.empty and not it.exists)
        sp_gids = set()
        sp_missing = 0
        for k in range(config.SP_TYPES):
            for gid in (self.tables.sp_row(k, g.row) or []):
                if gid and gid > 0:
                    sp_gids.add(gid)
                    if not self.db.exists(gid):
                        sp_missing += 1
        return {'filled': filled, 'total': len(items), 'missing': missing,
                'sp_files': len(sp_gids), 'sp_missing': sp_missing,
                'num': self.number_of(g), 'num_int': self.number_int(g)}

    # ---------- 全量 ----------
    def named(self):
        return [g for g in self.generals if len(g.name) >= 2]

    def rows_in_use(self):
        return collections.Counter(g.row for g in self.named())
