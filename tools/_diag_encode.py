# -*- coding: utf-8 -*-
"""定位 libsndfile 编码 Ogg Vorbis 出现「双流/重复头」的条件。"""
import ctypes
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import config, g1l, sndenc  # noqa: E402

OUT = os.path.join(config.DATA_DIR, 'cache', 'diagenc')
os.makedirs(OUT, exist_ok=True)
SRC = os.environ.get('S12_TEST_WAV') or os.path.join(OUT, 'test.wav')
if not os.path.isfile(SRC):
    # 合成一段测试音频，诊断脚本不依赖任何本机音频文件
    import math
    import struct
    import wave
    with wave.open(SRC, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b''.join(
            struct.pack('<h', int(12000 * math.sin(2 * math.pi * 440 * i / 22050)))
            for i in range(int(22050 * 0.4))))


def heads(blob):
    """返回 [(page序号, header_type, serial, seq, granule, body头4字节)]。"""
    out = []
    i, n = 0, len(blob)
    while i + 27 <= n:
        j = blob.find(b'OggS', i)
        if j < 0 or j + 27 > n:
            break
        h = struct.unpack_from('<4sBBqIIIB', blob, j)
        nseg = h[7]
        seg = blob[j + 27:j + 27 + nseg]
        if len(seg) < nseg:
            break
        body = sum(seg)
        off = j + 27 + nseg
        out.append((len(out), h[2], h[4], h[5], h[3], blob[off:off + 7]))
        i = off + body
    return out


def report(tag, path):
    blob = open(path, 'rb').read()
    hs = heads(blob)
    ident = [h for h in hs if h[5][:7] == b'\x01vorbis']
    serials = sorted(set(h[2] for h in hs))
    print('%-28s size=%6d pages=%2d ident_heads=%d serials=%s'
          % (tag, len(blob), len(hs), len(ident), serials))
    print('   ', [(h[0], h[1], h[3], h[4], h[5][:7]) for h in hs[:6]])
    return blob


def encode(path, quality, chunk, sync=False, cmd_after=False):
    l = sndenc.lib()
    buf, frames, rate, ch, fmt = sndenc.read_pcm(SRC)
    info = sndenc.SF_INFO()
    info.samplerate, info.channels = rate, ch
    info.format = sndenc.SF_FORMAT_OGG | sndenc.SF_FORMAT_VORBIS
    h = l.sf_wchar_open(os.path.abspath(path), sndenc.SFM_WRITE, ctypes.byref(info))
    assert h, sndenc._err(l)
    if quality is not None and not cmd_after:
        q = ctypes.c_double(quality)
        l.sf_command(h, sndenc.SFC_SET_VBR_ENCODING_QUALITY, ctypes.byref(q),
                     ctypes.sizeof(q))
    if chunk:
        done = 0
        while done < frames:
            k = min(chunk, frames - done)
            sub = (ctypes.c_float * (k * ch))()
            ctypes.memmove(sub, ctypes.byref(buf, done * ch * 4), k * ch * 4)
            got = l.sf_writef_float(h, sub, k)
            assert got == k, (got, k)
            done += k
    else:
        got = l.sf_writef_float(h, buf, frames)
        assert got == frames
    if quality is not None and cmd_after:
        q = ctypes.c_double(quality)
        l.sf_command(h, sndenc.SFC_SET_VBR_ENCODING_QUALITY, ctypes.byref(q),
                     ctypes.sizeof(q))
    if sync:
        l.sf_write_sync(h)
    l.sf_close(h)
    return path


def main():
    buf, frames, rate, ch, fmt = sndenc.read_pcm(SRC)
    print('SRC', SRC, frames, rate, ch, fmt)
    print()
    cases = [
        ('quality, 1-write', dict(quality=0.6, chunk=0)),
        ('no quality, 1-write', dict(quality=None, chunk=0)),
        ('quality, chunk 1024', dict(quality=0.6, chunk=1024)),
        ('no quality, chunk 1024', dict(quality=None, chunk=1024)),
        ('quality, sync', dict(quality=0.6, chunk=0, sync=True)),
        ('quality after write', dict(quality=0.6, chunk=0, cmd_after=True)),
    ]
    for tag, kw in cases:
        p = os.path.join(OUT, tag.replace(', ', '_').replace(' ', '_') + '.ogg')
        encode(p, **kw)
        blob = report(tag, p)
        # 试听
        mci = ctypes.windll.winmm.mciSendStringW
        b = ctypes.create_unicode_buffer(512)
        alias = 'diagenc'
        rc = mci('open "%s" type mpegvideo alias %s' % (p, alias), b, 512, 0)
        print('    MCI open rc=%d' % rc)
        if rc == 0:
            rc2, m2 = None, None
            rc2 = mci('status %s length' % alias, b, 512, 0)
            print('    length rc=%d %r' % (rc2, b.value))
            mci('close %s' % alias, b, 512, 0)
        print()


if __name__ == '__main__':
    main()
