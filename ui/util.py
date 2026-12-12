# -*- coding: utf-8 -*-
"""界面小工具：按真实字体量出列宽。

为什么需要
----------
固定像素列宽在中文界面里很别扭：内置名最长 3 字（诸葛亮），玩家自定义名称
可以到 5 字，再拼上「（016）」这样的编号后缀，184 px 就未必够，末字会被截成
「…」。与其把每一列都拍宽（会把窗口撑得很难看），不如按内容的实际像素宽度
取「最小宽度」与「实测需要」的较大者 —— 名字长一点，列自己会长。
"""
import tkinter as tk
import tkinter.font as tkfont


def need_width(texts, font, padding=26):
    """一批文本在给定字体下需要的像素宽度（含左右留白）。"""
    try:
        f = tkfont.Font(root=None, font=font)
    except Exception:
        f = tkfont.nametofont('TkDefaultFont')
    return max([f.measure(str(t or '')) for t in texts] + [0]) + padding


def fit_column(tv, col, texts, min_width, font, padding=26):
    """把 Treeview 的某一列调到能放下所有文本的宽度，不小于 min_width。"""
    w = max(int(min_width), need_width(texts, font, padding))
    try:
        tv.column(col, width=w, minwidth=int(min_width))
    except tk.TclError:
        pass
    return w
