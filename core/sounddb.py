# -*- coding: utf-8 -*-
"""soundID 表：gid -> 语音文件路径。

表结构（实证）
--------------
数组起点 = gid 0，每条 16 字节：
    +0  char*  相对路径，如 "SND\\VOICE\\Battle\\B_OK_098_01.g1l"
    +4  u8     变体数
    +8  u32    编号 = gid + 1
代码里引用的地址是 gid 204 的条目（原版 0x1E9FEC0）。装上扩容补丁后这个 dispens
会指向新表的同一位置，所以「读代码里的 disp」永远是对的。
"""
import os
import re
import struct

from . import config, number

CAT_RE = re.compile(r'^([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*)_(\d+)_(\d+)$')


class Entry(object):
    __slots__ = ('gid', 'path', 'variant', 'no', 'num_text', 'idx_text', '_file')

    def __init__(self, gid, path, variant, no):
        self.gid = gid
        self.path = path
        self.variant = variant
        self.no = no
        # 文件名和「编号/序号」只算一次：主表一屏要摸 4.7 万格，
        # 每次重新 split + 正则匹配会白白烧掉一秒多。
        self._file = path.replace('/', '\\').split('\\')[-1] if path else ''
        _cat, self.num_text, self.idx_text = split_name_text(self._file)

    @property
    def file(self):
        return self._file

    def __repr__(self):
        return '<gid %d %s var=%d>' % (self.gid, self.file or '-', self.variant)


def split_name_text(filename):
    """'B_OK_098_01.g1l' -> ('B_OK', '098', '01')。

    **编号保留原始写法**（'098' 不会变成 '98'，'18' 也不会变成 '018'），
    因为游戏目录里两种位数都有，拼文件名必须用原文，见 core/number.py。
    解析不出来返回 (None, '', '')。
    """
    base = filename or ''
    for ext in ('.g1l', '.kvs'):
        if base.lower().endswith(ext):
            base = base[:-len(ext)]
    base = base.rstrip('_')
    m = CAT_RE.match(base)
    if not m:
        return None, '', ''
    return m.group(1), m.group(2), m.group(3)


def split_name(filename):
    """兼容旧接口：'B_OK_098_01.g1l' -> ('B_OK', 98, 1)，用于数值比较。

    只要不是必须拿 int（比如排序、比大小），**优先用 split_name_text**。
    """
    cat, num, idx = split_name_text(filename)
    if not cat:
        return None, 0, 0
    return cat, number.to_int(num, 0), number.to_int(idx, 0)


