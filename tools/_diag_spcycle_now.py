# -*- coding: utf-8 -*-
"""只读诊断：轮播开关 / 启用行 / 计数器 / 目标行 SP 变体池。"""
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from core import collect, config, mem, patch as P  # noqa: E402

proc = mem.Proc()
pt = P.Patch(proc, log=lambda s: None)
blk = pt.spcycle_blk()
u32 = lambda off: struct.unpack('<I', pt.rd(blk + off, 4))[0] if blk else 0  # noqa: E731
print('pid=%d  blk=%s  layout=v%d  flag=%d'
      % (proc.pid, ('0x%08X' % blk) if blk else 'None',
         u32(P.SPC_VER_OFF), u32(P.SPC_FLAG_OFF)))
if blk:
    mp = pt.rd(blk + P.SPC_MAP_OFF, 128)
    rows = [r for r in range(1024) if mp[r >> 3] & (1 << (r & 7))]
    print('启用行(%d)=%s' % (len(rows), rows))
    for r in rows[:12]:
        print('  行 %-4d 计数器 主=%d 备=%d'
              % (r, u32(P.SPC_CTR_OFF + r * 4), u32(P.SPC_CTR_ALT_OFF + r * 4)))
    print('探针: 主调用=%d 备调用=%d 行=%d 类型=%d 变体数=%d 取值=%d 阶段=%d'
          % (u32(P.SPC_PROBE_HITS), u32(P.SPC_PROBE_HITS + 4),
             u32(P.SPC_PROBE_ROW), u32(P.SPC_PROBE_TYPE), u32(P.SPC_PROBE_CNT),
             u32(P.SPC_PROBE_VAL), u32(P.SPC_PROBE_STAGE)))

for f in ('spcycle.json', 'patch/sptab.json', 'user_mods.json'):
    p = os.path.join(config.DATA_DIR, f)
    if os.path.isfile(p):
        d = json.load(open(p, encoding='utf-8'))
        if f == 'patch/sptab.json':
            ex = d.get('explicit') or {}
            print('sptab.explicit 行(%d) = %s' % (len(ex), sorted(int(k) for k in ex)))
            print('sptab.borrow 403 =', (d.get('borrow') or {}).get('403'))
        elif f == 'user_mods.json':
            c = d.get('cells') or {}
            k = [x for x in c if ':403:' in x or x.startswith('SP:')]
            print('user_mods 总 %d，403 相关 %d，示例 %s' % (len(c), len(k), k[:8]))
        else:
            print('spcycle.json =', d)

st = collect.Studio(readonly=True)
for row in (403, 16, 38):
    print('\n--- 内存 SP 行 %d ---' % row)
    for k in range(10):
        vals = st._snap['SP'][k][row] if row < len(st._snap['SP'][k]) else []
        names = [st.db.file_of(g) if g and g > 0 else str(g) for g in vals]
        n_valid = sum(1 for g in vals if g and g > 0 and st.db.file_of(g))
        print('  类型%-2d 变体数=%d %s' % (k, n_valid, names))

print('\n--- 磁盘 B_SP_403 / B_SP_016 ---')
d = config.voice_dir('Battle')
for fn in sorted(os.listdir(d)):
    if fn.startswith(('B_SP_403_', 'B_SP_016_')):
        print(' ', fn)
