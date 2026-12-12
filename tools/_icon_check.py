# -*- coding: utf-8 -*-
"""验证窗口真的拿到了多尺寸图标。

不看截图，直接问 Windows：这个窗口当前挂着的小/大图标句柄是多少，
再用 GetIconInfo 取回每张位图的像素尺寸，确认 16 和 32/48 都到位。
"""
import ctypes
import os
import sys
import tkinter as tk

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from ui.app import apply_icon  # noqa: E402

u = ctypes.windll.user32
g = ctypes.windll.gdi32
u.SendMessageW.restype = ctypes.c_void_p
u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
u.GetClassLongPtrW.restype = ctypes.c_void_p
u.GetClassLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
u.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
g.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
g.DeleteObject.argtypes = [ctypes.c_void_p]

WM_GETICON = 0x007F
ICON_SMALL, ICON_BIG, ICON_SMALL2 = 0, 1, 2
GCLP_HICON, GCLP_HICONSM = -14, -34


class ICONINFO(ctypes.Structure):
    _fields_ = [('fIcon', ctypes.c_int), ('xHotspot', ctypes.c_uint),
                ('yHotspot', ctypes.c_uint), ('hbmMask', ctypes.c_void_p),
                ('hbmColor', ctypes.c_void_p)]


class BITMAP(ctypes.Structure):
    _fields_ = [('bmType', ctypes.c_long), ('bmWidth', ctypes.c_long),
                ('bmHeight', ctypes.c_long), ('bmWidthBytes', ctypes.c_long),
                ('bmPlanes', ctypes.c_ushort), ('bmBitsPixel', ctypes.c_ushort),
                ('bmBits', ctypes.c_void_p)]


def size_of(hicon):
    if not hicon:
        return None
    ii = ICONINFO()
    if not u.GetIconInfo(hicon, ctypes.byref(ii)):
        return None
    bm = BITMAP()
    g.GetObjectW(ii.hbmColor or ii.hbmMask, ctypes.sizeof(bm), ctypes.byref(bm))
    if ii.hbmColor:
        g.DeleteObject(ii.hbmColor)
    if ii.hbmMask:
        g.DeleteObject(ii.hbmMask)
    return bm.bmWidth, bm.bmHeight


root = tk.Tk()
root.title('图标自检')
root.geometry('320x120')
ok = apply_icon(root)
root.update()
hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
print('apply_icon ->', ok, ' hwnd', hex(hwnd))

for name, which, api in (
    ('WM_GETICON ICON_SMALL ', ICON_SMALL, 'msg'),
    ('WM_GETICON ICON_BIG   ', ICON_BIG, 'msg'),
    ('WM_GETICON ICON_SMALL2', ICON_SMALL2, 'msg'),
    ('GCLP_HICON            ', GCLP_HICON, 'cls'),
    ('GCLP_HICONSM          ', GCLP_HICONSM, 'cls'),
):
    if api == 'msg':
        h = u.SendMessageW(hwnd, WM_GETICON, which, 0)
    else:
        h = u.GetClassLongPtrW(hwnd, which)
    print('%s -> %s  size=%s' % (name, hex(h) if h else '0', size_of(h)))

root.after(200, root.destroy)
root.mainloop()
