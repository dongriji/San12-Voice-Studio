# -*- coding: utf-8 -*-
"""抓主窗口（含标题栏）存成 png，用来肉眼确认图标和排版。

只截目标窗口那块矩形，不抓全屏。优先 PrintWindow（只含本窗口内容），
拿回来全是黑的话再退化成从屏幕 DC 拷那一个矩形。
"""
import ctypes
import os
import sys

from PIL import Image

TITLE = sys.argv[1] if len(sys.argv) > 1 else '三国志12 语音工作室'
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'assets', 'window_shot.png')

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)   # 让截图工具本身不吃 DPI 缩放
except Exception:
    pass

u = ctypes.windll.user32
g = ctypes.windll.gdi32
u.FindWindowW.restype = ctypes.c_void_p
u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
u.GetWindowRect.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
u.GetWindowDC.restype = ctypes.c_void_p
u.GetWindowDC.argtypes = [ctypes.c_void_p]
u.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
u.PrintWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
g.CreateCompatibleDC.restype = ctypes.c_void_p
g.CreateCompatibleDC.argtypes = [ctypes.c_void_p]
g.CreateCompatibleBitmap.restype = ctypes.c_void_p
g.CreateCompatibleBitmap.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
g.SelectObject.restype = ctypes.c_void_p
g.SelectObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
g.BitBlt.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                     ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
g.GetDIBits.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
g.DeleteObject.argtypes = [ctypes.c_void_p]
g.DeleteDC.argtypes = [ctypes.c_void_p]


class RECT(ctypes.Structure):
    _fields_ = [('l', ctypes.c_long), ('t', ctypes.c_long),
                ('r', ctypes.c_long), ('b', ctypes.c_long)]


class BIH(ctypes.Structure):
    _fields_ = [('biSize', ctypes.c_uint), ('biWidth', ctypes.c_long),
                ('biHeight', ctypes.c_long), ('biPlanes', ctypes.c_ushort),
                ('biBitCount', ctypes.c_ushort), ('biCompression', ctypes.c_uint),
                ('biSizeImage', ctypes.c_uint), ('biXPelsPerMeter', ctypes.c_long),
                ('biYPelsPerMeter', ctypes.c_long), ('biClrUsed', ctypes.c_uint),
                ('biClrImportant', ctypes.c_uint)]


def grab(hwnd):
    r = RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.r - r.l, r.b - r.t
    src = u.GetWindowDC(hwnd)
    dc = g.CreateCompatibleDC(src)
    bmp = g.CreateCompatibleBitmap(src, w, h)
    old = g.SelectObject(dc, bmp)
    painted = u.PrintWindow(hwnd, dc, 2)          # PW_RENDERFULLCONTENT
    if not painted:
        g.BitBlt(dc, 0, 0, w, h, src, 0, 0, 0x00CC0020)

    bi = BIH()
    bi.biSize = ctypes.sizeof(BIH)
    bi.biWidth = w
    bi.biHeight = -h            # 负数 = 自上而下
    bi.biPlanes = 1
    bi.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(dc, bmp, 0, h, buf, ctypes.byref(bi), 0)

    g.SelectObject(dc, old)
    g.DeleteObject(bmp)
    g.DeleteDC(dc)
    u.ReleaseDC(hwnd, src)
    return Image.frombuffer('RGBA', (w, h), buf, 'raw', 'BGRA', 0, 1).convert('RGB'), (r.l, r.t, w, h)


hwnd = u.FindWindowW(None, TITLE)
if not hwnd:
    # 标题现在尾部带构建时间（「…修改工具   ·   1108-1816」），精确匹配会落空，
    # 退化成前缀匹配。
    hits = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(h, _l):
        n = u.GetWindowTextLengthW(h)
        if n:
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, b, n + 1)
            if b.value.startswith(TITLE):
                hits.append(h)
        return True

    u.EnumWindows(_cb, 0)
    if hits:
        hwnd = hits[0]
if not hwnd:
    print('没找到窗口:', TITLE)
    raise SystemExit(1)
img, rect = grab(hwnd)
img.save(OUT)
print('saved', OUT, img.size, 'rect', rect)
