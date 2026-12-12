"""只读诊断：自建武将（按名字重定向）到底有没有接上。

打印：
  1. 武将表里能不能找到目标武将、索引、声型字段
  2. 记录开头 8 字节（跳板比对的就是这 8 字节）
  3. 运行时名字表的实际内容（q0 / q1 / slot）与 json 缓存
  4. A/B/C/SP 目标槽位行前几格，确认语音表本身是不是已经改了
用法：python tools/_diag_byid.py [姓名]
"""
import json
import os
import struct
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import config, generals as G, mem, tables as TB  # noqa: E402

NAME = sys.argv[1] if len(sys.argv) > 1 else '楊遜'


def main():
    proc = mem.Proc(readonly=True)
    print('pid = %d' % proc.pid)
    t = TB.Tables(proc)
    print(t.describe())

    base, gens = G.load_all(proc)
    print('\n武将表 base = 0x%08X' % base)
    hits = [g for g in gens if g.name == NAME]
    if not hits:
        print('  !! 武将表里找不到 %s（本局没加载）' % NAME)
    for g in hits:
        raw = proc.read(base + g.index * config.WJ_STRIDE, 8) or b''
        q0, q1 = struct.unpack('<II', raw) if len(raw) == 8 else (0, 0)
        print('  idx %-5d 声型 %-4d 记录头 q0=%-8d q1=%-8d (0x%08X 0x%08X)'
              % (g.index, g.snd_raw, q0, q1, q0, q1))

    # 运行时名字表
    st_path = os.path.join(config.DATA_DIR, 'patch', 'state.json')
    st = json.load(open(st_path, encoding='utf-8'))
    print('\nstate.pid = %s  byid_tbl = 0x%08X'
          % (st.get('pid'), st.get('byid_tbl') or 0))
    tbl = st.get('byid_tbl')
    if tbl and st.get('pid') == proc.pid:
        raw = proc.read(tbl, 16 * 12) or b''
        for k in range(16):
            o = k * 12
            q0, q1, slot = struct.unpack('<III', raw[o:o + 12])
            if q0 == 0 and q1 == 0:
                break
            nm = G._name_from_dwords(q0, q1)
            mark = ' <==' if nm == NAME else ''
            print('  表项 %-2d q0=%-8d q1=%-8d slot=%-4d 名字=%s%s'
                  % (k, q0, q1, slot, nm or '?', mark))

    p = os.path.join(config.DATA_DIR, 'patch', 'byid.json')
    cfg = json.load(open(p, encoding='utf-8'))
    print('\nbyid.json: %s' % json.dumps(cfg, ensure_ascii=False))

    # 目标槽位行的实际内容
    for slot in sorted({int(v['slot']) if isinstance(v, dict) else int(v)
                        for v in cfg.values()}):
        print('\n槽位 %d：' % slot)
        for tag in ('A', 'B', 'C'):
            r = t.row(tag, slot)
            print('  %s[%d] = %s' % (tag, slot, r[:6] if r else r))
        for k in (0, 1):
            print('  SP%d[%d] = %s' % (k, slot, t.sp_row(k, slot)))

    # hook 是否装着
    d = proc.read(0x54A1A8, 16)
    print('\nBYID_SITE 附近：%s' % (d.hex(' ') if d else '读不到'))
    return 0


if __name__ == '__main__':
    sys.exit(main())
