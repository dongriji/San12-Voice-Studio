# -*- coding: utf-8 -*-
"""武将表：索引 / 姓名 / 字 / 声型（=语音行）。

武将表在内存里是 1300 条 x 292 字节，姓名字段是分开存的：
    +0x00  名（Big5，4 字节，占 2 字）
    +0x05  姓（Big5，4 字节）
    +0x23  字（Big5，8 字节）
    +0xDC  声型：bit6..15 共 10 位
定位靠锚点：已知索引 67 = 關羽，字 雲長。
"""
import json
import os

from . import config

_zi_cache = {}


class General(object):
    __slots__ = ('index', 'name', 'zi', 'xing', 'ming', 'snd_raw', 'row',
                 'via', 'slot', 'loaded')

    def __init__(self, index, name, zi, xing, ming, snd_raw):
        self.index = index
        self.name = name
        self.zi = zi
        self.xing = xing
        self.ming = ming
        self.snd_raw = snd_raw
        self.row = snd_raw
        self.via = 'sound'      # sound | byid
        self.slot = None        # byid 命中时的槽位
        self.loaded = True      # False = 从 MakeData.s12 离线补进来的（本局没加载）

    @property
    def custom(self):
        """声型 0 且没有按名字重定向 —— 典型自建武将，语音由兜底行决定。"""
        return self.snd_raw == 0 and self.via != 'byid'

    def __repr__(self):
        return '<%d %s 声型%d>' % (self.index, self.name or '-', self.row)


def _decode_field(raw):
    if not raw:
        return ''
    z = raw.find(b'\x00')
    if z >= 0:
        raw = raw[:z]
    if len(raw) < 2 or len(raw) % 2:
        return ''
    try:
        s = raw.decode('big5')
    except Exception:
        return ''
    for c in s:
        if not ('\u3400' <= c <= '\u9fff' or '\uf900' <= c <= '\ufaff'):
            return ''
    return s


def _find_base(proc):
    """扫内存找「雲長」，反推表基址并自校验。结果按 pid 缓存到 data/。"""
    cache = os.path.join(config.DATA_DIR, 'gen_base.json')
    if os.path.exists(cache):
        try:
            d = json.load(open(cache))
            if d.get('pid') == proc.pid:
                base = d['base']
                data = proc.read_span(base, config.WJ_COUNT * config.WJ_STRIDE)
                rec = data[config.WJ_ANCHOR_IDX * config.WJ_STRIDE:]
                if _decode_field(rec[config.WJ_XING:config.WJ_XING + 4]) + \
                   _decode_field(rec[config.WJ_MING:config.WJ_MING + 4]) == config.WJ_ANCHOR_NAME:
                    return base
        except Exception:
            pass

    needle = config.WJ_ANCHOR_ZI.encode('big5')
    from . import mem as M
    cands = []
    for rbase, size in M.list_readable_regions(proc):
        off = 0
        while off < size:
            n = min(0x400000, size - off)
            data = proc.read(rbase + off, n)
            if data:
                i = data.find(needle)
                while i >= 0:
                    rec = rbase + off + i - config.WJ_ZI
                    base = rec - config.WJ_ANCHOR_IDX * config.WJ_STRIDE
                    if base > 0:
                        cands.append(base)
                    i = data.find(needle, i + 2)
            off += 0x400000

    best = None
    best_named = -1
    for base in cands:
        data = proc.read_span(base, config.WJ_COUNT * config.WJ_STRIDE)
        if len(data) < config.WJ_COUNT * config.WJ_STRIDE:
            continue
        rec = data[config.WJ_ANCHOR_IDX * config.WJ_STRIDE:]
        name = _decode_field(rec[config.WJ_XING:config.WJ_XING + 4]) + \
            _decode_field(rec[config.WJ_MING:config.WJ_MING + 4])
        if name != config.WJ_ANCHOR_NAME:
            continue
        named = 0
        for i in range(config.WJ_COUNT):
            o = i * config.WJ_STRIDE
            if _decode_field(data[o + config.WJ_MING:o + config.WJ_MING + 4]):
                named += 1
        if named > best_named:
            best_named, best = named, base
    if best is None:
        raise RuntimeError('找不到武将表。请确认游戏已进入剧本或「编辑武将」界面后再刷新。')
    try:
        json.dump({'pid': proc.pid, 'base': best}, open(cache, 'w'))
    except Exception:
        pass
    return best


def snd_of_pair(b0, b1):
    """只用 +0xDC / +0xDD 两个字节还原声型（bit6..15，共 10 位）。

    读档守护每 0.8 秒要复查几十条记录，只读这两个字节就够，
    不必把 292 字节的记录整条抱回来。
    """
    return ((b0 >> 6) | (b1 << 2)) & 0x3FF


def snd_of(rec):
    """声型字段：bit6..15（10 位）。"""
    return snd_of_pair(rec[config.WJ_SND], rec[config.WJ_SND + 1])


def set_snd_of(rec, value):
    """写声型：+0xDC 的高 2 位 + +0xDD 全部 8 位 = 10 位。

    原版只有 7 位（+0xDD 的低 5 位），装了「声型 10 位」补丁后
    +0xDD 的 bit5..7 也归声型用（实测原版 1300 条里这三位全为 0，
    所以直接整字节覆盖是安全的）。低于 128 的编号两种写法结果相同。
    """
    o = config.WJ_SND
    v = value & 0x3FF
    rec[o] = (rec[o] & 0x3F) | ((v & 0x03) << 6)
    rec[o + 1] = (v >> 2) & 0xFF


