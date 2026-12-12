# -*- coding: utf-8 -*-
"""文件编号（语音编号）的统一处理。

为什么单独一个模块
------------------
编号在游戏目录里**位数不统一**，这不是笔误，是原版就这样：

    关羽  098    B_BAKU_098_01.g1l
    袁绍  018    B_DETH_18_01.g1l      ← 只有 2 位，没有 018
    甘宁  118    B_OK_118_01.g1l
    通用  984    B_OK_984_01.g1l

所以两种做法都是错的：

    编号 = int(text)        098 -> 98，显示少一个零；与「声型 18」之类混成一个数
    文件名 = '%03d' % 编号   18  -> '018'，磁盘上根本没有这个文件，匹配必失败

本模块的规则（全项目唯一入口）：

    · 编号一律当**字符串**保存，且保存「文件里原本的写法」
    · 需要判等时，用 to_int() 比数值
    · 需要拼文件名时，用磁盘上查到的原始写法；查不到才退化成 3 位补零
    · 显示时用原样文本（关羽显示 098，袁绍显示 18，与目录一致）

绝对不要在自己代码里写 int(编号) 或 '%03d' % 编号。
"""
import re

NUM_RE = re.compile(r'^(\d+)$')


def is_number(text):
    return bool(text) and bool(NUM_RE.match(text))


def to_int(text, default=-1):
    """'098' -> 98，'18' -> 18。非数字返回 default。"""
    if isinstance(text, int):
        return text
    if not is_number(text):
        return default
    return int(text)


def to_text(value):
    """把外部输入（int 或 str）规整成字符串，保留原有前导零。

    注意：int 进来时没有位数信息，只能补到 3 位（这是最保守的选择，
    仅用于用户手输的场景；从磁盘读到的一律用原文）。
    """
    if isinstance(value, str):
        s = value.strip()
        if is_number(s):
            return s
        return s
    if isinstance(value, int):
        return '%03d' % value if value >= 0 else str(value)
    return str(value)


def pad3(text):
    """统一成 3 位，仅用于「展示对齐」或「用户输入校验」，不要拿去拼文件名。"""
    n = to_int(text)
    return '%03d' % n if n >= 0 else str(text)


def equal(a, b):
    """按数值比较编号，'098' == '98' == 98 都算相同。任一侧非数字则按文本比。"""
    ia, ib = to_int(a), to_int(b)
    if ia >= 0 and ib >= 0:
        return ia == ib
    return str(a) == str(b)


def sort_key(text):
    """列表排序用：数字编号按数值排，其余按文本。"""
    n = to_int(text)
    return (0, n, '') if n >= 0 else (1, 0, str(text))
