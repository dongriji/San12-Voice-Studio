"""技能语音轮流播放的探针：装/读。

装：把现有内存块里的两段跳板换成带探针的版本（行为完全一致，只多记几个数）。
读：打印探针结果 —— 调用次数、行号、战法类型、变体数、写入的计数器旧值、走到第几步。

用法：
    python tools/_probe_spcycle.py install
    进游戏放 3 次战法（最好是同一个武将同一战法）
    python tools/_probe_spcycle.py read
    python tools/_probe_spcycle.py restore   # 恢复不带探针的正式跳板
"""
import os
import struct
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import mem, patch as P  # noqa: E402


def stub_pair(pt, blk, probe):
    main = pt._spc_stub(blk, 0, P.SPC_MAIN_BACK, 'ebx', ('reg', 'esi'),
                        probe=probe, ctr_va=blk + P.SPC_CTR_OFF)
    alt = pt._spc_stub(blk, P.SPC_ALT_STUB, P.SPC_ALT_BACK, 'esi', ('stack', 8),
                       probe=probe, ctr_va=blk + P.SPC_CTR_ALT_OFF)
    return main, alt


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else 'read'
    proc = mem.Proc()
    pt = P.Patch(proc, log=lambda s: None)
    blk = pt.spcycle_blk()
    print('pid = %d，跳板块 = %s' % (proc.pid, '0x%08X' % blk if blk else '未安装'))
    if blk is None:
        print('请先在工具里点「一键安装全部补丁」')
        return 1

    if mode in ('install', 'restore'):
        probe = mode == 'install'
        a, b = stub_pair(pt, blk, probe)
        with pt.suspended():
            pt.wrv(blk, a)
            pt.wrv(blk + P.SPC_ALT_STUB, b)
            if probe:
                pt.proc.write(blk + P.SPC_PROBE_HITS, b'\x00' * 0x28)
        print('%s完成：主跳板 %d 字节，备跳板 %d 字节'
              % ('装探针' if probe else '恢复正式跳板', len(a), len(b)))
        if probe:
            print('现在进游戏，用袁术放 3 次战法，然后运行：')
            print('  python tools/_probe_spcycle.py read')
        return 0

    # read
    u32 = lambda off: struct.unpack('<i', pt.rd(blk + off, 4))[0]  # noqa: E731
    print('\n--- 探针 ---')
    print('主路径调用次数 = %d' % u32(P.SPC_PROBE_HITS))
    print('备用路径调用次数 = %d' % u32(P.SPC_PROBE_HITS + 4))
    print('最后行号 = %d   战法类型 = %d   变体数 = %d   取值 = %d   阶段 = %d'
          % (u32(P.SPC_PROBE_ROW), u32(P.SPC_PROBE_TYPE),
             u32(P.SPC_PROBE_CNT), u32(P.SPC_PROBE_VAL), u32(P.SPC_PROBE_STAGE)))

    mp = pt.rd(blk + P.SPC_MAP_OFF, 128)
    rows = [r for r in range(1024) if mp[r >> 3] & (1 << (r & 7))]
    print('\n启用行 = %s   开关 = %d' % (rows, u32(P.SPC_FLAG_OFF)))
    for r in rows[:6]:
        print('  行 %-3d 计数器 主=%d 备=%d'
              % (r, u32(P.SPC_CTR_OFF + r * 4),
                 u32(P.SPC_CTR_ALT_OFF + r * 4)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
