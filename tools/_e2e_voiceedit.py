# -*- coding: utf-8 -*-
"""语音替换自检：全程在临时目录里跑，绝不碰真实游戏语音目录。

    python tools/_e2e_voiceedit.py
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import config, g1l, sndenc, voiceedit as V

OK = [0]
BAD = [0]


def chk(name, cond, extra=''):
    if cond:
        OK[0] += 1
        print('  [OK] %s %s' % (name, extra))
    else:
        BAD[0] += 1
        print('  [FAIL] %s %s' % (name, extra))


def banner(s):
    print('\n' + '=' * 8 + ' ' + s + ' ' + '=' * 8)


TMP = tempfile.mkdtemp(prefix='s12ve_')
GAME = os.path.join(TMP, 'game')
VOICE = os.path.join(GAME, 'SND', 'VOICE')
for s in ('Battle', 'Strategy'):
    os.makedirs(os.path.join(VOICE, s))
DATA = os.path.join(TMP, 'data')
os.makedirs(DATA)

_real_voice_dir, _real_data_dir = config.voice_dir, config.DATA_DIR
config.voice_dir = lambda which='': os.path.join(VOICE, which) if which else VOICE
config.DATA_DIR = DATA

# 造几份素材：wav / mp3 / ogg / g1l（用 sndenc 自己产，免得依赖外部文件）
from core import sndenc as SE
import ctypes
import math

_tmp = os.path.join(TMP, 'src')
os.makedirs(_tmp)
N = 22050
buf = (ctypes.c_float * N)()
for i in range(N):
    buf[i] = 0.25 * math.sin(2 * math.pi * 330 * i / 22050)
l = SE.lib()
for fmt, name in ((0x010000 | 0x0002, 'a.wav'),
                  (0x230000 | 0x0082, 'a.mp3'),
                  (0x200000 | 0x0060, 'a.ogg')):
    info = SE.SF_INFO()
    info.samplerate, info.channels, info.format = 22050, 1, fmt
    h = l.sf_wchar_open(os.path.join(_tmp, name), SE.SFM_WRITE,
                        ctypes.byref(info))
    l.sf_writef_float(h, buf, N)
    l.sf_close(h)
SE.convert(os.path.join(_tmp, 'a.wav'), os.path.join(_tmp, 'a.g1l'))
print('临时目录', TMP)

try:
    banner('1. 命名规律与候选格')
    tpl = V.slot_template()
    chk('候选模板 >= 145 组合', len(tpl) >= 145, '实际 %d' % len(tpl))
    chk('B_SP 有 01..10',
        len([1 for p, v in tpl if p == 'B_SP']) >= 10)
    chk('排除事件语音', not any(p.startswith('EV') for p, _ in tpl))
    slots = V.slots_for('777')
    chk('自定义编号也列得出全部候选', len(slots) == len(tpl),
        '%d 条' % len(slots))
    chk('全是「缺失」', all(s.state == '缺失' for s in slots))
    chk('文件名符合规律',
        all(s.filename == '%s_777_%s.g1l' % (s.prefix, s.var) for s in slots))
    from core import pack
    chk('S_OR_01 落 Strategy',
        next(s for s in slots if s.prefix == 'S_OR_01').sub == 'Strategy')
    chk('B_SP 落 Battle',
        next(s for s in slots if s.prefix == 'B_SP').sub == 'Battle')

    banner('2. 批量文件名配对')
    cases = [('B_SP_777_01.mp3', ('B_SP', '01')),
             ('S_OR_01_777_02.wav', ('S_OR_01', '02')),
             ('B_OK_02.ogg', ('B_OK', '02')),
             ('DUEL_12.g1l', ('DUEL', '12')),
             ('B_SP_016_01.mp3', None),      # 编号不符
             ('README.txt', None),
             ('EV51_00.mp3', None)]          # 事件语音
    for fn, want in cases:
        got = V.match_source(os.path.join(_tmp, fn), '777')
        chk('匹配 %s' % fn, got == want, '-> %s' % (got,))

    banner('3. 纯新增（按命名规律落到游戏目录）')
    info = V.apply_one('777', 'B_SP', '01', os.path.join(_tmp, 'a.wav'))
    dst = os.path.join(VOICE, 'Battle', 'B_SP_777_01.g1l')
    chk('文件已生成', os.path.isfile(dst), info['codec'])
    chk('是合法 g1l', g1l.probe(dst)['ok'])
    chk('登记为 add', V.items()['B_SP_777_01.g1l']['kind'] == 'add')
    chk('状态=新增', V.slots_for('777')[0].state != '缺失')
    s = next(x for x in V.slots_for('777') if x.filename == 'B_SP_777_01.g1l')
    chk('Slot 状态=新增', s.state == '新增')
    chk('edit_count(777)=1', V.edit_count('777') == 1)

    banner('4. 替换已有文件 + 备份 + 重复改不覆盖备份')
    # 先造一个「原版」文件（模拟玩家自己转好丢进去的）
    orig = os.path.join(_tmp, 'orig.g1l')
    SE.convert(os.path.join(_tmp, 'a.mp3'), orig)
    shutil.copy2(orig, os.path.join(VOICE, 'Battle', 'B_OP_777_01.g1l'))
    orig_bytes = open(orig, 'rb').read()
    V.apply_one('777', 'B_OP', '01', os.path.join(_tmp, 'a.ogg'))
    fn = 'B_OP_777_01.g1l'
    chk('登记为 replace', V.items()[fn]['kind'] == 'replace')
    bk = os.path.join(V.backup_dir(), 'Battle', fn)
    chk('原文件已备份', os.path.isfile(bk))
    chk('备份字节 = 原版', open(bk, 'rb').read() == orig_bytes)
    chk('目标文件已变', open(os.path.join(VOICE, 'Battle', fn), 'rb').read() != orig_bytes)
    s = next(x for x in V.slots_for('777') if x.filename == fn)
    chk('状态=已改', s.state == '已改')
    V.apply_one('777', 'B_OP', '01', os.path.join(_tmp, 'a.wav'))
    chk('二次改仍是 replace', V.items()[fn]['kind'] == 'replace')
    chk('备份仍是最初原版', open(bk, 'rb').read() == orig_bytes)

    banner('5. 恢复')
    V.restore(fn)
    chk('replace 恢复成原版',
        open(os.path.join(VOICE, 'Battle', fn), 'rb').read() == orig_bytes)
    chk('登记已清', fn not in V.items())
    chk('备份已清', not os.path.exists(bk))
    V.restore('B_SP_777_01.g1l')
    chk('add 恢复 = 删掉文件', not os.path.exists(dst))
    chk('登记清空', not V.items())

    banner('6. 批量')
    src_dir = os.path.join(_tmp, 'batch')
    os.makedirs(src_dir)
    for fn in ('B_SP_777_01.mp3', 'B_SP_777_02.wav', 'B_OK_777_01.ogg',
               'S_OR_01_777_01.g1l', 'notes.txt', 'B_SP_016_01.mp3'):
        shutil.copy2(os.path.join(_tmp, 'a.mp3' if fn.endswith('.mp3') else
                                  'a.wav' if fn.endswith('.wav') else
                                  'a.ogg' if fn.endswith('.ogg') else
                                  'a.g1l'), os.path.join(src_dir, fn))
    hit, miss, dup = V.plan_batch('777', [src_dir])
    chk('命中 4 条', len(hit) == 4, str([s.filename for s, _ in hit]))
    chk('未匹配 1 条（编号不符的；.txt 不算音频）', len(miss) == 1,
        str([os.path.basename(x) for x in miss]))
    ok, bad = V.apply_batch(hit)
    chk('批量成功 4 条', len(ok) == 4 and not bad, str(bad))
    chk('4 条全部落盘',
        all(os.path.isfile(os.path.join(VOICE, s.sub, s.filename))
            for s, _ in hit))
    chk('全是可播 g1l',
        all(g1l.probe(os.path.join(VOICE, s.sub, s.filename))['ok']
            for s, _ in hit))
    n, bad2 = V.restore_all('777')
    chk('一键恢复全部', n == 4 and not bad2, str(bad2))
    # B_OP_777_01 是第 4 节「恢复成原版」留下的，本来就该在
    chk('只剩恢复回来的原版',
        sorted(f for d in ('Battle', 'Strategy')
               for f in os.listdir(os.path.join(VOICE, d))
               if f.endswith('.g1l')) == ['B_OP_777_01.g1l'])
    chk('登记清空', not V.items())

    banner('结果：%d 通过 / %d 失败' % (OK[0], BAD[0]))
finally:
    config.voice_dir, config.DATA_DIR = _real_voice_dir, _real_data_dir
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if BAD[0] else 0)
