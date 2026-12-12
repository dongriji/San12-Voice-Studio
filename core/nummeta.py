# -*- coding: utf-8 -*-
"""自定义编号名称与备注（玩家自己加的语音包用）。

为什么单独一份文件
------------------
内置名称来自 data/number_names.json（从「文件信息表」提取的 46 个：098 关羽、
984 年轻男 …），那是**只读种子**，打包时随机铺下去，不能被程序改写。

玩家自己录 / 找来的语音包只有编号没有名字，界面上只能显示「未知」，批量替换
的下拉里也是一串数字，选谁全靠背。这份文件专存玩家补起的名称与备注：

    data/number_meta.json
    {"items": {"16": {"name": "自创军师", "note": "2024 年录的一套"}}}

规则
----
· 键统一成「数值字符串」——016 / 16 都存成 16，用户怎么写都能查到同一条；
· 名称 ≤ 5 字、备注 ≤ 20 字（存储时截断，界面也会拦，双保险）；
· **游戏内置编号（984、098 …）不在此列**：它们的名称来自 number_names.json，
  只读，本文件只给它存备注；catalog.number_label() 也是先内置后自定义，
  所以即便旧数据里留了改名记录，界面也不会显示；
· 备注只在「语音编号管理」里显示；
· 不做跨进程缓存：每次改完写盘并清缓存，界面各处立刻读到最新值。
"""
import json
import os

from . import config, number

NAME_LIMIT = 5
NOTE_LIMIT = 20

_cache = None


def path():
    return os.path.join(config.DATA_DIR, 'number_meta.json')


def trim(text, limit):
    """按字符数截断（中文一个字算一个）。"""
    s = (text or '').strip()
    return s[:limit] if len(s) > limit else s


def key_of(num_text):
    """编号 -> 存储键（'016' -> '16'）。不是数字返回空串。"""
    n = number.to_int(num_text)
    return str(n) if n >= 0 else ''


def items():
    """{键: {'name': ..., 'note': ...}}。只读视图，别就地改。"""
    global _cache
    if _cache is None:
        data = {}
        try:
            data = json.load(open(path(), encoding='utf-8')).get('items') or {}
        except Exception:
            data = {}
        _cache = {}
        for k, v in data.items():
            if isinstance(v, dict):
                _cache[str(k)] = {'name': trim(v.get('name'), NAME_LIMIT),
                                  'note': trim(v.get('note'), NOTE_LIMIT)}
        for k in list(_cache):
            if not (_cache[k]['name'] or _cache[k]['note']):
                _cache.pop(k)          # 空记录等于没记录
    return _cache


def get(num_text):
    """编号 -> {'name': ..., 'note': ...}；没有则 None。"""
    k = key_of(num_text)
    return items().get(k) if k else None


def name_of(num_text):
    rec = get(num_text)
    return rec['name'] if rec else ''


def note_of(num_text):
    rec = get(num_text)
    return rec['note'] if rec else ''


def set_meta(num_text, name, note):
    """写一条（名称与备注都为空时等于删除）。返回存储键。"""
    k = key_of(num_text)
    if not k:
        raise ValueError('编号必须为数字：%r' % (num_text,))
    name = trim(name, NAME_LIMIT)
    note = trim(note, NOTE_LIMIT)
    cur = dict(items())
    if name or note:
        cur[k] = {'name': name, 'note': note}
    else:
        cur.pop(k, None)
    _save(cur)
    return k


def clear(num_text):
    k = key_of(num_text)
    if not k:
        return False
    cur = dict(items())
    if k not in cur:
        return False
    cur.pop(k)
    _save(cur)
    return True


def _save(cur):
    global _cache
    data = {'note': '玩家自定义的编号名称与备注（编号 -> {name, note}）。'
                    '名称 ≤ %d 字，备注 ≤ %d 字。' % (NAME_LIMIT, NOTE_LIMIT),
            'items': cur}
    tmp = path() + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path())
    _cache = cur
