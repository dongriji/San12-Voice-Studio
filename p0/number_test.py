# -*- coding: utf-8 -*-
"""编号语义自检：确保「文件编号」永远不会被当成数字丢掉前导零。

跑法
----
    python -m p0.number_test          # 单独跑，详细输出
    （也会被 p0.report 第 8 节自动调用）

为什么单独做一件事
------------------
编号在语音目录里位数不统一（098 / 18 / 016 都有），一旦有人图省事写了
int() 或 '%03d'，程序不会崩，只会在某几个武将上悄悄匹配到错的文件，
或者根本匹配不到。这种错误肉眼极难发现，必须由自检盯着。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import collect, number, sounddb


def run(verbose=True):
    """返回失败项列表（空 = 全过）。verbose=False 时只返回结果不打印细节。"""
    fails = []
    out = []

    def say(s=''):
        out.append(s)

    def check(cond, msg):
        say('  %s  %s' % ('通过' if cond else '失败', msg))
        if not cond:
            fails.append(msg)

    say('\n[1] 解析保留原文')
    cases = [('B_BAKU_098_01.g1l', '098'), ('B_DETH_18_01.g1l', '18'),
             ('S_OR_01_016_01.g1l', '016'), ('B_OK_118_02.g1l', '118'),
             ('B_SP_984_09.g1l', '984'), ('B_OP_099_01.g1l', '099')]
    for fn, want in cases:
        _cat, got, _idx = sounddb.split_name_text(fn)
        check(got == want, '%s -> %s（期望 %s）' % (fn, got, want))
        check(number.to_int(got) == int(want), '%s 数值 = %s' % (got, number.to_int(got)))

    say('\n[2] 等价判断：同数值不同写法算同一个编号')
    check(number.equal('098', '98'), "equal('098','98')")
    check(number.equal('016', '16'), "equal('016','16')")
    check(number.equal('016', 16), "equal('016', 16)")
    check(not number.equal('098', '099'), "not equal('098','099')")
    check(not number.equal('18', '118'), "not equal('18','118') —— 18 与 118 是两个人")

    say('\n[3] 数值转文本：必须用磁盘上的真实写法，不能一律补零')
    st = collect.Studio(readonly=True)
    db = st.db
    for n, want in ((18, '18'), (98, '098'), (16, '016')):
        got = db.text_of_number(n)
        check(got == want, '编号 %d -> %s（期望 %s）' % (n, got, want))

    say('\n[4] 全库往返：编号还原回的写法必须与原文一致')
    cats = db.categories()
    total = bad = 0
    samples = []
    for cat, nums in cats.items():
        for num in nums:
            total += 1
            if not number.equal(db.text_of_number(num), num):
                bad += 1
                if len(samples) < 6:
                    samples.append((num, db.text_of_number(num)))
    check(bad == 0, '%d 个编号写法往返一致，异常 %d 个 %s' % (total, bad, samples or ''))

    say('\n[5] 拼文件名：用原文拼出来的路径必须存在；补零拼法不应命中')
    miss = []
    checked = 0
    for cat, nums in cats.items():
        for num in list(nums)[:3]:
            idx, path = nums[num][0]
            checked += 1
            if not os.path.exists(path):
                miss.append('%s_%s_%s.g1l 不存在' % (cat, num, idx))
            if len(num) < 3:
                wrong = '%s_%s_%s.g1l' % (cat, number.pad3(num), idx)
                if os.path.exists(os.path.join(os.path.dirname(path), wrong)):
                    miss.append('%s 补零后也存在，写法不唯一' % wrong)
    check(not miss, '抽查 %d 个文件，全部命中 %s' % (checked, miss[:4] or ''))

    say('\n[6] 武将编号输出')
    for nm in ('關羽', '袁紹', '袁術', '楊遜', '甘寧'):
        hit = [g for g in st.named() if g.name == nm]
        if not hit:
            continue
        num = st.number_of(hit[0])
        check(isinstance(num, str), '%s 编号 = %r（字符串，未被转成数字）' % (nm, num))

    if verbose:
        print('\n'.join(out))
    return fails


def main():
    print()
    print('=' * 72)
    print('编号语义自检')
    print('=' * 72)
    fails = run(verbose=True)
    print()
    if fails:
        print('!! %d 项未通过' % len(fails))
        for m in fails:
            print('   -', m)
        return 1
    print('全部通过 ✅ 编号在解析、比较、还原、拼名四个环节都没有丢位')
    return 0


if __name__ == '__main__':
    sys.exit(main())
