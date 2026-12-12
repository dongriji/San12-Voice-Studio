# -*- coding: utf-8 -*-
"""新武将（自建武将）文件 EDITPK/MakeData.s12 的只读解析。

为什么需要它
------------
游戏在标题 / 主菜单 / 編輯武將这些界面**不把自建武将读进武将总表**
（内存里 1300 x 292 那张表，1000 号往后是空的）。自建武将的真身一直躺在
存档目录的 EDITPK/MakeData.s12 里，等读档、或打开游戏内「登錄新武將」名单时
才被搬进总表。工具原先只读总表，所以主菜单下这些人一个都看不到 —— 这就是
「本局未加载自建武将」提示的由来，不是读不到，也不是改了不生效。

文件格式（实测，2026-11）
------------------------
    0x00  16 字节  magic "SAN12MAKE      \\0"
    0x10  u32      版本 = 1
    0x14  u32      记录数 = 1000
    0x18  起 1000 条 x 292 字节记录，第 i 条 -> 武将索引 1000+i

记录布局与内存武将表**完全一致**（同一套结构体直接落盘）：
    +0x00  名（Big5 4 字节）      +0x05  姓（Big5 4 字节）
    +0x23  字（Big5 8 字节）      +0xDC  声型（bit6..15，10 位）
前 8 字节就是「名字块」，正好是「按名字重定向」跳板要比对的东西 —— 所以
没读档也能先把名字块缓存下来，等武将真出现时按名字接上。
"""
import json
import os
import struct

from . import config
from . import generals as G

MAGIC = b'SAN12MAKE'
HDR = 0x18              # 记录区起点
REC = 292               # 与 config.WJ_STRIDE 相同
COUNT = 1000
IDX0 = 1000             # 记录 i -> 武将索引 IDX0+i

PATH_CACHE = os.path.join(config.DATA_DIR, 'makedata_path.json')
_CACHE = {'key': None, 'rows': []}


def _cfg_path():
    try:
        return (config.load_config() or {}).get('make_data') or ''
    except Exception:
        return ''


def _probe(koei_dir, out):
    """在 <koei_dir>/<标题>/EDITPK 与 <koei_dir>/<系列>/<标题>/EDITPK 里找。

    不用 glob：实测这台机器上 glob 对「通配后还有多级」的路径匹配不到
    （`D:\\Documents\\Koei\\*\\EDITPK` 返回空，而逐级 listdir 一切正常），
    所以直接 listdir 走两层，条数很少，代价可以忽略。
    """
    try:
        subs = os.listdir(koei_dir)
    except OSError:
        return
    for name in subs:
        base = os.path.join(koei_dir, name)
        if not os.path.isdir(base):
            continue
        p = os.path.join(base, 'EDITPK', 'MakeData.s12')
        if os.path.isfile(p):
            out.append(p)
            continue
        try:
            subs2 = os.listdir(base)
        except OSError:
            continue
        for name2 in subs2:
            b2 = os.path.join(base, name2)
            if not os.path.isdir(b2):
                continue
            p = os.path.join(b2, 'EDITPK', 'MakeData.s12')
            if os.path.isfile(p):
                out.append(p)


def _scan():
    """在常见位置找 EDITPK/MakeData.s12。

    日式游戏的存档目录几乎都在「文档\\Koei\\<标题>\\EDITPK」，
    但「文档」可能被重定向到别的盘（这台机器就在 D:），所以按盘符各找一遍。
    """
    J = os.path.join
    out = []
    home = os.path.expanduser('~')
    _probe(J(home, 'Documents', 'Koei'), out)
    for drv in 'CDEFGH':
        root = drv + ':\\'
        if not os.path.isdir(root):
            continue
        _probe(J(root, 'Documents', 'Koei'), out)
        _probe(J(root, 'My Documents', 'Koei'), out)
        users = J(root, 'Users')
        try:
            names = os.listdir(users)
        except OSError:
            names = []
        for u in names:
            _probe(J(users, u, 'Documents', 'Koei'), out)
    found = []
    for p in out:
        if p not in found:
            found.append(p)
    if not found:
        return ''
    # 多个存档目录时挑最近改过的那个（玩的就是它）
    found.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return found[0]


def find_path(force=False):
    """定位 MakeData.s12。找到后记进 data/makedata_path.json，下次免搜。"""
    p = _cfg_path()
    if p and os.path.isfile(p):
        return p
    if not force and os.path.exists(PATH_CACHE):
        try:
            d = json.load(open(PATH_CACHE, encoding='utf-8'))
            p = d.get('path') or ''
            if p and os.path.isfile(p):
                return p
        except Exception:
            pass
    p = _scan()
    if p:
        try:
            json.dump({'path': p}, open(PATH_CACHE, 'w', encoding='utf-8'),
                      ensure_ascii=False, indent=1)
        except OSError:
            pass
    return p


def _parse(path):
    d = open(path, 'rb').read()
    if not d.startswith(MAGIC) or len(d) < HDR:
        return []
    n = struct.unpack('<I', d[0x14:0x18])[0]
    if not 0 < n <= COUNT or len(d) < HDR + n * REC:
        n = min(COUNT, max(0, (len(d) - HDR) // REC))
    rows = []
    for i in range(n):
        o = HDR + i * REC
        r = d[o:o + REC]
        ming = G._decode_field(r[config.WJ_MING:config.WJ_MING + 4])
        xing = G._decode_field(r[config.WJ_XING:config.WJ_XING + 4])
        name = xing + ming
        if not name:
            continue
        snd = (int.from_bytes(r[config.WJ_SND:config.WJ_SND + 2], 'little') >> 6) & 0x3FF
        q0, q1 = struct.unpack('<II', r[:8])
        rows.append({'index': IDX0 + i, 'rec': i, 'name': name,
                     'xing': xing, 'ming': ming, 'snd': snd,
                     'q0': q0, 'q1': q1, 'off': o})
    return rows


def records(force=False):
    """全体自建武将（只读）。按文件 mtime 缓存，界面刷新不会反复读盘。"""
    path = find_path(force=force)
    if not path:
        _CACHE['key'] = None
        _CACHE['rows'] = []
        return []
    try:
        st = os.stat(path)
        key = (path, st.st_mtime, st.st_size)
    except OSError:
        return _CACHE['rows']
    if _CACHE['key'] != key:
        try:
            _CACHE['rows'] = _parse(path)
        except OSError:
            _CACHE['rows'] = []
        _CACHE['key'] = key
    return _CACHE['rows']


def by_name():
    return {r['name']: r for r in records()}


def name_block(name):
    """(q0, q1) —— 没读档时给「按名字重定向」用的名字块。找不到返回 None。"""
    r = by_name().get(name)
    return (r['q0'], r['q1']) if r else None


def attach(generals, mapping=None):
    """把「文件里有、内存表里没有」的自建武将补进列表，标记 loaded=False。

    补进来的是同一套 General 对象：row = 声型（0..44），绑定过的 row = 槽位。
    界面上照常能看能改 —— 读的是文件里的声型，改的是槽位行，与游戏内编辑
    走的是同一条路；等读档 / 进剧本时守护线程会自动把改动接上。
    """
    rows = records()
    if not rows:
        return []
    have = set(g.name for g in generals if g.name)
    added = []
    for r in rows:
        if r['name'] in have:
            continue
        g = G.General(r['index'], r['name'], '', r['xing'], r['ming'], r['snd'])
        g.loaded = False
        added.append(g)
        have.add(r['name'])
    if added:
        generals.extend(added)
        if mapping:
            G.apply_byid(added, mapping)
    return added
