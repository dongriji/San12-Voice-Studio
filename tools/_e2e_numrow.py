"""自检：批量替换的「编号 -> 源行」映射（语音包编号 vs 内置编号）。

回归背景：以前 _src_row 一律用 int(编号) 当行号，自己加的语音包
（016 之类）绑在 45 以上的槽位行，选 016 会抄到第 16 行（张飞原版），
中文配音根本没被用上，听起来像「配好的声音回退成通用音」。

用法：python tools/_e2e_numrow.py   （需游戏在剧本内）
"""
import sys
import os

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import collect, mem, mods, sounddb  # noqa: E402

OK = [0]
BAD = [0]


def chk(name, cond, detail=''):
    if cond:
        OK[0] += 1
        print('  [OK]   %s %s' % (name, detail))
    else:
        BAD[0] += 1
        print('  [FAIL] %s %s' % (name, detail))


def main():
    proc = mem.Proc(readonly=True)
    st = collect.Studio(readonly=True)
    t = st.tables
    db = st.db
    print('pid=%d  A 表 %d 行' % (proc.pid, t.a_rows))

    # 1) 语音包编号必须映射到槽位行，而不是 int(编号) 那一行
    pack_row = st.row_of_number('016')
    chk('016 能找到语音包槽位行', pack_row is not None, '-> %s' % pack_row)
    if pack_row is not None:
        a0 = t.row('A', pack_row)[0]
        f = db.file_of(a0) or ''
        chk('槽位行确实是 016 的语音', '_016_' in f, f)
        chk('槽位行 != int(016)', pack_row != 16, '行 %d' % pack_row)
        chk('source_row(016) 命中槽位行', st.source_row('016') == pack_row)

    # 2) 内置编号仍按「行号 = 编号」回退
    for num in ('289', '660', '098'):
        r = st.source_row(num)
        chk('内置编号 %s 回退正常' % num, r == int(num), '-> %s' % r)

    # 3) 缓存：重复调用结果一致，refresh 后仍一致
    chk('row_of_number 缓存稳定', st.row_of_number('016') == pack_row)
    st.refresh()
    chk('refresh 后仍能找到', st.row_of_number('016') == pack_row)

    # 4) 内置编号行不能被当成语音包槽位；「改回本行编号」要有稳定基线
    chk('403 不是语音包槽位', st.row_of_number('403') is None)
    chk('source_row(403) 按行号回退', st.source_row('403') == 403)
    chk('993 不再被误映射到司马懿行', st.source_row('993') == 993,
        '-> %s' % st.source_row('993'))
    b = st.baseline_rows('403')
    chk('403 有出厂基线', b is not None and bool(b.get('A')))
    if b and b['A']:
        chk('基线 A[0] 是原版折回结果',
            db.file_of(b['A'][0]) == 'S_OR_01_993_01.g1l',
            db.file_of(b['A'][0]) or '')
        chk('基线 SP 是 10 类型 x 5 格',
            len(b['SP']) == 10 and all(len(v) == 5 for v in b['SP']))
        chk('基线 SP 首格含 403 专属战法',
            any(db.file_of(v[0]) == 'B_SP_403_01.g1l'
                for v in b['SP'] if v and v[0] > 0))

    # 5) 现场：改动记录与内存一致（守护重放不会把这一行冲掉）
    m = mods.Mods()
    cells = {k: v for k, v in m.cells.items()
             if (k.split(':')[1] if k.startswith(('A:', 'B:', 'C:')) else k.split(':')[2]) == '403'}
    if cells:
        bad = []
        for k, gid in cells.items():
            p = k.split(':')
            if p[0] == 'SP':
                cur = t.sp_row(int(p[1]), 403)[int(p[3])]
            else:
                cur = t.row(p[0], 403)[int(p[2])]
            if cur != gid:
                bad.append((k, gid, cur))
        chk('403 行配置与内存一致', not bad, '%d 格，不符 %d' % (len(cells), len(bad)))
    else:
        print('  [SKIP] 403 行无逐格改动记录（当前为出厂基线）')
        g = next((x for x in st.generals if x.row == 403), None)
        if g:
            chk('403 行已回到原版基线', st.number_of(g) == '993',
                '-> %s' % st.number_of(g))

    print('\n通过 %d / 失败 %d' % (OK[0], BAD[0]))
    return 1 if BAD[0] else 0


if __name__ == '__main__':
    sys.exit(main())
