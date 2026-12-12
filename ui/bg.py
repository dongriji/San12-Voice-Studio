# -*- coding: utf-8 -*-
"""把耗时的活儿挪到后台线程，主线程只负责画界面。

为什么需要
----------
Tk 的 mainloop 一旦被占住超过 5 秒，Windows 就会给窗口盖上「未响应」的白雾，
标题栏变灰、点一下就只能关程序 —— 用户看到的就是"卡死了"。

原先读一次武将表要在主线程里摸 4.7 万个文件、算 4.7 万个格子，正好撞在这条线上：
启动要 7 秒，点「重放我的配置」要 14 秒（它把整套表格读了两遍）。

现在数据侧的开销已经压到 0.1 秒量级，但装补丁、复制整套语音包这类操作
仍然取决于磁盘和游戏进程的状态，不能保证一定快。所以规矩固定下来：

- 后台线程**只**算数据、读写游戏内存、动文件，绝不碰任何控件；
- 结果通过 queue 交回主线程，由 after 轮询取出后再渲染；
- 同一时刻只挂一个任务，调用方用 _busy 挡住连点。
"""
import queue
import threading
import traceback


class Task(object):
    """一次后台任务。

    work() 在子线程里跑，它的返回值交给 on_done(结果)；
    抛异常则交给 on_error(异常, 格式化后的堆栈)。两个回调都在主线程执行，
    所以可以放心改控件。
    """

    def __init__(self, work, on_done=None, on_error=None, poll=40):
        self.work = work
        self.on_done = on_done
        self.on_error = on_error
        self.poll = poll
        self._q = queue.Queue(maxsize=1)

    def start(self, widget):
        """widget 只用来挂 after 轮询，一般是主窗口或 Toplevel。"""
        threading.Thread(target=self._run, daemon=True).start()
        _after(widget, self.poll, lambda: self._poll(widget))
        return self

    def _run(self):
        try:
            self._q.put(('ok', self.work()))
        except BaseException as e:          # 后台线程抛异常会静默消失，必须自己兜住
            self._q.put(('err', (e, traceback.format_exc())))

    def _poll(self, widget):
        try:
            kind, payload = self._q.get_nowait()
        except queue.Empty:
            _after(widget, self.poll, lambda: self._poll(widget))
            return
        if kind == 'ok':
            if self.on_done:
                self.on_done(payload)
            return
        err, tb = payload
        if self.on_error:
            self.on_error(err, tb)
        else:
            from core import crashlog
            crashlog.log(tb)


def _after(widget, ms, fn):
    """挂一次 after；窗口已经关掉的话安静退出，别抛 TclError。"""
    try:
        widget.after(ms, fn)
        return True
    except Exception:
        return False


class LogPump(object):
    """后台线程往队列写日志，主线程定时抽出来贴到 Text 控件上。

    Text 控件只能在主线程碰，所以 worker 里一律用 log_bg()，
    真正的 insert 由 pump 统一做。
    """

    def __init__(self, widget, write, interval=60):
        self.widget = widget
        self.write = write            # write(msg, tag) —— 在主线程里调
        self.interval = interval
        self.q = queue.Queue()
        self._alive = True

    def log_bg(self, msg, tag=None):
        """线程安全：任何线程都能调，只入队。"""
        self.q.put((msg, tag))

    def start(self):
        self._tick()
        return self

    def stop(self):
        self._alive = False

    def _tick(self):
        if not self._alive:
            return
        try:
            while True:
                msg, tag = self.q.get_nowait()
                self.write(msg, tag)
        except queue.Empty:
            pass
        _after(self.widget, self.interval, self._tick)
