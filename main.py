# -*- coding: utf-8 -*-
"""三国志12 语音工作室 —— 程序入口。

直接运行：
    python main.py
或双击同目录的「启动语音工作室.bat」（会自动找带 tkinter 的 Python）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _dpi_aware():
    """高分屏下不让 Windows 把窗口拉伸成糊的。"""
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _app_id():
    """给任务栏一个独立身份，否则图标会是 pythonw.exe 的。

    必须在建窗口之前设置，设晚了任务栏已经按 python 归组了。
    """
    try:
        import ctypes
        from core import config
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(config.APP_ID)
    except Exception:
        pass


def main():
    _dpi_aware()
    try:
        import tkinter  # noqa: F401
    except ImportError:
        from core import crashlog
        msg = ('当前 Python 缺少 tkinter，界面无法启动。\n\n'
               '请运行同目录的「启动语音工作室.bat」，它会自动查找系统里带 tkinter 的 Python。')
        print(msg)
        crashlog.log(msg)
        crashlog.alert('缺少 tkinter', msg)
        return 2
    _app_id()
    try:
        from ui.app import App
        app = App()
        app.mainloop()
    except Exception:
        # pythonw 下没有控制台，异常必须自己记下来再弹出来，
        # 否则用户看到的就是"双击没反应"。
        from core import crashlog
        crashlog.handle('语音工作室启动失败',
                        '请提供 data\\crash.log 的内容，以便定位问题。')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
