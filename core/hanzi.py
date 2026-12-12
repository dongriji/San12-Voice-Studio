# -*- coding: utf-8 -*-
"""繁体 -> 简体显示（只在界面上用，存档/写回一律保留繁体原版）。

为什么不能直接用系统 API
------------------------
Windows 的 `LCMapStringEx(..., LCMAP_SIMPLIFIED_CHINESE, ...)` 对 696 个武将名
准确率很高（约 97%），但它按**通用简化规则**处理，会误伤人名专用字：

    張郃  -> 张合      「郃」是人名用字，不简化
    鍾會  -> 锺会      通用写法是「钟会」
    劉勳  -> 刘勳      「勳」没被转换
    費褘  -> 费褘      「褘」没被转换（应为「费祎」）
    毌丘儉 -> 毋丘俭   复姓「毌丘」（guàn）被错当成「毋」

所以策略是：**系统 API 打底 + 逐名修正表覆盖**。
修正表只收录实测出错的条目，每条都注明原因，不做泛化的字级替换
（字级替换会波及将来新增的武将，而人名是有限集合，按名字修最安全）。

繁体原文不做任何改动 —— 写回游戏、导出原始数据时用的始终是繁体。
"""
import ctypes
from ctypes import wintypes

LCMAP_SIMPLIFIED_CHINESE = 0x02000000

# 实测有误的条目：繁体全名 -> 正确简体
# 只收录「系统转换结果不对」的名字，格式 (正确结果, 原因)
NAME_FIX = {
    '張郃': ('张郃', '「郃」为人名用字，不简化'),
    '鍾會': ('钟会', '「鍾」通用简化作「钟」，系统误作「锺」'),
    '鍾繇': ('钟繇', '同上'),
    '鍾離牧': ('钟离牧', '同上'),
    '劉勳': ('刘勋', '「勳」系统未转换'),
    '張勳': ('张勋', '同上'),
    '張闓': ('张闿', '「闓」系统未转换'),
    '雍闓': ('雍闿', '同上'),
    '費褘': ('费祎', '「褘」系统未转换，通用写法为「祎」'),
    '金禕': ('金祎', '「禕」系统未转换'),
    '毌丘儉': ('毌丘俭', '复姓「毌丘」(guàn)，非「毋」'),
    '王淩': ('王凌', '「淩」系统未转换'),
}

_api = None
_cache = {}


def _load_api():
    global _api
    if _api is not None:
        return _api
    try:
        k = ctypes.WinDLL('kernel32', use_last_error=True)
        k.LCMapStringEx.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                    wintypes.LPCWSTR, ctypes.c_int,
                                    wintypes.LPWSTR, ctypes.c_int,
                                    ctypes.c_void_p, ctypes.c_void_p,
                                    ctypes.c_ssize_t]
        k.LCMapStringEx.restype = ctypes.c_int
        _api = k
    except Exception:
        _api = False
    return _api


def _api_simplify(text):
    k = _load_api()
    if not k:
        return text
    buf = ctypes.create_unicode_buffer(len(text) * 2 + 8)
    n = k.LCMapStringEx('zh-CN', LCMAP_SIMPLIFIED_CHINESE, text, len(text),
                        buf, len(buf), None, None, 0)
    return buf.value if n else text


def to_simplified(text):
    """繁体 -> 简体。名词表命中优先，其次系统 API。结果缓存。"""
    if not text:
        return ''
    hit = _cache.get(text)
    if hit is not None:
        return hit
    fix = NAME_FIX.get(text)
    out = fix[0] if fix else _api_simplify(text)
    _cache[text] = out
    return out


def is_fixed(text):
    """这个繁体名是否在修正表里（导出/自检用）。"""
    return text in NAME_FIX


def fix_reasons():
    """修正表全量，供自检与界面提示。"""
    return {k: v for k, v in NAME_FIX.items()}


def search_key(text):
    """搜索用的归一化：简体 + 去空白。用户输简体或繁体都能命中。"""
    return to_simplified(text).replace(' ', '').lower()
