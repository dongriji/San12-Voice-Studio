# -*- coding: utf-8 -*-
"""A / B / C / 战法组表 的实时读取。

为什么要「从代码里读地址」而不是写死
------------------------------------
打上扩容补丁后，四张表的实际位置都是新分配的内存块，每次开机都不同。
但代码里的 4 条 mov 指令的 disp32 一定指向当前在用的表，所以：
    表地址 = 读代码 disp32
这样无论有没有装补丁、补丁装在哪个地址，读出来的都是游戏真正在用的那张表。
"""
import struct

from . import config

TAGS = ('A', 'B', 'C', 'SP')


class Tables(object):
    def __init__(self, proc):
        self.proc = proc
        p = proc
        self.a_base = p.u32(config.SITE_A_DISP)
        self.b_base = p.u32(config.SITE_B_DISP)
        self.c_base = p.u32(config.SITE_C_DISP)
        self.a_cols = p.u8(config.SITE_A_COLS) or config.ORIG_A_COLS
        self.b_cols = config.B_COLS
        self.c_cols = config.C_COLS
        self.sp_ptrs = [p.u32(config.SP_PTR_TABLE + k * 4) for k in range(config.SP_TYPES)]
        # 是否扩容过（决定行数上限）
        self.a_rows = config.MAX_ROW if self.a_base != config.ORIG_A else config.ORIG_A_ROWS
        self.b_rows = config.MAX_ROW if self.b_base != config.ORIG_B else config.ORIG_B_ROWS
        self.c_rows = config.MAX_ROW if self.c_base != config.ORIG_C else config.ORIG_B_ROWS
        self.sp_rows = config.MAX_ROW if self._sp_extended() else config.ORIG_SP_ROWS
        self._validate()

    def _sp_extended(self):
        # 原版 10 张表是连续排布的 45*5*4 = 900 字节，且第一张就是 0x1E85934 指向的表；
        # 扩容后每张是 1024*5*4。用「相邻指针间距」判断。
        ps = [p for p in self.sp_ptrs if p]
        if len(ps) < 2:
            return False
        return (ps[1] - ps[0]) > config.ORIG_SP_ROWS * config.SP_COLS * 4

    def _validate(self):
        bad = []
        if not self.a_base:
            bad.append('A')
        if not self.b_base:
            bad.append('B')
        if not self.c_base:
            bad.append('C')
        if any(not p for p in self.sp_ptrs):
            bad.append('SP')
        if bad:
            raise RuntimeError('读不到以下表的地址：%s（游戏可能还没进入剧本）' % '、'.join(bad))

    # ---------- 地址 ----------
    def base(self, tag):
        return {'A': self.a_base, 'B': self.b_base, 'C': self.c_base}.get(tag)

    def cols(self, tag):
        return {'A': self.a_cols, 'B': self.b_cols, 'C': self.c_cols}.get(tag)

    def rows(self, tag):
        return {'A': self.a_rows, 'B': self.b_rows, 'C': self.c_rows,
                'SP': self.sp_rows}.get(tag)

    # ---------- 读 ----------
    def row(self, tag, row):
        """A/B/C 一行（list[int]），越界或读失败返回 None。"""
        if row < 0 or row >= self.rows(tag):
            return None
        base = self.base(tag)
        cols = self.cols(tag)
        d = self.proc.read(base + row * cols * 4, cols * 4)
        if not d or len(d) < cols * 4:
            return None
        return list(struct.unpack('<%di' % cols, d))

    def sp_row(self, type_idx, row):
        """战法组表某类型某行，5 个变体位。"""
        if not (0 <= type_idx < config.SP_TYPES):
            return None
        if row < 0 or row >= self.sp_rows:
            return None
        ptr = self.sp_ptrs[type_idx]
        d = self.proc.read(ptr + row * config.SP_COLS * 4, config.SP_COLS * 4)
        if not d or len(d) < config.SP_COLS * 4:
            return None
        return list(struct.unpack('<%di' % config.SP_COLS, d))

    def sp_all(self, row):
        """10 个类型的技能行：[[5 个 gid], ...]"""
        return [self.sp_row(k, row) for k in range(config.SP_TYPES)]

    # ---------- 写（P2 用，P0 只读不动） ----------
    def set_cell(self, tag, row, col, gid):
        base = self.base(tag)
        cols = self.cols(tag)
        return self.proc.write_i32(base + (row * cols + col) * 4, gid)

    def set_sp_cell(self, type_idx, row, col, gid):
        ptr = self.sp_ptrs[type_idx]
        return self.proc.write_i32(ptr + (row * config.SP_COLS + col) * 4, gid)

    def describe(self):
        return ('A 表 0x%08X  %d 行 x %d 列\n'
                'B 表 0x%08X  %d 行 x %d 列\n'
                'C 表 0x%08X  %d 行 x %d 列\n'
                '战法组表 %s  (%d 行 x %d 列 x %d 类)'
                % (self.a_base, self.a_rows, self.a_cols,
                   self.b_base, self.b_rows, self.b_cols,
                   self.c_base, self.c_rows, self.c_cols,
                   ' / '.join('0x%08X' % p for p in self.sp_ptrs),
                   self.sp_rows, config.SP_COLS, config.SP_TYPES))
