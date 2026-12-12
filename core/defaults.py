# -*- coding: utf-8 -*-
"""原版默认值：让「恢复默认」不依赖游戏是否被动过。

三条事实（都在 P0 里核对过）
---------------------------
1. 原版 A 表只有 24 行（声型 0..23）。声型 24..44 由折回表 0x1E11C90
   映射到这 24 行之一 —— 也就是说那 21 位名将的「内政语音」本来就是某个
   通用音，Strategy 目录里也确实没有他们的文件（439 / 245 / 134 全是 0 个）。
   注意折回表是 **45 项**（0..44）：声型 44（黄忠）折到第 4 行 = 老將男 988，
   不是第 0 行的年轻男 984。
2. B / C / 战法组表各 45 行（声型 0..44），第 44 行是黄忠（内容 = 988 老将男全套）。
3. 45 行以上没有任何原版数据，游戏按第 0 行（984）兜底。

所以「默认值」= 上面这三条规则算出来的结果，可以从快照直接还原。
"""
import json
import os

from . import config

# 声型行 -> 文件编号（官方对照 + 实测确认）
DEFAULT_MAP = {i: 984 + i for i in range(14)}
DEFAULT_MAP.update({
    14: 635, 15: 98, 16: 432, 17: 343, 18: 365, 19: 370, 20: 367, 21: 289,
    22: 660, 23: 395, 24: 439, 25: 515, 26: 245, 27: 602, 28: 136, 29: 293,
    30: 63, 31: 225, 32: 85, 33: 118, 34: 557, 35: 60, 36: 124, 37: 18,
    38: 403, 39: 493, 40: 144, 41: 471, 42: 290, 43: 558, 44: 134,
})
# 44 号行的内容是 988（黄忠用的是老将男全套）
ROW44_NUMBER = 988

SNAP_FILE = os.path.join(config.DATA_DIR, 'orig_tables.json')
FOLD_VA = 0x1E11C90
FOLD_N = 45                  # 0..44；折回函数是 cmp eax,0x2c，44 也算有效下标
FOLD_44 = 4                  # 老快照缺的第 45 项：声型 44（黄忠）-> 行 4（988）

_INV_MAP = None


def inv_map():
    """DEFAULT_MAP 的反向表：编号 -> 原版声型行（98 -> 15 关羽）。"""
    global _INV_MAP
    if _INV_MAP is None:
        _INV_MAP = {v: k for k, v in DEFAULT_MAP.items()}
    return _INV_MAP


def orig_snd_row(snd):
    """idmode 补丁后，武将的声型字段存的是「编号」（关羽 98、诸葛亮 289、
    黄忠 134、袁绍 18）。查原版快照前必须反查回原版声型行：

        98  -> 15（A 表第 15 行 = 098 全套）
        134 -> 44（A 走折回 fold[44]=4 -> 988）
        18  -> 37（袁绍；注意与「孙坚声型 18」撞值，靠 idmode 是否在用来区分）

    查不到（本来就是声型 0..44 或语音包槽位 45+）原样返回。
    """
    return inv_map().get(snd, snd)


def fold_table(proc):
    raw = proc.read(FOLD_VA, FOLD_N * 4)
    if not raw:
        return list(range(FOLD_N))
    return list(int.from_bytes(raw[i * 4:i * 4 + 4], 'little') for i in range(FOLD_N))


def capture(proc, tables):
    """把原版四张表 + 折回表存到 data/orig_tables.json。"""
    snap = {
        'fold': fold_table(proc),
        'default_map': {str(k): v for k, v in DEFAULT_MAP.items()},
        'A': [proc.i32(config.ORIG_A + i * 4)
              for i in range(config.ORIG_A_ROWS * config.ORIG_A_COLS)],
        'B': [proc.i32(config.ORIG_B + i * 4)
              for i in range(config.ORIG_B_ROWS * config.B_COLS)],
        'C': [proc.i32(config.ORIG_C + i * 4)
              for i in range(config.ORIG_B_ROWS * config.C_COLS)],
        'SP': [[proc.i32(ptr + i * 4)
                for i in range(config.ORIG_SP_ROWS * config.SP_COLS)]
               for ptr in config.SP_ORIG_PTRS],
        'dims': {'A': [config.ORIG_A_ROWS, config.ORIG_A_COLS],
                 'B': [config.ORIG_B_ROWS, config.B_COLS],
                 'C': [config.ORIG_B_ROWS, config.C_COLS],
                 'SP': [config.ORIG_SP_ROWS, config.SP_COLS]},
    }
    tmp = SNAP_FILE + '.tmp'
    json.dump(snap, open(tmp, 'w'), separators=(',', ':'))
    os.replace(tmp, SNAP_FILE)
    return snap


def load():
    if not os.path.exists(SNAP_FILE):
        return None
    snap = json.load(open(SNAP_FILE))
    # 早期快照只存了 44 项，声型 44 会被当成「越界」算到第 0 行（984 年轻男）。
    # 就地补上第 45 项，这样老用户的 data/orig_tables.json 不用重抓也对。
    fold = snap.get('fold') or []
    if len(fold) == FOLD_N - 1:
        fold.append(FOLD_44)
        snap['fold'] = fold
    return snap


def default_a(snap, snd):
    if snd < 0:
        return None
    t = snap['A']
    cols = snap['dims']['A'][1]
    rows = snap['dims']['A'][0]
    if snd < rows:
        r = snd
    elif snd < len(snap['fold']):
        r = snap['fold'][snd]
    else:
        r = 0
    if r >= rows:
        return None
    return t[r * cols:(r + 1) * cols]


def default_bc(snap, tag, snd):
    if snd < 0:
        return None
    t = snap[tag]
    cols = snap['dims'][tag][1]
    rows = snap['dims'][tag][0]
    r = snd if snd < rows else 0
    return t[r * cols:(r + 1) * cols]


def default_sp(snap, type_idx, snd):
    if snd < 0 or not (0 <= type_idx < len(snap['SP'])):
        return None
    cols = snap['dims']['SP'][1]
    rows = snap['dims']['SP'][0]
    r = snd if snd < rows else 0
    return snap['SP'][type_idx][r * cols:(r + 1) * cols]
