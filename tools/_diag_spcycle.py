"""诊断技能语音轮流播放：读运行时开关 / 位图 / 计数器 / 变体池。

用法：python tools/_diag_spcycle.py [pid]
不写任何内存，纯读。
"""
import json
import struct
import sys
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import mem, patch as P, sounddb, config  # noqa: E402


def main():
    pid = int(sys.argv[1]) if len(sys.argv) > 1 else mem.find_pid()
    if not pid:
        print('没有找到游戏进程')
        return 1
    proc = mem.Proc(pid)
    pt = P.Patch(proc, log=lambda s: None)
    print('pid = %d' % pid)

    blk = pt.spcycle_blk()
    print('跳板块 = %s' % ('0x%08X' % blk if blk else '未安装'))
    if not blk:
        return 1

    flag = struct.unpack('<I', pt.rd(blk + P.SPC_FLAG_OFF, 4))[0]
    print('开关 flag = %d' % flag)
    mp = pt.rd(blk + P.SPC_MAP_OFF, 128)
    rows = [r for r in range(1024) if mp[r >> 3] & (1 << (r & 7))]
    print('启用行位图 = %s' % rows)

    data = json.load(open(os.path.join(HERE, 'data', 'patch', 'sptab.json'), encoding='utf-8'))
    explicit = {int(k): [int(x) for x in v] for k, v in (data.get('explicit') or {}).items()}

    # 计数器
    print('\n--- 每行计数器（只列启用行 + 前 3） ---')
    for r in rows[:10]:
        v = struct.unpack('<i', pt.rd(blk + P.SPC_CTR_OFF + r * 4, 4))[0]
        print('  行 %-4d 计数器 = %d' % (r, v))

    # 变体池
    ptrs = pt.sp_ptrs()
    db = sounddb.SoundDB(proc)
    for r in rows[:4]:
        print('\n--- 行 %d 的 10 类变体池 ---' % r)
        for k in range(P.SP_TYPES):
            raw = pt.rd(ptrs[k] + r * P.SP_COLS * 4, P.SP_COLS * 4)
            vals = struct.unpack('<5i', raw)
            names = []
            for g in vals:
                if g <= 0:
                    names.append('-1')
                else:
                    fn = db.file_of(g)
                    names.append(os.path.basename(fn) if fn else 'gid%d' % g)
            print('  类型%-3d %s' % (k + 1, ' | '.join(names)))
        print('  explicit 原值 = %s' % (explicit.get(r),))
    return 0


if __name__ == '__main__':
    sys.exit(main())
