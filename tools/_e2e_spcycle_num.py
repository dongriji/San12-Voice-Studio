# -*- coding: utf-8 -*-
"""编号行加入技能语音轮播的自检（全离线：临时目录 + 伪 Patch / 伪 DB）。

    python tools/_e2e_spcycle_num.py
"""
import contextlib
import json
import os
import shutil
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from core import collect, config, mods as MOD, patch as P, sounddb  # noqa: E402

OK, BAD = [0], [0]


def chk(name, cond, extra=''):
    if cond:
        OK[0] += 1
        print('  [OK] %s %s' % (name, extra))
    else:
        BAD[0] += 1
        print('  [FAIL] %s %s' % (name, extra))


TMP = tempfile.mkdtemp(prefix='s12spn_')
VOICE = os.path.join(TMP, 'SND', 'VOICE')
os.makedirs(os.path.join(VOICE, 'Battle'))
_real_v, _real_d = config.voice_dir, config.DATA_DIR
config.voice_dir = lambda which='': os.path.join(VOICE, which) if which else VOICE
config.DATA_DIR = os.path.join(TMP, 'data')
os.makedirs(config.DATA_DIR)

GIDS = {'B_SP_403_01.g1l': 1031, 'B_SP_403_02.g1l': 3428,
        'B_SP_403_03.g1l': 3429, 'B_SP_403_04.g1l': 3430,
        'B_SP_403_05.g1l': 3431}
for i in range(1, 6):
    open(os.path.join(VOICE, 'Battle', 'B_SP_403_%02d.g1l' % i), 'wb').write(b'x')
for i in range(1, 11):                      # 原版通用声线：不该被纳入
    fn = 'B_SP_984_%02d.g1l' % i
    open(os.path.join(VOICE, 'Battle', fn), 'wb').write(b'x')
    GIDS[fn] = 9000 + i
for i in range(1, 6):                      # 语音包编号：走 explicit 槽位
    fn = 'B_SP_016_%02d.g1l' % i
    open(os.path.join(VOICE, 'Battle', fn), 'wb').write(b'x')
    GIDS[fn] = 8000 + i

# voice_edit.json：只有 403 被工具动过 B_SP
items = {}
for i in range(1, 6):
    fn = 'B_SP_403_%02d.g1l' % i
    items[fn] = {'kind': 'replace' if i == 1 else 'add', 'num': '403',
                 'src': 'x.wav'}
json.dump({'items': items}, open(os.path.join(config.DATA_DIR, 'voice_edit.json'),
                                'w', encoding='utf-8'))
# user_mods：403 行 9 个类型的变体 0（apply_mods 最后会盖回这些值）
CELLS = {'SP:%d:403:0' % k: v for k, v in
         ((0, 1031), (1, 3430), (2, 3429), (3, 3431), (4, 3431),
          (5, 3431), (6, 3430), (7, 3431), (8, 3431), (9, 3428))}
json.dump({'version': 1, 'cells': CELLS},
          open(os.path.join(config.DATA_DIR, 'user_mods.json'), 'w',
               encoding='utf-8'))

_real_sdb, _real_studio, _real_mods, _real_save = (
    sounddb.SoundDB, collect.Studio, MOD.Mods, P.save_json)
ROWS = []


class FakeDB(object):
    def gid_of(self, fn):
        return GIDS.get(fn)


class FakeStudio(object):
    def source_row(self, num):
        return int(num)


class FakeMods(object):
    def __init__(self, *a, **k):
        self.cells = CELLS


sounddb.SoundDB = lambda proc: FakeDB()
collect.Studio = lambda readonly=False: FakeStudio()
MOD.Mods = FakeMods
P.save_json = lambda *a, **k: None


class FakePatch(P.Patch):
    def __init__(self):
        self.proc = object()
        self._log = lambda s: None
        self.pool = {}
        self.filled = []
        self.set_rows = []

    def ensure_gid(self, rel, var=1):
        raise AssertionError('全表已有的文件不该再登记一次')

    def suspended(self):
        return contextlib.nullcontext()

    def sp_ptrs(self):
        return [k * 100000 for k in range(10)]

    def sp_row(self, k, row):
        return list(self.pool.get((k, row), [-1] * 5))

    def wrv(self, va, data):
        k, row = va // 100000, (va % 100000) // 20
        self.pool[(k, row)] = list(struct.unpack('<5i', data))

    def _spcycle_rows(self):
        return [45]

    def _sp_variants_of_slot(self, slot):
        return [8000 + i for i in range(1, 6)]

    def _sp_fill_row(self, slot, gids):
        self.filled.append(slot)

    def spcycle_blk(self):
        return 0x10000000

    def spcycle_set(self, rows):
        self.set_rows = list(rows)


try:
    pt = FakePatch()
    print('\n==== 1. 编号筛选：只认工具补过战法语音的编号 ====')
    v = pt._spcycle_disk_variants()
    chk('只收 403', list(v) == ['403'], str(list(v)))
    chk('原版 984 通用声线被排除', '984' not in v)
    chk('槽位编号 016 不在登记里也排除', '016' not in v)
    chk('403 的 5 个 gid 用全表查（01 是原版 1031）',
        v['403'] == [1031, 3428, 3429, 3430, 3431], str(v['403']))

    print('\n==== 2. 行映射 ====')
    nr = pt._spcycle_num_rows(v)
    chk('403 -> 行 403', list(nr) == [403], str(list(nr)))

    print('\n==== 3. 填池：按 user_mods 的最终值排序列 ====')
    # 模拟 apply_user 里 step_sptab_map 先把变体 0 写成借用行的值
    for k in range(10):
        pt.pool[(k, 403)] = [1031, -1, -1, -1, -1]
    pt._sp_fill_num_row(403, v['403'])
    pools = [pt.pool[(k, 403)] for k in range(10)]
    chk('10 个类型都填满 5 个不同 gid',
        all(len(set(p)) == 5 and min(p) > 0 for p in pools))
    chk('变体 0 = user_mods 目标值',
        all(p[0] == CELLS['SP:%d:403:0' % k] for k, p in enumerate(pools)))
    chk('序列正好是 01..05 各一次',
        all(set(p) == set(v['403']) for p in pools))
    # apply_mods 盖回同值 -> 0 漂移
    after = [[CELLS['SP:%d:403:0' % k]] + p[1:] for k, p in enumerate(pools)]
    chk('apply_mods 重放后零漂移', after == pools)

    print('\n==== 4. 开关位图 ====')
    rows = pt.spcycle_fill()
    chk('启用行含 45 与 403', set(pt.set_rows) == {45, 403}, str(pt.set_rows))
    chk('显式槽位行仍照老逻辑填池', pt.filled == [45])
    chk('返回 (行, 变体数)',
        sorted(rows) == [(45, 5), (403, 5)], str(rows))
    chk('通用声线行 984 未启用', 984 not in pt.set_rows)

    print('\n==== 结果：%d 通过 / %d 失败 ====' % (OK[0], BAD[0]))
finally:
    sounddb.SoundDB, collect.Studio, MOD.Mods, P.save_json = (
        _real_sdb, _real_studio, _real_mods, _real_save)
    config.voice_dir, config.DATA_DIR = _real_v, _real_d
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if BAD[0] else 0)
