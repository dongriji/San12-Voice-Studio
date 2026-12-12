# -*- coding: utf-8 -*-
"""崩溃兜底：把异常写进 data/crash.log，并弹一个系统消息框。

为什么需要这个
--------------
启动器用的是 pythonw.exe，它**没有控制台**，sys.stderr 也接不到任何东西。
程序在导入模块、建窗口、读表任何一个环节抛异常，进程直接消失，
用户看到的就是"双击没反应"——没有任何线索。

所以这里做两件事：
  1. 异常写文件（带时间戳、完整 traceback），事后能查
  2. 弹 MessageBoxW（纯 Win32，不依赖控制台），当场能看到

同一个错误只弹一次：Tk 的回调异常可能每秒触发几十次，
不设上限会弹到没法操作。
"""
import datetime
import os
import traceback

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.join(HERE, 'data', 'crash.log')

_alerted = set()


def log(text=None):
    """把当前异常（或传入的文本）追加到 crash.log，返回写进去的内容。"""
    if text is None:
        text = traceback.format_exc()
    stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    block = '===== %s =====\n%s\n' % (stamp, text)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, 'a', encoding='utf-8') as f:
            f.write(block)
    except Exception:
        pass
    return block


def alert(title, text):
    """弹系统消息框。没有控制台也能弹，不依赖 tkinter 是否还活着。"""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
    except Exception:
        pass


def alert_once(key, title, text):
    """同一个 key 只弹一次。Tk 回调异常可能每秒几十次，不限流会弹到没法用。"""
    if key in _alerted:
        return False
    _alerted.add(key)
    alert(title, text)
    return True


def handle(title='语音工作室出错了', hint=''):
    """记录 + 提示，同一处错误只提示一次。返回 traceback 文本。"""
    tb = traceback.format_exc()
    log(tb)
    lines = tb.strip().splitlines()
    key = lines[-1] if lines else title
    brief = '\n'.join(lines[-6:]) if len(lines) > 6 else tb
    msg = (
        '程序遇到错误，已经继续运行（如果是启动阶段则已退出）。\n\n'
        '%s\n\n'
        '完整信息记录在：\n%s\n'
        '%s'
    ) % (brief[-800:], LOG, ('\n' + hint) if hint else '')
    alert_once(key, title, msg)
    return tb
