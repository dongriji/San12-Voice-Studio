# -*- coding: utf-8 -*-
"""可选语音目录：给「换成内置语音」的界面用。

三个来源
--------
1. data/number_names.json  —— 编号 -> 中文名（来自 D:\\文件信息表.xlsx）
        984 年轻男 / 098 关羽 / 118 甘宁 …
2. data/number_meta.json   —— 玩家自己起的名称（只补 1 里没有的编号，见 core/nummeta.py）
3. 语音目录里实际存在的文件 —— 真正能被选中的候选

中文名优先用 1（游戏内置语音的名称是只读的，玩家改不了），其次 2，
都查不到就退回「编号 + 所属类别」，不会显示成空白。
编号名称只在**这里**解析，别处一律调 number_label()，改名才能全局生效。
"""
import json
import os

from core import config, number, nummeta, sounddb

_name_cache = None


def number_names():
    global _name_cache
    if _name_cache is not None:
        return _name_cache
    path = os.path.join(config.DATA_DIR, 'number_names.json')
    try:
        _name_cache = json.load(open(path, encoding='utf-8')).get('names') or {}
    except Exception:
        _name_cache = {}
    return _name_cache


def number_label(num_text):
    """编号 -> 中文名。没有名字时返回空串。

    内置编号的名称固定：先查内置表，查不到才用玩家自定义名称。
    这样即使旧版本在 number_meta.json 里给关羽改过名，也不会在界面上显形。
    """
    builtin = builtin_name(num_text)
    if builtin:
        return builtin
    return nummeta.name_of(num_text)


def number_note(num_text):
    """编号 -> 玩家备注（只给「语音编号管理」用，别处不显示）。"""
    return nummeta.note_of(num_text)


def builtin_name(num_text):
    """编号 -> 内置中文名（忽略自定义覆盖），管理界面里作参考用。"""
    names = number_names()
    if num_text in names:
        return names[num_text]
    n = number.to_int(num_text)
    if n >= 0:
        for k, v in names.items():
            if number.to_int(k) == n:
                return v
    return ''


def slot_label(cat, num_text, idx_text, use=''):
    """一格的完整中文描述：'战斗行军1 · 关羽（098-01）'"""
    who = number_label(num_text) or ('编号 %s' % num_text)
    base = '%s · %s（%s-%s）' % (use or cat, who, num_text, idx_text) if use \
        else '%s · %s（%s-%s）' % (cat, who, num_text, idx_text)
    return base


class Catalog(object):
    """把磁盘上的语音文件按类别整理成可下拉的候选列表。"""

    def __init__(self, db):
        self.db = db
        self._files = None

    def files(self):
        if self._files is None:
            self._files = self.db.disk_files()
        return self._files

    def categories(self):
        """类别 -> {编号原文: [序号原文...]}（已按数值排序）"""
        out = {}
        for (cat, num, idx) in self.files():
            out.setdefault(cat, {}).setdefault(num, []).append(idx)
        for cat in out:
            for num in out[cat]:
                out[cat][num].sort(key=number.sort_key)
        return out

    def candidates(self, cat=None):
        """[(类别, 编号, 序号, 文件绝对路径, 显示名)] 供选择。

        同名编号（比如 098）通常整套都有，按 序号 排好便于对比。
        """
        rows = []
        for (c, num, idx), path in self.files().items():
            if cat and c != cat:
                continue
            rows.append((c, num, idx, path,
                         '%s  %s（%s-%s）' % (c, number_label(num) or '未知',
                                              num, idx)))
        rows.sort(key=lambda t: (t[0], number.sort_key(t[1]), number.sort_key(t[2])))
        return rows

    def gid_of_file(self, path):
        """文件绝对路径 -> soundID。文件在 soundID 表里没有登记时返回 None。"""
        fn = os.path.basename(path)
        return self.db.gid_of(fn)

    def numbers(self, cat=None):
        """出现过的编号（去重，按数值排序）：[(编号原文, 中文名, 文件数)]"""
        agg = {}
        for (c, num, _idx) in self.files():
            if cat and c != cat:
                continue
            agg[num] = agg.get(num, 0) + 1
        return [(n, number_label(n) or '未知', agg[n])
                for n in sorted(agg, key=number.sort_key)]

    def seqs_of(self, num, cat=None):
        """某个编号在各类别下有哪些序号。"""
        out = {}
        for (c, n, idx) in self.files():
            if num and number.to_int(n) != number.to_int(num):
                continue
            if cat and c != cat:
                continue
            out.setdefault(c, []).append(idx)
        for c in out:
            out[c].sort(key=number.sort_key)
        return out
