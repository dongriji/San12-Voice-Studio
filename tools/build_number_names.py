# -*- coding: utf-8 -*-
"""从 D:\\文件信息表.xlsx 提取「编号 -> 中文名」，生成 data/number_names.json。

Excel 的结构（人工整理过，很干净）：
    Battle   : 完整路径 | 武将 | 声音 | 用途 | 原文 | 翻译
    Strategy : 完整路径 | 武将 | 用途 | 原文 | 翻译

「武将」这一列对通用声型写的是声型名（984 年轻男 / 997 妖艳女），
对名将写的是武将名（098 关羽 / 118 甘宁）。这两类都正是界面要显示的中文名。

用法
----
    python -m tools.build_number_names            # 默认读 D:\\文件信息表.xlsx
    python -m tools.build_number_names --xlsx 路径
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import config, hanzi, number

DEFAULT_XLSX = r'D:\文件信息表.xlsx'
NAME_RE = re.compile(r'^(.+?)_(\d+)_(\d+)$')
EVENT_RE = re.compile(r'^EV\d', re.I)


def extract(path):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True)
    hits = {}          # 编号原文 -> Counter(名字)
    order = {}         # 编号 -> 首次出现顺序
    seq = 0
    for sheet in ('Battle', 'Strategy'):
        if sheet not in wb.sheetnames:
            continue
        ws = wb[sheet]
        for r in ws.iter_rows(min_row=2, values_only=True):
            full = str(r[0] or '').strip()
            who = hanzi.to_simplified(str(r[1] or '').strip())
            if not full or not who:
                continue
            if EVENT_RE.match(full):
                continue
            m = NAME_RE.match(full)
            if not m:
                continue
            num = m.group(2)
            hits.setdefault(num, {})
            hits[num][who] = hits[num].get(who, 0) + 1
            if num not in order:
                order[num] = seq
                seq += 1
    out = {}
    conflict = {}
    for num, cnt in hits.items():
        best = max(cnt.items(), key=lambda kv: (kv[1], -len(kv[0])))
        out[num] = best[0]
        if len(cnt) > 1:
            conflict[num] = dict(cnt)
    return out, conflict, order


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--xlsx', default=DEFAULT_XLSX)
    ap.add_argument('--out', default=os.path.join(config.DATA_DIR, 'number_names.json'))
    a = ap.parse_args()
    if not os.path.exists(a.xlsx):
        print('找不到 %s' % a.xlsx)
        return 1
    table, conflict, order = extract(a.xlsx)
    # 按数值排序，方便人工核对
    items = sorted(table.items(), key=lambda kv: number.to_int(kv[0], 99999))
    print('提取到 %d 个编号' % len(items))
    print()
    for num, name in items:
        mark = '  << 多名冲突 %s' % conflict[num] if num in conflict else ''
        print('  %-4s %s%s' % (num, name, mark))
    os.makedirs(os.path.dirname(os.path.abspath(a.out)) or '.', exist_ok=True)
    json.dump({'note': '编号 -> 中文名，来自 D:\\文件信息表.xlsx 的「武将」列；'
                       '通用声型写作声型名（984 年轻男），名将写作武将名（098 关羽）',
               'names': {k: v for k, v in items}},
              open(a.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print()
    print('已写 %s' % a.out)
    if conflict:
        print('注意：%d 个编号在表里有多个名字，取了出现次数最多的，见上面标记。' % len(conflict))
    return 0


if __name__ == '__main__':
    sys.exit(main())
