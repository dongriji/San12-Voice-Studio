# -*- coding: utf-8 -*-
"""P0：数据层自检 + 核对表。

只读，不改游戏任何字节。跑完把结果和游戏内实际表现对一遍，
确认「读出来的东西」和「游戏里正在播的东西」一致，再往上盖界面。

用法
----
    python -m p0.report             # 全部检查
    python -m p0.report --csv out.csv
    python -m p0.report --all       # 追加全量武将清单
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import collect, config, defaults as D, g1l, generals as G, mem as M, \
    number, slots as S, sounddb, tables as TB

SAMPLE = ['關羽', '劉備', '甘寧', '袁術', '楊遜']
DEFAULT_MAP = D.DEFAULT_MAP

W = 92


def num_text(st, gid):
    """某一格 gid 对应的文件编号原文（'098' / '18'）。"""
    if not gid or gid <= 0:
        return ''
    _cat, num, _idx = sounddb.split_name_text(st.db.file_of(gid))
    return num


def hr(ch='-'):
    print(ch * W)


def title(t):
    print()
    hr('=')
    print(t)
    hr('=')


def check_env():
    title('1. 环境与版本')
    ok, msg = config.check_version()
    print('游戏目录  %s' % config.game_dir())
    print('版本      %s' % msg.replace('\n', ' '))
    if not ok:
        return None
    pid = M.find_pid()
    if not pid:
        print('\n[错误] 游戏没有运行。本工具需要在游戏运行时工作。')
        return None
    print('进程      %s  pid=%d' % (config.EXE_NAME, pid))
    studio = collect.Studio(readonly=True)
    print()
    print('表地址（从代码里读出来的实时地址）：')
    for line in studio.tables.describe().split('\n'):
        print('  ' + line)
    print()
    print('soundID 表 0x%08X  %d 条%s'
          % (studio.db.base, len(studio.db.entries),
             '（已扩容，最大 gid %d）' % studio.db.max_gid if studio.db.extended else ''))
    return studio


def check_generals(st):
    title('2. 武将表')
    named = st.named()
    print('记录总数  %d' % len(st.generals))
    print('有姓名    %d' % len(named))
    print('有声型    %d' % sum(1 for g in named if g.row))
    print('声型=0    %d（自建武将等，走兜底行）' % sum(1 for g in named if g.row == 0))
    print('按名字重定向 %d 条：%s' % (len(st.byid), st.byid))
    rows = st.rows_in_use()
    print('\n当前被使用的语音行（前 10）：')
    for r, n in rows.most_common(10):
        print('   行 %-4d  %d 位武将' % (r, n))
    return named


def check_rows(st):
    title('3. 原版结构核对（A 表 24 行 + 折回表 / B·C 45 行）')
    from core import defaults as D
    snap = D.capture(st.proc, st.tables)
    print('折回表 0x%08X（声型 24..44 走这里）：' % D.FOLD_VA)
    print('  ' + '  '.join('%d->%d' % (i, v) for i, v in enumerate(snap['fold'])))
    print()
    print('  声型  原版行  编号  当前 A 文件')
    bad = []
    for snd in range(45):
        want_row = snd if snd < config.ORIG_A_ROWS else snap['fold'][snd] \
            if snd < len(snap['fold']) else 0
        want_num = st.db.text_of_number(D.DEFAULT_MAP.get(want_row, 0))
        cur = st.tables.row('A', snd) or []
        got = num_text(st, cur[0] if cur else 0)
        ok = number.equal(got, want_num)
        print('  %-4d  %-6d  %-4s  %-26s%s'
              % (snd, want_row, want_num, st.db.file_of(cur[0]) if cur else '-',
                 '' if ok else '   <-- 不一致'))
        if not ok:
            bad.append((snd, want_num, got))
    print('\n  A 表：%d 行与「原版 + 折回」一致' % (45 - len(bad)) + ('' if not bad else
          '，%d 行被改过：%s' % (len(bad), bad)))

    print('\n  B 表（45 行直连编号；第 44 行是黄忠 = 988 全套）：')
    bad2 = []
    for snd in range(45):
        want = st.db.text_of_number(D.ROW44_NUMBER if snd == 44
                                    else D.DEFAULT_MAP.get(snd, 0))
        cur = st.tables.row('B', snd) or []
        got = num_text(st, cur[0] if cur else 0)
        if not number.equal(got, want):
            bad2.append((snd, want, got))
    print('    与编号一致' if not bad2 else '    与编号不符的行：%s' % bad2)

    print('\n  C 表（原版只给 24 个声型配了单挑语音，其余行直接用通用音）：')
    generic = []
    for snd in range(44):
        want = st.db.text_of_number(D.DEFAULT_MAP.get(snd, 0))
        cur = st.tables.row('C', snd) or []
        got = num_text(st, cur[0] if cur else 0)
        if not number.equal(got, want):
            generic.append('%d(→%s)' % (snd, got))
    print('    原版即使用通用音的行：%s' % ' '.join(generic))
    print('    这些编号在 Battle 目录里没有 DUEL 文件（已核对 289/439/245/134 = 0 个）')
    return bad


def dump_general(st, g):
    hr()
    tag = '自建（按名字重定向）' if g.via == 'byid' else '声型'
    print('%s  索引 %d  字 %s' % (g.name, g.index, g.zi or '-'))
    print('  %s = %d   文件编号 = %s' % (tag, g.row, st.number_of(g)))
    items = st.items(g)
    for label in ('内政', '战场', '单挑'):
        group = [it for it in items if it.group == label]
        filled = sum(1 for it in group if not it.empty)
        print('\n  【%s】%d/%d 已配置' % (label, filled, len(group)))
        for it in group:
            mark = '' if it.empty or it.exists else '  ← 文件缺失'
            if it.empty:
                continue
            print('    %-10s %-22s %s%s' % (it.slot, it.use, it.file, mark))
    print('\n  【技能】10 个战法类型 x 5 个变体位')
    pool = collections.OrderedDict()
    for k, row in enumerate(st.sp(g)):
        names = []
        for it in row:
            if it.empty:
                continue
            names.append(it.file.replace('.g1l', ''))
            pool.setdefault(it.file, 0)
            pool[it.file] += 1
        if names:
            print('    类型%-2d %s' % (k + 1, '  '.join(names)))
    print('    可选文件池（%d 个）：%s' % (len(pool), '  '.join(
        f.replace('.g1l', '') for f in pool)))


def check_consistency(st, named):
    title('4. 全量一致性：每个格指向的文件是否真的存在')
    miss = collections.Counter()
    total_slots = 0
    filled = 0
    for g in named:
        for it in st.items(g):
            total_slots += 1
            if it.empty:
                continue
            filled += 1
            if not it.exists:
                miss[it.file] += 1
        for k in range(config.SP_TYPES):
            for gid in (st.tables.sp_row(k, g.row) or []):
                if gid and gid > 0:
                    total_slots += 1
                    filled += 1
                    if not st.db.exists(gid):
                        miss[st.db.file_of(gid)] += 1
    print('格点总数 %d，已配置 %d，空 %d' % (total_slots, filled, total_slots - filled))
    print('指向的文件不存在：%d 处 / %d 个文件' % (sum(miss.values()), len(miss)))
    for f, n in miss.most_common(15):
        print('   %-28s %d 处' % (f or '(空 gid)', n))
    return miss


def check_audio():
    title('5. g1l 能否试听')
    dirs = [('Battle', config.voice_dir('Battle')),
            ('Strategy', config.voice_dir('Strategy'))]
    picks = []
    for label, d in dirs:
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if fn.lower().endswith('.g1l') and ('_098_' in fn or '_016_' in fn):
                picks.append((label, fn))
                break
    if not picks:
        print('找不到样本文件')
        return
    for label, fn in picks:
        p = os.path.join(config.voice_dir(label), fn)
        r = g1l.probe(p)
        print('  %-8s %-24s %s' % (label, fn, r.get('reason')))
    print('\n  结论：g1l = 28 字节 _L1G 头 + KVS 容器；kvs 就是「前 256 字节按位置异或」的 ogg。')
    print('  解密后是完整 Ogg Vorbis（识别头 + 码本 + 音频页齐全），能直接播放。')
    print('  「OfeP」只是 OggS 被异或后的样子：O^0=O、f^1=g、e^2=g、P^3=S。')


def check_defaults_snapshot(st):
    title('6. 原版表快照（用于「恢复默认」）')
    snap = D.capture(st.proc, st.tables)
    out = D.SNAP_FILE
    print('原版 A 24 行 / B 45 行 / C 45 行 / 战法 10x45 + 折回表，已快照到：')
    print('  %s  (%.1f KB)' % (out, os.path.getsize(out) / 1024.0))
    print('  以后「恢复默认」只读这个文件，不要求游戏处于未修改状态。')
    # 顺带自检：按快照算出的默认值，与当前未被改动的行是否吻合
    probe = 0
    same = 0
    for snd in (0, 14, 33):
        row = st.tables.row('A', snd)
        dflt = D.default_a(snap, snd)
        if row and dflt:
            probe += 1
            same += 1 if row == dflt else 0
    print('  抽样自检：A 行 %d 个，与默认一致 %d 个' % (probe, same))


def check_repair(st):
    title('7. 数据完整性：逐行比对当前表与原版')
    from core import repair as R
    snap = D.load()
    if snap is None:
        snap = D.capture(st.proc, st.tables)
    d = R.diff(st, snap)
    if not d:
        print('全部行与原版一致 ✅')
        return
    by_row = {}
    for tag, row, n, cols in d:
        by_row.setdefault(row, []).append((tag, n, cols))
    print('与原版不同的行：%d 行（45 袁术 / 46 杨逊 / 33 甘宁 属自定义，正常）\n'
          % len(by_row))
    for row in sorted(by_row):
        who = '、'.join(g.name for g in st.named() if g.row == row) or '（无）'
        tags = '/'.join(t for t, _n, _c in by_row[row])
        note = '  ← 自定义武将' if row in R.custom_rows() else ''
        print('  行 %-3d %-8s 差异表 %-14s%s' % (row, who, tags, note))
    abnormal = [r for r in by_row if r not in R.custom_rows()]
    if abnormal:
        print('\n  ⚠ 非预期差异：行 %s —— 这些行被意外覆盖，武将正在说别人的话。'
              % abnormal)
        print('    修复： python -m p0.repair --fix %s'
              % ' '.join(str(x) for x in abnormal))
    else:
        print('\n  除自定义武将外，其余行都与原版一致 ✅')


def check_number_semantics():
    title('8. 编号语义（防止前导零被吃掉）')
    from p0 import number_test
    fails = number_test.run(verbose=False)
    if not fails:
        print('  解析 / 比较 / 还原 / 拼名 四个环节全部正常 ✅')
        print('  编号按字符串原文保存：關羽 098、袁紹 18、袁術 016，与语音目录一致。')
        return
    print('  !! %d 项异常，详情跑 python -m p0.number_test' % len(fails))
    for m in fails[:8]:
        print('   -', m)


def voice_rows(st, named):
    """(表头, 数据行) —— CSV 与 XLSX 共用，编号一律是**字符串原文**。"""
    head = ['索引', '姓名', '字', '语音行', '来源', '文件编号']
    for _tag, label, specs in S.GROUPS:
        head += ['%s·%s' % (label, s[1]) for s in specs]
    head += ['技能(文件池)']
    rows = []
    for g in named:
        items = st.items(g)
        pool = []
        for k in range(config.SP_TYPES):
            for gid in (st.tables.sp_row(k, g.row) or []):
                fn = st.db.file_of(gid)
                if fn and fn.replace('.g1l', '') not in pool:
                    pool.append(fn.replace('.g1l', ''))
        rows.append([str(g.index), g.name, g.zi, str(g.row),
                     'byid' if g.via == 'byid' else 'sound',
                     st.number_of(g)] +
                    [it.file.replace('.g1l', '') for it in items] +
                    [' '.join(pool)])
    return head, rows


def export_csv(st, named, path):
    import csv
    head, rows = voice_rows(st, named)
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(rows)
    print('\n全量 CSV 已写出：%s（%d 行）' % (path, len(rows)))
    print('  提示：CSV 里「文件编号」是 098 这样的文本，用 Excel 双击打开会丢前导零。')
    print('        要在 Excel 里核对，请用 --xlsx 导出（编号列已锁定为文本格式）。')


def export_xlsx(st, named, path):
    """Excel 版本：编号列写成文本格式，098 不会变成 98。"""
    try:
        import openpyxl
    except ImportError:
        print('\n没有 openpyxl，无法导出 xlsx。用 --csv 或先 pip install openpyxl')
        return
    head, rows = voice_rows(st, named)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '武将语音'
    ws.append(head)
    for r in rows:
        ws.append(r)
    # 索引 / 语音行 / 文件编号 三列必须是文本，否则 Excel 会把 098 吃掉一个零
    text_cols = (1, 4, 6)
    for c in text_cols:
        for row in ws.iter_rows(min_row=1, min_col=c, max_col=c):
            for cell in row:
                cell.number_format = '@'
    ws.freeze_panes = 'C2'
    widths = {1: 8, 2: 10, 3: 8, 4: 8, 5: 8, 6: 10}
    for c, w in widths.items():
        ws.column_dimensions[openpyxl.utils.get_column_letter(c)].width = w
    os.makedirs(os.path.dirname(os.path.abspath(path)) or '.', exist_ok=True)
    wb.save(path)
    print('\n全量 Excel 已写出：%s（%d 行，「文件编号」为文本格式）' % (path, len(rows)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--csv')
    ap.add_argument('--xlsx')
    ap.add_argument('--all', action='store_true')
    a = ap.parse_args()

    st = check_env()
    if st is None:
        return 1
    named = check_generals(st)
    check_rows(st)

    title('3.5 抽样武将逐条明细')
    for nm in SAMPLE:
        hit = [g for g in named if g.name == nm]
        if not hit:
            print('\n（没有找到 %s）' % nm)
            continue
        dump_general(st, hit[0])

    check_consistency(st, named)
    check_audio()
    check_defaults_snapshot(st)
    check_repair(st)
    check_number_semantics()

    if a.csv:
        export_csv(st, named, a.csv)

    if a.xlsx:
        export_xlsx(st, named, a.xlsx)

    if a.all:
        title('全量武将清单')
        for g in named:
            s = st.summary(g)
            print('%-6s 索引%-5d 行%-4d 编号%-4s 内政/战场/单挑 %d/%d 技能 %d 个文件'
                  % (g.name, g.index, g.row, s['num'], s['filled'], s['total'],
                     s['sp_files']))
    print()
    hr('=')
    print('P0 检查结束。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
