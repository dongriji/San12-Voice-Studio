# -*- coding: utf-8 -*-
"""诊断「系统播放器打不开（错误码 277）」：对比新增 g1l 与原版 g1l 解出的 ogg。"""
import ctypes
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import config, g1l, sndenc  # noqa: E402

ROOT = config.voice_dir('Battle')
FILES = ['B_OK_403_01.g1l', 'B_OK_403_02.g1l',
         'B_DETH_403_01.g1l', 'B_OP_403_01.g1l',
         'B_SP_403_01.g1l', 'B_WIN_403_01.g1l']

mci = ctypes.windll.winmm.mciSendStringW
geterr = ctypes.windll.winmm.mciGetErrorStringW


def cmd(s):
    buf = ctypes.create_unicode_buffer(1024)
    rc = mci(s, buf, 1024, 0)
    return rc, buf.value


def errstr(rc):
    b = ctypes.create_unicode_buffer(512)
    geterr(rc, b, 512)
    return b.value


def pages(blob):
    """逐页摘要。"""
    out = []
    i, n = 0, len(blob)
    while i + 27 <= n:
        j = blob.find(b'OggS', i)
        if j < 0 or j + 27 > n:
            break
        nseg = blob[j + 26]
        seg = blob[j + 27:j + 27 + nseg]
        if len(seg) < nseg:
            break
        body_len = sum(seg)
        body_off = j + 27 + nseg
        hdr = struct.unpack_from('<4sBBqIIIB', blob, j)
        out.append({'off': j, 'ver': hdr[1], 'type': hdr[2],
                    'gran': hdr[3], 'serial': hdr[4], 'seq': hdr[5],
                    'crc': hdr[6], 'nseg': hdr[7], 'body': body_len,
                    'head': blob[body_off:body_off + min(body_len, 24)]})
        i = body_off + body_len
    return out


def main():
    print('voice_dir =', config.voice_dir())
    print('sndenc.available =', sndenc.available(), sndenc.dll_path())
    print()
    tmpdir = os.path.join(config.DATA_DIR, 'cache', 'diag277')
    os.makedirs(tmpdir, exist_ok=True)
    for fn in FILES:
        p = os.path.join(ROOT, fn)
        if not os.path.isfile(p):
            print(fn, 'NOT FOUND')
            continue
        ogg = g1l.read_ogg(p)
        print('===', fn, os.path.getsize(p), 'bytes, ogg', len(ogg or b''))
        if not ogg:
            print('   read_ogg -> None')
            continue
        info = g1l.ogg_info(ogg)
        print('   ogg_info', info)
        ps = pages(ogg)
        for k, pg in enumerate(ps[:6]):
            print('   page%d off=%d type=%d seq=%d gran=%d nseg=%d body=%d head=%r'
                  % (k, pg['off'], pg['type'], pg['seq'], pg['gran'],
                     pg['nseg'], pg['body'], pg['head']))
        print('   ... total pages', len(ps),
              'last type', ps[-1]['type'] if ps else '-',
              'eos?', bool(ps and ps[-1]['type'] & 4))
        dst = os.path.join(tmpdir, fn + '.ogg')
        with open(dst, 'wb') as f:
            f.write(ogg)
        for c in ('open "%s" type mpegvideo alias diag277' % dst,
                  'open "%s" alias diag277b' % dst):
            rc, msg = cmd(c)
            print('   MCI', c.split(' alias')[0].split('"')[1][-24:],
                  'type=' + ('mpegvideo' if 'mpegvideo' in c else 'auto'),
                  'rc=%d' % rc, errstr(rc) if rc else 'OK', repr(msg))
            if rc == 0:
                alias = c.rsplit('alias ', 1)[1]
                rc2, m2 = cmd('status %s length' % alias)
                print('      length rc=%d %r' % (rc2, m2))
                cmd('close %s' % alias)
        print()


if __name__ == '__main__':
    main()
