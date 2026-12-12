# -*- coding: utf-8 -*-
"""本次三项改动的端到端自检（不写游戏目录、不弹文件对话框）。

    <带 tkinter 的 python> tools/_e2e_playfix.py

1. 编码修复：encode_ogg 产出单流 Ogg，MCI 能直接打开（不再 277）
2. 播放兜底：链式 Ogg 裁流 + PCM16 WAV，Player.play 能播
3. 界面：最右「试听」列、单击 ▶ 播放、双击其它格选文件、双击 ▶ 不弹窗
"""
import ctypes
import os
import shutil
import sys
import tempfile
import tkinter as tk

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from core import audio, config, g1l, sndenc  # noqa: E402

OK, BAD = [0], [0]


def chk(name, cond, extra=''):
    if cond:
        OK[0] += 1
        print('  [OK] %s %s' % (name, extra))
    else:
        BAD[0] += 1
        print('  [FAIL] %s %s' % (name, extra))


mci = ctypes.windll.winmm.mciSendStringW


def mci_open(path, kind='mpegvideo', alias='chkfix'):
    b = ctypes.create_unicode_buffer(512)
    rc = mci('open "%s" type %s alias %s' % (path, kind, alias), b, 512, 0)
    if rc == 0:
        mci('close %s' % alias, b, 512, 0)
    return rc


TMP = tempfile.mkdtemp(prefix='s12fix_')


