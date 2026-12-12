# -*- coding: utf-8 -*-
"""voicelink 补链自检：伪 Studio / 伪 Patch + 临时语音目录，不碰真游戏。"""
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from core import config, mods as MOD, voicelink  # noqa: E402

OK, BAD = [0], [0]


def chk(name, cond, extra=''):
    if cond:
        OK[0] += 1
        print('  [OK] %s %s' % (name, extra))
    else:
        BAD[0] += 1
        print('  [FAIL] %s %s' % (name, extra))


TMP = tempfile.mkdtemp(prefix='s12vl_')
VOICE = os.path.join(TMP, 'SND', 'VOICE')
for s in ('Battle', 'Strategy'):
    os.makedirs(os.path.join(VOICE, s))
_real = config.voice_dir
config.voice_dir = lambda which='': os.path.join(VOICE, which) if which else VOICE

NUM, ROW = '403', 403
# 磁盘上造 6 个文件：A 一条、B 一条、SP 01..03 三条、C 一条
FILES = ['S_ST_01_403_01.g1l', 'B_OK_403_01.g1l',
         'B_SP_403_01.g1l', 'B_SP_403_02.g1l', 'B_SP_403_03.g1l',
         'DUEL_403_01.g1l']
for fn in FILES:
    sub = 'Strategy' if fn.startswith('S_') else 'Battle'
    open(os.path.join(VOICE, sub, fn), 'wb').write(b'_L1G' + b'\0' * 60)

# 游戏声音表里已有的 gid（只含其中两个文件）
DB = {'S_ST_01_403_01.g1l': 501, 'B_SP_403_01.g1l': 502,
      'S_ST_01_993_01.g1l': 11, 'B_OK_993_01.g1l': 12,
      'B_SP_993_05.g1l': 13, 'B_SP_016_01.g1l': 14,
      'DUEL_993_01.g1l': 15}
BY_GID = {v: k for k, v in DB.items()}


class FakeDB(object):
    def file_of(self, gid):
        return BY_GID.get(gid, '')

    def gid_of(self, fn):
        return DB.get(fn)

    def exists(self, gid):
        return gid in BY_GID


class FakeTables(object):
    def __init__(self, st):
        self.st = st

    def set_cell(self, tag, row, col, gid):
        self.st._snap[tag][row][col] = gid
        return True

    def set_sp_cell(self, k, row, var, gid):
        self.st._snap['SP'][k][row][var] = gid
        return True

    def row(self, tag, row):
        return list(self.st._snap[tag][row])


class FakeStudio(object):
    def __init__(self):
        self.db = FakeDB()
        self.tables = FakeTables(self)
        self._snap = {'A': [[0] * 44 for _ in range(500)],
                      'B': [[0] * 12 for _ in range(500)],
                      'C': [[0] * 12 for _ in range(500)],
                      'SP': [[[0] * 5 for _ in range(500)] for _ in range(10)]}
        # 出厂基线：通用音 993
        self._snap['A'][ROW][3] = 11
        self._snap['B'][ROW][1] = 12
        self._snap['C'][ROW][0] = 15
        for k in range(10):
            self._snap['SP'][k][ROW][0] = 13
        # 两格「别人专属」与一格「已是目标文件」
        self._snap['B'][ROW][4] = 14          # B_SP_016_01 别人专属
        self._snap['SP'][0][ROW][0] = 502     # 已是 B_SP_403_01
        self._snap['SP'][9][ROW][0] = 13      # 通用音，B_SP_403_02 会来

    def source_row(self, num):
        return ROW if num == NUM else None

    def refresh(self):
        return None


class FakePatch(object):
    def __init__(self):
        self.added = {}
        self.saved = {}

    def gid_of_rel(self, rel):
        return self.added.get(rel)

    def ensure_gid(self, rel):
        g = 600 + len(self.added)
        self.added[rel] = g
        DB[os.path.basename(rel)] = g
        BY_GID[g] = os.path.basename(rel)
        return g

    def slotrows_save(self, rows):
        self.saved = rows
        return rows


try:
    st = FakeStudio()
    pt = FakePatch()
    p = voicelink.plan(st, NUM, pt)
    print('\n==== 1. 预演 ====')
    chk('目标行正确', p['row'] == ROW)
    chk('扫到 6 个文件', len(p['items']) == 6, str(len(p['items'])))
    chk('待登记 4 个', len(p['register']) == 4, str(len(p['register'])))
    # B[4] 是别人专属且没有对应 403 文件，不应出现在 changes
    chk('没有去改别人专属格',
        not any(c[0] == 'B' and c[1] == 4 for c in p['changes']))
    chk('已是目标文件的类型0被跳过',
        any(x[4] == '已是该文件' and x[1] == 'SP' and x[2] == 0
            for x in p['skip']), str(p['skip'][:3]))
    chk('A[3] 993 -> 403',
        any(c[0] == 'A' and c[1] == 3 for c in p['changes']))
    chk('B[1] 993 -> 403',
        any(c[0] == 'B' and c[1] == 1 for c in p['changes']))
    chk('SP 类型9 993 -> B_SP_403_02',
        any(c[0] == 'SP' and c[1] == 9 and c[3] == 'B_SP_403_02.g1l'
            for c in p['changes']))

    print('\n==== 2. 落地 ====')
    mp = os.path.join(TMP, 'user_mods.json')
    m = MOD.Mods(path=mp)
    before = len(m.cells)
    out = voicelink.apply(st, NUM, pt, modstore=m)
    print('  ', out)
    chk('全部格子写成功', out['done'] == out['planned'] and out['done'] > 0,
        '%d/%d' % (out['done'], out['planned']))
    chk('无失败', not out['bad'], str(out['bad']))
    chk('登记 4 个新语音', out['registered'] == 4, str(out['registered']))
    chk('A[3] 写进去了', st._snap['A'][ROW][3] == 501)
    chk('B[1] 写进去了',
        st._snap['B'][ROW][1] == DB.get('B_OK_403_01.g1l'),
        str(st._snap['B'][ROW][1]))
    chk('C[0] 写进去了', st._snap['C'][ROW][0] > 0)
    chk('SP 类型9 写进去了', st._snap['SP'][9][ROW][0] > 0)
    chk('别人专属 B[4] 没动', st._snap['B'][ROW][4] == 14)
    chk('mods 落盘', len(MOD.Mods(path=mp).cells) == before + out['done'],
        '%d -> %d' % (before, len(MOD.Mods(path=mp).cells)))
    chk('不写 slotrows（避免编号反推漂移）', not pt.saved,
        str(list(pt.saved)))

    print('\n==== 3. 幂等 ====')
    p2 = voicelink.plan(st, NUM, pt)
    chk('再预演无需改动', not p2['changes'], str(len(p2['changes'])))
    chk('再预演无需登记', not p2['register'], str(len(p2['register'])))
    out2 = voicelink.apply(st, NUM, pt, modstore=m)
    chk('再执行 0 写入', out2['done'] == 0 and not out2['bad'])

    print('\n==== 结果：%d 通过 / %d 失败 ====' % (OK[0], BAD[0]))
finally:
    config.voice_dir = _real
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if BAD[0] else 0)