def load_all(proc):
    """返回 (base, [General])，包含没有名字的空记录（调用方自行过滤）。"""
    base = _find_base(proc)
    data = proc.read_span(base, config.WJ_COUNT * config.WJ_STRIDE)
    out = []
    for i in range(config.WJ_COUNT):
        o = i * config.WJ_STRIDE
        ming = _decode_field(data[o + config.WJ_MING:o + config.WJ_MING + 4])
        xing = _decode_field(data[o + config.WJ_XING:o + config.WJ_XING + 4])
        zi = _decode_field(data[o + config.WJ_ZI:o + config.WJ_ZI + 8])
        snd = snd_of(data[o:o + config.WJ_STRIDE])
        out.append(General(i, xing + ming, zi, xing, ming, snd))
    return base, out


# ---------------- 按名字重定向（自建武将走这里） ----------------
BYID_MAX, BYID_ENTRY = 16, 12      # 与 core/patch.py 保持一致


def _byid_from_table(proc):
    """读工具自己装的那张运行时名字表（state.json 里有地址）。"""
    st_path = os.path.join(config.DATA_DIR, 'patch', 'state.json')
    if not os.path.exists(st_path):
        return {}
    try:
        st = json.load(open(st_path, encoding='utf-8'))
    except Exception:
        return {}
    # 地址是上次进程里的，换过 pid 就失效了
    if st.get('pid') != proc.pid:
        return {}
    tbl = st.get('byid_tbl')
    if not tbl:
        return {}
    raw = proc.read(tbl, BYID_MAX * BYID_ENTRY)
    if not raw or len(raw) < BYID_ENTRY:
        return {}
    out = {}
    for k in range(BYID_MAX):
        o = k * BYID_ENTRY
        if len(raw) < o + BYID_ENTRY:
            break
        a, b, slot = (int.from_bytes(raw[o + j:o + j + 4], 'little')
                      for j in (0, 4, 8))
        if a == 0 and b == 0:
            break
        nm = _name_from_dwords(a, b)
        if nm:
            out[nm] = slot
    return out


def _byid_from_json():
    """工具的登记文件 data/patch/byid.json（值可能是 int，也可能是 dict）。"""
    p = os.path.join(config.DATA_DIR, 'patch', 'byid.json')
    if not os.path.exists(p):
        return {}
    try:
        raw = json.load(open(p, encoding='utf-8'))
    except Exception:
        return {}
    out = {}
    for k, v in raw.items():
        try:
            out[k] = int(v['slot']) if isinstance(v, dict) else int(v)
        except Exception:
            continue
    return out


def load_byid(proc):
    """按名字重定向表：{姓名: 槽位}。

    优先读**工具自己装的**运行时表（新格式、随绑定实时更新），
    读不到再退到 data/patch/byid.json，最后才看旧的 S12Voice/ 目录。
    以前这里只认旧目录，界面上「来源」列永远不显示自建，绑了像没绑。
    """
    out = _byid_from_table(proc)
    if out:
        return out
    out = _byid_from_json()
    if out:
        return out
    # 旧的 S12Voice/ 遗留状态（老脚本装过的进程）
    state = os.path.join(os.path.dirname(config.HERE), 'S12Voice', 'byid_state.json')
    if os.path.exists(state):
        try:
            st = json.load(open(state))
            if st.get('pid') == proc.pid and st.get('blk'):
                tbl = st.get('tbl') or (st['blk'] + 0x80)
                ent = st.get('ent', 12)
                raw = proc.read(tbl, 16 * ent)
                for k in range(16):
                    a, b, slot = (int.from_bytes(raw[k * ent + j * 4:k * ent + j * 4 + 4], 'little')
                                  for j in range(3))
                    if a == 0 and b == 0:
                        break
                    nm = _name_from_dwords(a, b)
                    if nm:
                        out[nm] = slot
        except Exception:
            pass
    if out:
        return out
    p = os.path.join(os.path.dirname(config.HERE), 'S12Voice', 'byid.json')
    if os.path.exists(p):
        try:
            out = {k: int(v) for k, v in json.load(open(p)).items()}
        except Exception:
            out = {}
    return out


def _name_from_dwords(dw0, dw1):
    """名字块 8 字节：`術 b3 4e 00 00 | 00 b0 4b 00` —— 名在 dw0 低 16 位，
    姓在 dw1 中间 16 位（偏移 +5，不是对齐的 +4）。两种候选都试一遍。"""
    for ming_v, xing_v in ((dw0 & 0xFFFF, (dw1 >> 8) & 0xFFFF),
                           (dw0 & 0xFFFF, (dw1 >> 16) & 0xFFFF)):
        ming = _decode_field(ming_v.to_bytes(2, 'little') + b'\x00\x00')
        xing = _decode_field(xing_v.to_bytes(2, 'little') + b'\x00\x00')
        if ming and xing:
            return xing + ming
    return ''


def apply_byid(generals, mapping):
    """把按名字重定向的结果套到武将对象上。"""
    hit = 0
    for g in generals:
        if g.name and g.name in mapping:
            g.via = 'byid'
            g.slot = mapping[g.name]
            g.row = mapping[g.name]
            hit += 1
    return hit


def name_key(name, index):
    return '%s#%d' % (name, index)