class SoundDB(object):
    """gid 与文件的双向索引。全部来自运行中的进程，不依赖任何历史文件。"""

    def __init__(self, proc):
        self.proc = proc
        self.base = None          # gid 0 的地址
        self.entries = {}
        self.by_file = {}
        self.max_gid = 0
        self.extended = False
        self._num_text = None
        self._exists = {}         # gid -> 文件在不在（4.7 万次查询只 stat 1788 个文件）
        self._load()

    # ---------- 从进程读表 ----------
    def _table_base(self):
        disp = self.proc.u32(config.SITE_SND_DISP)
        if disp is None:
            raise RuntimeError('读不到 soundID 表的地址（代码补丁点不可读）')
        return disp - config.SND_GID0 * config.SND_SLOT

    def _load(self):
        p = self.proc
        self.base = self._table_base()
        slot = config.SND_SLOT
        # 原版 3308 条一次读完；若有扩容，继续往后读，读不到就停
        raw = p.read(self.base, config.SND_NGID * slot)
        if not raw or len(raw) < config.SND_NGID * slot:
            raise RuntimeError('读取 soundID 表失败（基址 0x%08X）' % self.base)
        chunks = [raw]
        extra = 0
        while extra < 12000:
            n = min(2000, 12000 - extra)
            d = p.read(self.base + (config.SND_NGID + extra) * slot, n * slot)
            if not d or len(d) < n * slot:
                break
            chunks.append(d)
            extra += n
            if any(d[i * slot:(i + 1) * slot].strip(b'\x00') for i in range(n)):
                self.extended = True
        blob = b''.join(chunks)

        strcache = {}
        count = len(blob) // slot
        for gid in range(count):
            o = gid * slot
            ptr, var, no, _flag = struct.unpack_from('<IB3xII', blob, o)
            if ptr == 0:
                continue
            path = strcache.get(ptr)
            if path is None:
                raw = p.read(ptr, 128) or b''
                path = raw.split(b'\x00')[0].decode('gbk', 'replace')
                strcache[ptr] = path
            if not path:
                continue
            e = Entry(gid, path, var or 1, no)
            self.entries[gid] = e
            self.by_file.setdefault(e.file.lower(), gid)
            self.max_gid = gid

    # ---------- 查询 ----------
    def get(self, gid):
        return self.entries.get(gid)

    def path_of(self, gid):
        e = self.entries.get(gid)
        return e.path if e else ''

    def file_of(self, gid):
        e = self.entries.get(gid)
        return e.file if e else ''

    def gid_of(self, filename):
        return self.by_file.get(filename.lower())

    def abs_path(self, gid):
        p = self.path_of(gid)
        if not p:
            return ''
        return os.path.join(config.game_dir(), p.replace('\\', os.sep))

    def exists(self, gid):
        """文件在不在磁盘上。

        结果按 gid 缓存：同一个 gid 会被几百个武将反复问到（984 通用音、
        名将共用行），原来每次都 stat 一次，695 位武将算下来要 7 秒多，
        窗口直接卡成「未响应」。真实 stat 次数从 4.7 万降到 1800 左右。
        往语音目录里加/删了文件之后要调 refresh_disk() 把缓存清掉。
        """
        v = self._exists.get(gid)
        if v is None:
            ap = self.abs_path(gid)
            v = bool(ap) and os.path.exists(ap)
            self._exists[gid] = v
        return v

    def variant_count(self, gid):
        e = self.entries.get(gid)
        return e.variant if e else 1

    # ---------- 目录扫描（给「选内置语音」用） ----------
    def disk_files(self):
        """游戏目录里实际存在的语音文件：{(类别, 编号原文, 序号原文): 绝对路径}

        键里的编号是**字符串原文**（'098' / '18'），不是 int —— 见 core/number.py。
        """
        out = {}
        for sub in ('Battle', 'Strategy'):
            d = config.voice_dir(sub)
            if not os.path.isdir(d):
                continue
            for fn in os.listdir(d):
                if not fn.lower().endswith('.g1l'):
                    continue
                cat, num, idx = split_name_text(fn)
                if not cat:
                    continue
                out[(cat, num, idx)] = os.path.join(d, fn)
        return out

    def categories(self):
        """类别 -> {编号原文: [(序号原文, 文件), ...]}，按数值排好序。"""
        agg = {}
        for (cat, num, idx), p in self.disk_files().items():
            agg.setdefault(cat, {}).setdefault(num, []).append((idx, p))
        for cat in agg:
            for num in agg[cat]:
                agg[cat][num].sort(key=lambda t: number.sort_key(t[0]))
        return agg

    def number_texts(self):
        """磁盘上出现过的所有编号写法：{数值: 原文}。

        用于把表里的 int 编号还原成「目录里真实存在的写法」——
        这是拼文件名的唯一安全来源（18 就是 '18'，98 就是 '098'）。
        """
        if self._num_text is not None:
            return self._num_text
        m = {}
        for cat, nums in self.categories().items():
            for txt in nums:
                n = number.to_int(txt)
                if n >= 0 and n not in m:
                    m[n] = txt
        self._num_text = m
        return m

    def refresh_disk(self):
        """往语音目录加了文件之后调用，让编号写法缓存和存在性缓存都重算。"""
        self._num_text = None
        self._exists.clear()

    def text_of_number(self, value):
        """给一个编号（int 或 str），返回目录里实际使用的写法；查不到则补 3 位。"""
        n = number.to_int(value)
        if n >= 0:
            txt = self.number_texts().get(n)
            if txt is not None:
                return txt
        return number.to_text(value)
