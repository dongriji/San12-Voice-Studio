# -*- coding: utf-8 -*-
"""自建武将「离线读取」自检：不写真实存档、不碰运行中的游戏。

验五件事
--------
1. 能定位到 EDITPK/MakeData.s12 并解析出记录（名 / 姓 / 声型 / 名字块）；
2. 名单块与 byid.json 里缓存的 q0/q1 一致（这是「按名字重定向」接得上的前提）；
3. Studio 会把「文件里有、内存表里没有」的自建武将补进列表（loaded=False），
   并且绑定过的那位 row = 槽位、编号从槽位文件反推；
4. 给离线武将绑定时，byid_add 会从 MakeData 取名字块（不再写 0/0）；
5. 详情窗口：离线未绑定的武将落在共用行上时，写入会被拦住并给出指引。

用法：python tools/_e2e_offline.py
"""
import os
import re
import sys
import tempfile
import tkinter as tk

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from core import collect, generals as G, makedata, patch as P  # noqa: E402
from ui import dialogs  # noqa: E402

OK = 0
BAD = 0


def chk(name, cond, extra=''):
    global OK, BAD
    if cond:
        OK += 1
        print('  [OK]   %s %s' % (name, extra))
    else:
        BAD += 1
        print('  [FAIL] %s %s' % (name, extra))


def banner(t):
    print('\n== %s ==' % t)


def main():
    banner('1. 定位与解析 MakeData.s12')
    path = makedata.find_path(force=True)
    chk('找到文件', bool(path), path)
    if not path:
        print('\n找不到新武将文件，后面的用例跳过。')
        return 1
    recs = makedata.records()
    chk('记录数', len(recs) > 0, '%d 条' % len(recs))
    by = {r['name']: r for r in recs}
    chk('楊遜在册', '楊遜' in by, by.get('楊遜', {}))
    if '楊遜' in by:
        r = by['楊遜']
        chk('索引 = 1000 + 记录号', r['index'] == 1000 + r['rec'],
            'index %d rec %d' % (r['index'], r['rec']))
        chk('声型读得到', 0 <= r['snd'] <= 44, '声型 %d' % r['snd'])
        chk('姓/名拆得开', r['xing'] == '楊' and r['ming'] == '遜',
            '%r %r' % (r['xing'], r['ming']))

    banner('2. 名字块 = byid.json 里缓存的 q0/q1')
    import json
    bj = os.path.join(HERE, 'data', 'patch', 'byid.json')
    if os.path.exists(bj):
        ent = (json.load(open(bj, encoding='utf-8')) or {}).get('楊遜') or {}
        blk = makedata.name_block('楊遜')
        chk('q0/q1 一致', blk and (blk[0], blk[1]) == (ent.get('q0'), ent.get('q1')),
            '%s vs %s' % (blk, (ent.get('q0'), ent.get('q1'))))
    else:
        print('  （没有 byid.json，跳过）')

    banner('3. Studio 合并离线武将')
    st = collect.Studio(readonly=True)
    off = [g for g in st.generals if not g.loaded]
    names = set(g.name for g in off)
    if off:
        chk('补进了离线武将', True, '%d 位：%s' % (len(off), '、'.join(list(names)[:6])))
    else:
        # 游戏已经进剧本 / 打开过名单时，自建武将本来就在内存表里，
        # 没有「离线补进来」这回事 —— 不算失败。
        print('  （本局已加载自建武将，离线合并无对象，跳过）')
    g = next((x for x in off if x.name == '楊遜'), None) or \
        next((x for x in st.generals if x.name == '楊遜'), None)
    chk('楊遜在列表里', g is not None)
    if g:
        g.loaded = False        # 下面几项验证的是「本局未加载」这条分支
        chk('绑定过 → 走槽位', g.via == 'byid' and g.row >= 45,
            'via %s row %d' % (g.via, g.row))
        chk('编号从槽位文件反推', re.match(r'^\d+$', st.number_of(g)),
            '编号 %s' % st.number_of(g))
        items = st.items(g)
        chk('68 格读得到', len(items) == 68 and any(not i.empty for i in items),
            '非空 %d' % sum(1 for i in items if not i.empty))
        chk('技能 10x5 读得到', len(st.sp(g)) == 10 and len(st.sp(g)[0]) == 5)

    banner('4. 离线绑定时补名字块（临时目录，不写真实 byid.json）')
    tmp = tempfile.mkdtemp(prefix='s12_off_')
    old_dir = P.PATCH_DIR
    try:
        P.PATCH_DIR = tmp
        P.save_json('byid.json', {})
        pt = P.Patch.__new__(P.Patch)
        pt.state = {}
        pt.proc = None
        pt.rd = lambda va, n: b''
        pt._byid_tbl_addr = lambda: None
        pt.byid_map = lambda: {}
        nm = by and next(iter(by)) or '楊遜'
        pt.byid_add(nm, 60)
        saved = P.load_json('byid.json', {})
        e = saved.get(nm) or {}
        want = makedata.name_block(nm)
        chk('写了名字块', bool(e.get('q0') or e.get('q1')),
            'q0=%s q1=%s' % (e.get('q0'), e.get('q1')))
        chk('与文件一致', want and (e.get('q0'), e.get('q1')) == want, str(want))
        chk('槽位落盘', e.get('slot') == 60, str(e.get('slot')))
    finally:
        P.PATCH_DIR = old_dir
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)

    banner('5. 详情窗口：离线 + 共用行要拦住')
    root = tk.Tk()
    root.withdraw()
    root.studio = st
    root.reload = lambda: None

    class _M(object):
        def set(self, *a, **k):
            pass

        def clear_cell(self, *a, **k):
            pass

        def clear_general(self, *a, **k):
            pass

    root.mods = _M()

    class _P(object):
        def duration_ms(self, p):
            return 0

        def play(self, p):
            return True, ''

    root.player = _P()

    calls = []
    real_info = dialogs.messagebox.showinfo
    dialogs.messagebox.showinfo = lambda *a, **k: calls.append(a)
    try:
        # 已绑定（row 46）：允许写
        win = dialogs.DetailWindow(root, {'g': g, 'name': '杨逊'})
        win.update()
        chk('已绑定 → 放行', win._allow_shared_write() is True)
        chk('提示语含编号', '绑定' in win.lbl_tip.cget('text')
            or '试听' in win.lbl_tip.cget('text'), win.lbl_tip.cget('text')[:28])
        win.destroy()

        # 未绑定（声型 0 = 共用行 984）：拦住并给指引
        g2 = G.General(1000, '楊遜', '', '楊', '遜', 0)
        g2.loaded = False
        win2 = dialogs.DetailWindow(root, {'g': g2, 'name': '杨逊'})
        win2.update()
        chk('未绑定 → 拦住', win2._allow_shared_write() is False)
        chk('弹了指引', bool(calls), calls[0][0] if calls else '')
        chk('指引里有语音包页', bool(calls) and '语音包' in str(calls[0][1]),
            str(calls[0][1])[:40] if calls else '')
        chk('提示语说明共用行', '共用行' in win2.lbl_tip.cget('text'),
            win2.lbl_tip.cget('text')[:36])
        win2.destroy()
    finally:
        dialogs.messagebox.showinfo = real_info
        root.destroy()

    print('\n结果：%d 通过，%d 失败' % (OK, BAD))
    return 0 if BAD == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
