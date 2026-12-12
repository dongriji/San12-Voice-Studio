# -*- coding: utf-8 -*-
"""spcycle 端到端测试（真游戏进程）：装钩子→开→验证内存→关→验证→还原。

跑完把 call 字节还原、释放跳板块、删 spcycle.json，不留在游戏进程里。
"""
import struct
import sys

sys.path.insert(0, '.')
from core import mem, patch, sounddb  # noqa: E402

PID = 91416
SLOTS = (45, 46)


def show_pool(pt, slot):
    """打印一行 SP 池：10 类型 x 5 变体 -> 组ID 文件名。"""
    db = sounddb.SoundDB(pt.proc)
    ptrs = pt.sp_ptrs()
    for k in (0, 1, 9):
        d = pt.rd(ptrs[k] + slot * 20, 20)
        vals = struct.unpack('<5i', d)
        names = []
        for g in vals:
            fn = db.file_of(g) if g and g > 0 else None
            names.append((fn or '<?>').split('\\')[-1].replace('.g1l', '') if g and g > 0 else str(g))
        print('    类型%-2d %s' % (k + 1, names))


def main():
    proc = mem.Proc(PID)
    pt = patch.Patch(proc, log=lambda s: print('  [log]', s))

    print('== 1. 装钩子（step_spcycle）==')
    print('  ', pt.step_spcycle())
    assert pt.rd(patch.SPC_MAIN, 1) == b'\xe9'
    assert pt.rd(patch.SPC_ALT, 1) == b'\xe9'
    blk = pt.spcycle_blk()
    print('   跳板块 0x%08X' % blk)

    print('== 2. 装完先关（初始态）==')
    pt.spcycle_set([])
    assert struct.unpack('<I', pt.rd(blk + patch.SPC_FLAG_OFF, 4))[0] == 0

    print('== 3. 开启（spcycle_fill）==')
    rows = pt.spcycle_fill()
    print('   启用行：', rows)
    assert {r for r, _n in rows} == set(SLOTS), '槽位 45/46 都该启用'
    flag = struct.unpack('<I', pt.rd(blk + patch.SPC_FLAG_OFF, 4))[0]
    mp = pt.rd(blk + patch.SPC_MAP_OFF, 128)
    print('   flag=%d  MAP bit45=%d bit46=%d bit984=%d' % (
        flag, (mp[5] >> 5) & 1, (mp[5] >> 6) & 1, (mp[123] >> 0) & 1))
    assert flag == 1
    assert (mp[5] >> 5) & 1 and (mp[5] >> 6) & 1
    assert not (mp[123] & 1), '通用声型 984 不该被启用'

    print('== 4. 槽位 45 的池（应为 016 的 5 条 SP 轮流）==')
    show_pool(pt, 45)
    ptrs = pt.sp_ptrs()
    row0 = struct.unpack('<5i', pt.rd(ptrs[0] + 45 * 20, 20))
    assert all(g > 0 for g in row0) and len(set(row0)) == 5, '5 个变体位应填满且各不相同'
    # 变体数函数照常工作：直接调不了，用内存数格子验证（前缀非 -1 计数）
    assert row0[4] > 0

    print('== 5. 计数器初值 ==')
    for slot in SLOTS:
        v = struct.unpack('<I', pt.rd(blk + patch.SPC_CTR_OFF + slot * 4, 4))[0]
        print('    ctr[%d] = %d' % (slot, v))
        assert v == 0

    print('== 6. 幂等：再开一次 ==')
    rows2 = pt.spcycle_fill()
    assert {r for r, _n in rows2} == set(SLOTS)
    row0b = struct.unpack('<5i', pt.rd(ptrs[0] + 45 * 20, 20))
    assert row0b == row0, '重复开启结果应当一致'

    print('== 7. 关闭（spcycle_restore）==')
    n = pt.spcycle_restore()
    print('   恢复 %d 行' % n)
    flag = struct.unpack('<I', pt.rd(blk + patch.SPC_FLAG_OFF, 4))[0]
    mp = pt.rd(blk + patch.SPC_MAP_OFF, 128)
    assert flag == 0 and mp == b'\x00' * 128
    show_pool(pt, 45)
    row0 = struct.unpack('<5i', pt.rd(ptrs[0] + 45 * 20, 20))
    assert row0[1:] == (-1, -1, -1, -1) and row0[0] > 0, '关闭后每类型只留第 1 位'

    print('== 8. 还原钩子（不留残留）==')
    with pt.suspended():
        assert pt.proc.write(patch.SPC_MAIN, patch.SPC_MAIN_ORIG)
        assert pt.proc.write(patch.SPC_ALT, patch.SPC_ALT_ORIG)
    assert pt.rd(patch.SPC_MAIN, 5) == patch.SPC_MAIN_ORIG
    assert pt.rd(patch.SPC_ALT, 5) == patch.SPC_ALT_ORIG
    st = pt.state.get('owned') or {}
    if 'spcycle' in st:
        try:
            pt.proc.free(st['spcycle'])
        except Exception:
            pass
        del st['spcycle']
        patch.save_json('state.json', pt.state)
    import os
    if os.path.exists(patch._path('spcycle.json')):
        os.remove(patch._path('spcycle.json'))
    print('   call 已还原、跳板块已释放、spcycle.json 已删')

    print('\n全部通过。')


if __name__ == '__main__':
    main()
