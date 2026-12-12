# -*- coding: utf-8 -*-
"""静态度量：校验轮播跳板的机器码（不需要游戏在跑）。

重点盯两条曾被写错的指令：
  · `bt [disp32], reg` —— 不能带 SIB，否则行号会被再加一次，位图永远测不中；
  · 计数器读写要用行号寄存器（先 mov ecx,reg 再 [ecx*4+ctr]），且两套互不重叠。

用法：python tools/_check_spc_stub.py
"""
import sys

sys.path.insert(0, '.')

try:
    import capstone
except ImportError:                                   # 没装就跳过，不阻塞打包
    capstone = None

from core import patch as P  # noqa: E402

BLK = 0x10000000


def dis(code, base):
    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
    return list(md.disasm(code, base))


def main():
    if capstone is None:
        print('未安装 capstone，跳过静态检查')
        return 0
    bad = 0
    cases = (
        ('主路径', 0, P.SPC_MAIN_BACK, 'ebx', ('reg', 'esi'), 'ebx',
         BLK + P.SPC_CTR_OFF),
        ('备用路径', P.SPC_ALT_STUB, P.SPC_ALT_BACK, 'esi', ('stack', 8), 'esi',
         BLK + P.SPC_CTR_ALT_OFF),
    )
    for name, off, back, reg, slot, want_reg, ctr in cases:
        base = BLK + off
        code = P.Patch._spc_stub(None, BLK, off, back, reg, slot, ctr_va=ctr)
        ins = dis(code, base)
        covered = sum(i.size for i in ins)
        print('== %s：%d 字节，解码覆盖 %d %s'
              % (name, len(code), covered, 'OK' if covered == len(code) else '!!不完整'))
        if covered != len(code):
            bad += 1
        # 1) bt 必须是 [disp32]（不带 SIB）
        bts = [i for i in ins if i.mnemonic == 'bt']
        if len(bts) != 1:
            print('  !! bt 条数 = %d，应为 1' % len(bts))
            bad += 1
        else:
            bt = bts[0]
            # 正确定址：0f a3 / modrm(disp32 无 SIB) + disp32 = 7 字节；
            # 若 ModRM 的 r/m=100（带 SIB）则会多 1 字节，且行号被重复相加。
            want_addr = '[0x%x]' % (BLK + P.SPC_MAP_OFF)
            ok = (bt.op_str == 'dword ptr %s, %s' % (want_addr, want_reg)
                  and len(bt.bytes) == 7 and bt.bytes[2] & 0xC7 == 0x05)
            print('  bt  %-28s %s' % (bt.op_str, 'OK' if ok
                                      else '!!应为 dword ptr %s, %s（7 字节、无 SIB）'
                                      % (want_addr, want_reg)))
            if not ok:
                bad += 1
        # 2) 计数器地址 = 行号*4 + 各自基址
        want_disp = '[ecx*4 + 0x%x]' % ctr
        for mn in ('mov', 'inc'):
            hit = [i for i in ins if i.mnemonic == mn and 'ecx*4' in i.op_str]
            if not hit:
                print('  !! 少了 %s [ecx*4+ctr]' % mn)
                bad += 1
            elif hit[0].op_str.endswith(want_disp) is False:
                print('  !! %s 地址 %s，应为 %s' % (mn, hit[0].op_str, want_disp))
                bad += 1
        # 3) 跳板不能越过 0x100 的槽位
        if off + len(code) > (P.SPC_ALT_STUB if off == 0 else P.SPC_VER_OFF):
            print('  !! 跳板越界：末端 %d' % (off + len(code)))
            bad += 1
    print('\n%s' % ('全部通过' if not bad else '失败 %d 项' % bad))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