def _make_test_wav(path, secs=0.4, rate=22050):
    """合成一段测试音频，自检不依赖任何本机音频文件。"""
    import math
    import struct
    import wave
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b''.join(
            struct.pack('<h', int(12000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(int(rate * secs))))
    return path


SRC = _make_test_wav(os.path.join(TMP, 'test.wav'))
OLD = os.path.join(config.DATA_DIR, 'cache', 'diag277')  # 修之前留的链式样本

try:
    print('\n==== 1. 编码修复：单流 Ogg ====')
    buf, frames, rate, ch, fmt = sndenc.read_pcm(SRC)
    dst = os.path.join(TMP, 'enc.ogg')
    sndenc.encode_ogg(dst, buf, frames, rate, ch, quality=0.6)
    blob = open(dst, 'rb').read()
    chk('编码产出非空', len(blob) > 1000, '%d bytes' % len(blob))
    chk('只有一套识别头', blob.count(b'\x01vorbis') == 1,
        str(blob.count(b'\x01vorbis')))
    chk('last_stream 判定为单流', g1l.last_stream(blob) is None)
    chk('只有一个 serial',
        len({g1l.ogg_info(blob)['serial']}) == 1)
    chk('MCI 直接打开成功（无 277）', mci_open(dst) == 0,
        'rc=%d' % mci_open(dst))
    chk('libsndfile 能读回', sndenc.read_pcm(dst)[1] == frames)
    chk('时长正确', abs(g1l.ogg_info(blob)['duration'] - frames / rate) < 0.05,
        '%.2f' % g1l.ogg_info(blob)['duration'])
    chk('last_stream(None) 不炸', g1l.last_stream(None) is None)

    print('\n==== 2. 链式 Ogg 兜底 ====')
    old = os.path.join(OLD, 'B_OK_403_01.g1l.ogg')
    if os.path.isfile(old):
        chained = open(old, 'rb').read()
        chk('样本确为链式', chained.count(b'\x01vorbis') == 2)
        chk('MCI 直开失败（复现 277）', mci_open(old) == 277,
            'rc=%d' % mci_open(old))
        tail = g1l.last_stream(chained)
        chk('裁出最后一个流', bool(tail) and tail[:4] == b'OggS')
        tailp = os.path.join(TMP, 'tail.ogg')
        open(tailp, 'wb').write(tail or b'')
        chk('裁出的流单头', (tail or b'').count(b'\x01vorbis') == 1)
        chk('裁出的流 MCI 可开', mci_open(tailp) == 0,
            'rc=%d' % mci_open(tailp))
        p = audio.Player(cache_dir=os.path.join(TMP, 'cache'))
        wav = p._pcm_wav(old)
        chk('_pcm_wav 产出 WAV', bool(wav) and os.path.getsize(wav) > 44,
            wav or '')
        if wav:
            chk('WAV 可被 waveaudio 打开', mci_open(wav, 'waveaudio') == 0)
    else:
        print('  (跳过：没有链式样本)')

    print('\n==== 3. 真实两条语音播放 ====')
    p = audio.Player(cache_dir=os.path.join(TMP, 'cache2'))
    for fn in ('B_OK_403_01.g1l', 'B_OK_403_02.g1l'):
        q = os.path.join(config.voice_dir('Battle'), fn)
        ok, msg = p.play(q)
        chk('%s 播放成功' % fn, ok, msg)
        p.stop()
        ogg = g1l.read_ogg(q)
        chk('%s 已是单流' % fn, g1l.last_stream(ogg) is None)
    chk('未走 WAV 兜底（直接 MCI 成功）',
        not any(x.endswith('.wav') for x in os.listdir(os.path.join(TMP, 'cache2'))))

    print('\n==== 4. 界面：试听列 / 双击 ====')
    VOICE = os.path.join(TMP, 'SND', 'VOICE')
    for s in ('Battle', 'Strategy'):
        os.makedirs(os.path.join(VOICE, s))
    _real_v, _real_d = config.voice_dir, config.DATA_DIR
    config.voice_dir = lambda which='': os.path.join(VOICE, which) if which else VOICE
    config.DATA_DIR = os.path.join(TMP, 'data')
    os.makedirs(config.DATA_DIR)
    shutil.copy2(os.path.join(_real_d, 'number_names.json'),
                 os.path.join(config.DATA_DIR, 'number_names.json'))
    from core import catalog
    catalog._name_cache = None

    class FakeApp(tk.Tk):
        def __init__(self):
            super().__init__()
            self.withdraw()
            self.player = type('P', (), {'play': lambda s, x: (True, 'ok')})()
            self._num_win = None
            from ui import app as A
            self.open_voicewin = lambda num=None: A.App.open_voicewin(self, num)
            self.refresh_names = lambda: None

    app = FakeApp()
    from ui import voicewin as W
    win = W.VoiceWindow(app, '403')
    win.update()
    cols = win.tree['columns']
    chk('最右是试听列', cols[-1] == 'play', str(cols))
    chk('试听列标题', win.tree.heading('play', 'text') == '试听')
    chk('试听列居中不拉伸',
        str(win.tree.column('play', 'anchor')) == 'center'
        and not win.tree.column('play', 'stretch'))
    chk('有 _click/_dbl/_hit_play',
        all(hasattr(win, x) for x in ('_click', '_dbl', '_hit_play')))
    chk('没有「同步到游戏」按钮，改为自动同步',
        not hasattr(win, 'btn_sync') and hasattr(win, '_auto_sync')
        and hasattr(win, 'rescan'))
    chk('缺失行试听格为空',
        all(win.tree.set(i, 'play') == '' for i in win.tree.get_children()))
    # 造一条已有文件，检查 ▶
    real = os.path.join(_real_v('Battle'), 'B_OP_403_01.g1l')
    shutil.copy2(real, os.path.join(VOICE, 'Battle', 'B_OP_403_01.g1l'))
    win.reload()
    win.update()
    chk('已有行显示 ▶', win.tree.set('B_OP_403_01.g1l', 'play') == '▶')
    # 双击其它格 -> replace_one；双击试听格 -> 不弹
    calls = []
    win.replace_one = lambda: calls.append('replace')
    win.play_sel = lambda: calls.append('play')
    ev = type('E', (), {'x': 10, 'y': 10})()
    win._hit_play = lambda e: None
    win._dbl(ev)
    chk('双击普通格走选文件', calls == ['replace'], str(calls))
    calls[:] = []
    win._hit_play = lambda e: 'B_OP_403_01.g1l'
    chk('双击试听格被拦下', win._dbl(ev) == 'break' and calls == [])
    calls[:] = []
    win._click(ev)
    chk('单击试听格走播放', calls == ['play'], str(calls))
    win.destroy()
    app.destroy()
    config.voice_dir, config.DATA_DIR = _real_v, _real_d
    catalog._name_cache = None

    print('\n==== 结果：%d 通过 / %d 失败 ====' % (OK[0], BAD[0]))
finally:
    shutil.rmtree(TMP, ignore_errors=True)
sys.exit(1 if BAD[0] else 0)
