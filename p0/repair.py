# -*- coding: utf-8 -*-
"""P0：数据完整性检查 / 按行还原。

    python -m p0.repair                 # 只检查，不改
    python -m p0.repair --fix 18        # 把指定行还原成原版（A/B/C/技能）
    python -m p0.repair --fix 18 --dry  # 演练，不写内存

为什么需要它：某位名将的「编号」可能正好等于另一位名将的「声型」
（本作里 袁绍编号 18 / 孙坚声型 18 就是这样）。改配置时两边会互相覆盖，
结果是人话说错了但不崩游戏，只有逐行比对才能发现。
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import collect, defaults as D, repair as R


def show(st, snap):
    d = R.diff(st, snap)
    if not d:
        print('全部行与原版一致 ✅')
        return 0
    print('发现 %d 处与原版不同：\n' % len(d))
    by_row = {}
    for tag, row, n, cols in d:
        by_row.setdefault(row, []).append((tag, n, cols))
    for row in sorted(by_row):
        names = []
        for g in st.named():
            if g.row == row:
                names.append(g.name)
        who = '、'.join(names[:4]) or '（无武将使用）'
        print('  行 %-3d  %s' % (row, who))
        for tag, n, cols in by_row[row]:
            print('      %-3s 差异 %-3d  %s' % (tag, n, R.describe(st, tag, row, cols)))
    later = [r for r in by_row if r in R.custom_rows()]
    if later:
        print('\n  行 %s 是自定义武将/自建语音，属于正常差异。'
              % '、'.join(str(x) for x in sorted(later)))
    return len(d)


def fix(st, snap, rows, dry=False):
    ok = 0
    for row in rows:
        for tag in ('A', 'B', 'C', 'SP'):
            if dry:
                print('  [演练] 行 %d 表 %s 还原为原版' % (row, tag))
                continue
            if R.restore(st, snap, tag, row):
                print('  行 %d 表 %-3s 已还原' % (row, tag))
                ok += 1
            else:
                print('  行 %d 表 %-3s 还原失败' % (row, tag))
    return ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--fix', nargs='*', type=int, help='要还原的行号')
    ap.add_argument('--dry', action='store_true')
    a = ap.parse_args()

    readonly = not (a.fix and not a.dry)
    st = collect.Studio(readonly=readonly)
    snap = D.load()
    if snap is None:
        snap = D.capture(st.proc, st.tables)
        print('已生成原版快照 %s' % D.SNAP_FILE)

    if a.fix:
        threads = st.proc.suspend_all()
        try:
            fix(st, snap, a.fix, a.dry)
        finally:
            st.proc.resume_all(threads)
        print()
        show(st, snap)
    else:
        show(st, snap)
    return 0


if __name__ == '__main__':
    sys.exit(main())
