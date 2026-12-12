# -*- coding: utf-8 -*-
"""用户改动的持久化。

问题
----
工具改的是游戏**内存**里那四张表。游戏一关，改动就没了。用户显然不希望
每次开游戏都重配一遍，所以这里把「哪个格子改成了哪个 soundID」记到磁盘，
下次工具启动、连上游戏后自动重放一遍。

存什么
------
只存格子，不存「编号」这种派生信息：

    A:<行>:<列>        -> gid
    B:<行>:<列>        -> gid
    C:<行>:<列>        -> gid
    SP:<类型>:<行>:<变体> -> gid

gid 是 soundID 表里的下标，只要游戏版本不变它就稳定。万一某个 gid 在新进程
里已经越界或指向空路径，apply 时会跳过并记进 skipped，不会把表写坏。
"""
import json
import os

from core import config

FILE = os.path.join(config.DATA_DIR, 'user_mods.json')
VERSION = 1


def _key(tag, row, col, sp_type=None, sp_var=None):
    if tag == 'SP':
        return 'SP:%d:%d:%d' % (sp_type, row, sp_var)
    return '%s:%d:%d' % (tag, row, col)


def _parse(key):
    parts = key.split(':')
    if parts[0] == 'SP' and len(parts) == 4:
        return 'SP', int(parts[2]), int(parts[3]), int(parts[1]), int(parts[3])
    if len(parts) == 3:
        return parts[0], int(parts[1]), int(parts[2]), None, None
    return None


class Mods(object):
    def __init__(self, path=None):
        self.path = path or FILE
        self.cells = {}
        self.load()

    # ---------- 磁盘 ----------
    def load(self):
        try:
            d = json.load(open(self.path, encoding='utf-8'))
            if d.get('version') == VERSION:
                self.cells = {k: int(v) for k, v in (d.get('cells') or {}).items()}
            else:
                self.cells = {}
        except Exception:
            self.cells = {}
        return self.cells

    def save(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)) or '.', exist_ok=True)
        tmp = self.path + '.tmp'
        json.dump({'version': VERSION, 'cells': self.cells},
                  open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    # ---------- 记录 ----------
    def set(self, tag, row, col, gid, sp_type=None, sp_var=None, default=None):
        """记一条改动。若新值等于原版默认值，则不记（等于没改）。"""
        k = _key(tag, row, col, sp_type, sp_var)
        if default is not None and int(gid) == int(default):
            self.cells.pop(k, None)
        else:
            self.cells[k] = int(gid)
        self.save()

    def clear_cell(self, tag, row, col, sp_type=None, sp_var=None):
        self.cells.pop(_key(tag, row, col, sp_type, sp_var), None)
        self.save()

    def set_many(self, items):
        """批量记（只写一次盘）。

        items = [(tag, row, col, gid, sp_type, sp_var), ...]
        批量替换一次要动一百多格，逐格 `set()` 就是一百多次落盘。
        """
        for tag, row, col, gid, sp_type, sp_var in items:
            self.cells[_key(tag, row, col, sp_type, sp_var)] = int(gid)
        self.save()

    def clear_general(self, row):
        for k in [k for k in self.cells
                  if (k.startswith('A:%d:' % row) or k.startswith('B:%d:' % row)
                      or k.startswith('C:%d:' % row) or k.startswith('SP:'))]:
            if k.startswith('SP:'):
                parts = k.split(':')
                if len(parts) == 4 and int(parts[2]) == row:
                    self.cells.pop(k, None)
            else:
                self.cells.pop(k, None)
        self.save()

    def clear_all(self):
        self.cells = {}
        self.save()

    def count(self):
        return len(self.cells)

    # ---------- 应用到游戏 ----------
    def apply_to(self, studio):
        """把记录过的格子写回内存。返回 (写入成功数, 跳过列表)。"""
        return apply_cells(studio.tables, self.cells,
                           ok_gid=studio.db.exists,
                           why_bad='gid %d 在游戏里没有对应文件')


def apply_cells(tables, cells, ok_gid=None, why_bad='gid %d 不可用'):
    """把 {格子键: gid} 写进 A/B/C/SP 表。返回 (写入成功数, 跳过列表)。

    单独抽出来是给 `Patch.apply_mods()` 用的：读档守护重放配置时手上
    只有 Patch（没有 Studio），但一样要把用户逐格改过的格子补回去。
    """
    ok = 0
    skipped = []
    for k, gid in list(cells.items()):
        p = _parse(k)
        if not p:
            skipped.append((k, '格式不认识'))
            continue
        tag, row, col, sp_type, sp_var = p
        if ok_gid is not None and not ok_gid(gid):
            skipped.append((k, why_bad % gid))
            continue
        if tag == 'SP':
            done = tables.set_sp_cell(sp_type, row, sp_var, gid)
        elif tag in ('A', 'B', 'C'):
            done = tables.set_cell(tag, row, col, gid)
        else:
            done = False
        if done:
            ok += 1
        else:
            skipped.append((k, '写入失败'))
    return ok, skipped
