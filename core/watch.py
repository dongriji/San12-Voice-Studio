# -*- coding: utf-8 -*-
"""读档守护：自动发现「游戏重开」和「读档把声型盖回去」。

问题
----
补丁改的是游戏**内存**，存档里存的却是**原版声型**。每次读档，游戏会把 1300
条武将记录的声型字段按存档内容整片重写，我们的指派就全没了 —— 表现是
「一读档，所有人又变回默认年轻男」。以前只能靠用户自己想起来点一次
「重放我的配置」，而玩三国志的常态恰恰是反复读档。

做法
----
后台线程每 0.8 秒采一次样：只读 33 条记录的 +0xDC / +0xDD 两个字节，
合计 66 字节，比写一行日志还便宜。发现大批声型变回原版就自动重放。

三道防误判
----------
1. 门槛 `PANIC_DRIFT`：至少 3 位名将同时不符才算「被存档覆盖」。
   用户单独动一位武将、或某位武将临时不在表里，都不会触发。
2. 确认 `CONFIRM` 次：读档是异步的，中途整张表会被逐条重写，那一瞬间
   可能只回退了一半。连续两次采样都异常才动手。
3. 熔断 `MAX_REDO`：一轮里最多自动重放 3 次。要是刚重放完又被盖回去
   （说明读档还没结束），就停手等下一轮，绝不无限刷。

为什么「重开游戏」也归它管
--------------------------
新进程的代码段是干净的，补丁一条都没有；`state.json` 里的扩展表地址也是
上一个进程的。所以先把补丁补齐（`install_all(only_missing=True)`，已装则
秒过），再重放配置。这一步等能定位到武将表才做 —— 能定位到就说明游戏
已经进剧本或编辑界面了。

线程规矩
--------
这个类**不碰任何控件**。所有对外通知都走 `events` 队列，由主线程轮询取走。
写内存这件事与界面上的手动操作串行化：界面忙时把 `suspended` 置位，
守护就不启动新动作。
"""
import os
import queue
import threading
import time
import traceback

from core import config, generals as G, mem as M, patch as P
from core import mods as MODS
from core import tables as TB

PANIC_DRIFT = 3        # 至少这么多个武将同时不符，才判定为「被存档覆盖」
MODS_DRIFT = 3         # 至少这么多格用户改动被换掉，才判定为「语音表被重建」
CONFIRM = 2            # 连续采样多少次都异常才动手（避开读档过渡态）
MAX_REDO = 5           # 这个时间窗内最多自动重放几次（限流）
COOLDOWN = 6           # 限流窗口，秒。

# 自建武将（新武将 / 登录武将）在武将表里的槽位区间。停在标题 / 主菜单时这一整段
# 是空的，读档或打开游戏内「登錄新武將」名单后才被填上 —— 工具列表要跟着重读。
# 上界是 1299（1300 条）：MakeData.s12 有 1000 条记录，索引 1000..1299 全覆盖，
# 1229..1231（蒙恬 / 王翦 / 李斯）与 1298-1299（联动武将）以前漏在区间外，
# 填上时不会触发重读。
CUSTOM_FIRST, CUSTOM_LAST = 1000, 1299
SCAN_EVERY = 3.0       # 多久扫一次这段区域，秒（66 KB 一次读，很便宜）
# 这两个数按「读档通常 3~8 秒、一次重放约 0.15 秒」定的：
# 窗口内 5 次够覆盖一次长读档，读完之后最多再等 6 秒就能补上最后一次。


class Watcher(object):
    """后台守护线程。

    对外只有四样东西：
        start() / stop()      起停
        enabled               开关（界面上的勾选框）
        suspended             界面忙的时候置位，别插队写内存
        events                事件队列，元素是 (kind, payload)
        redos                 累计自动重放次数

    事件 kind：
        'relaunch'  发现新的游戏进程
        'replayed'  已经自动重放完，界面该重读表格了
        'lost'      游戏退出了
        'error'     重放失败（payload 是给用户看的一句话）
    """

    def __init__(self, interval=0.8, log=None):
        self.interval = interval
        self._log = log or (lambda msg, tag=None: None)
        self.events = queue.Queue()
        self.enabled = True
        # 界面占用标志：主窗口和补丁窗口都会 hold/release，所以用计数而不是布尔。
        # 两处同时忙的时候，谁先放手都不能让守护提前开工。
        self.suspended = threading.Event()
        self._holds = 0
        self._hold_lock = threading.Lock()
        self.redos = 0

        self._stop = threading.Event()
        self._th = None

        self.pid = None
        self.proc = None
        self.base = None
        self.index = {}          # 姓名 -> [记录下标, ...]
        self._need_bringup = False
        self._drift_run = 0
        self._redo_times = []    # 最近几次重放的时间戳（限流用）
        self._last_warn = 0.0
        self._last_err = ''
        self._byid_mtime = None
        self._byid_cache = {}
        self._mods_mtime = None
        self._mods_cache = None
        self._tabs = None
        self._mods_run = 0
        self._custom = None      # 上次扫到的自建武将名字元组
        self._scan_t = 0.0       # 上次扫描时间

    # ---------------- 起停 ----------------
    def start(self):
        if self._th and self._th.is_alive():
            return self
        self._stop.clear()
        self._th = threading.Thread(target=self._run, name='s12-guard', daemon=True)
        self._th.start()
        return self

    def stop(self):
        self._stop.set()

    @property
    def alive(self):
        return bool(self._th and self._th.is_alive())

    # ---------------- 线程主循环 ----------------
    def _run(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:
                # 守护线程抛异常会静默消失，必须自己兜住
                self._log('守护线程异常：%s' % traceback.format_exc(limit=1), 'err')
            if self._stop.wait(self.interval):
                break

    def _tick(self):
        pid = M.find_pid()
        if not pid:
            if self.pid is not None:
                self._drop('游戏已退出，守护进入待机')
            return

        if pid != self.pid:
            self._attach(pid)

        if not self.enabled or self.suspended.is_set():
            return

        # 新进程 / 首次连上：等能定位到武将表（= 已经进剧本）再动手
        if self._need_bringup:
            if not self._ensure_index():
                return
            self._need_bringup = False
            self._bring_up(reason='游戏就绪')
            return

        self._check()

    # ---------------- 连 / 断 ----------------
    def _attach(self, pid):
        old = self.pid
        self.pid = pid
        self.base = None
        self.index = {}
        self._tabs = None
        self._drift_run = 0
        self._redo_times = []
        self._last_err = ''
        try:
            self.proc = M.Proc(pid, readonly=False)
        except Exception as e:
            self.proc = None
            self.pid = None          # 保持 None，下一轮才会重新尝试打开
            self._err('连不上游戏进程：%s' % e)
            return
        self._need_bringup = True
        if old is not None:
            self._log('检测到游戏重开（pid %s → %d），等它进剧本后自动补齐补丁。' % (old, pid))
            self._emit('relaunch', pid)
        else:
            self._log('读档守护已连上游戏 pid %d。' % pid)

    def _drop(self, msg):
        was = self.pid
        self.pid = None
        self.proc = None
        self.base = None
        self.index = {}
        self._tabs = None
        self._need_bringup = False
        self._drift_run = 0
        self._redo_times = []
        self._last_err = ''
        if was is not None:
            self._log(msg, 'warn')
            self._emit('lost', msg)

    # ---------------- 采样 ----------------
    def _ensure_index(self):
        """定位武将表并缓存「姓名 -> 记录下标」。定位不到说明游戏还没进剧本。"""
        if self.base and self.index:
            return True
        if not self.proc:
            return False
        try:
            base, gens = G.load_all(self.proc)
        except Exception:
            self.base = None
            self.index = {}
            return False
        self.base = base
        self.index = {}
        for g in gens:
            if g.name:
                self.index.setdefault(g.name, []).append(g.index)
        return bool(self.index)

    def _byid(self):
        """byid.json 按 mtime 缓存：0.8 秒一次轮询，没必要每次都读盘。"""
        p = os.path.join(P.PATCH_DIR, 'byid.json')
        try:
            m = os.stat(p).st_mtime
        except OSError:
            return {}
        if m != self._byid_mtime:
            self._byid_mtime = m
            self._byid_cache = P.load_json('byid.json', {}) or {}
        return self._byid_cache

    def _mods(self):
        """user_mods.json 按 mtime 缓存（用户刚改完，下一轮就能拿到新值）。"""
        try:
            m = os.stat(MODS.FILE).st_mtime
        except OSError:
            self._mods_mtime = None
            self._mods_cache = None
            return None
        if m != self._mods_mtime:
            self._mods_mtime = m
            self._mods_cache = MODS.Mods()
        return self._mods_cache

    def _tables(self):
        """A/B/C/SP 四张表的实时句柄。补丁重装后地址会变，_bring_up 会清缓存。"""
        if self._tabs is None:
            try:
                self._tabs = TB.Tables(self.proc)
            except Exception:
                return None
        return self._tabs

    def _mods_drift(self):
        """用户逐格改过的格子里，有多少已经被改回别的值了。

        为什么不能只看声型：读档 / 切剧本时游戏会整片重建语音表，
        声型可能恰好是对的，但内容已经被换回旧的一套 —— 这时只盯着
        声型就永远发现不了，用户听到的一直是「原来的声音」。
        只检查 user_mods 里明确记过的格子（几十个），一輪几微秒。
        """
        m = self._mods()
        if not m or not m.cells:
            return 0
        tabs = self._tables()
        if tabs is None:
            return 0
        bad = 0
        for k, want in m.cells.items():
            p = MODS._parse(k)
            if not p:
                continue
            tag, row, col, sp_type, sp_var = p
            cur = (tabs.sp_row(sp_type, row) if tag == 'SP' else tabs.row(tag, row))
            if not cur:
                continue
            if cur[sp_var if tag == 'SP' else col] != want:
                bad += 1
        return bad

    def _want(self):
        """此刻每个武将「应该」是多少号声型。

        与 `Patch.assign_voices` 用同一套来源：31 位名将的固定对照表 +
        `byid.json` 里用户绑过的自建武将。用户刚在界面绑了新的，
        下一轮就会读到这里 —— 不必重启工具。
        """
        want = {}
        for src, num in P.IDMAP.items():
            nm = P.IDMAP_NAME.get(src)
            if nm:
                want[nm] = int(num)
        for nm, v in self._byid().items():
            try:
                slot = int(v.get('slot', 0)) if isinstance(v, dict) else int(v)
            except Exception:
                continue
            if slot:
                want[nm] = slot
        return want

    def _sample(self, want):
        """返回 (不符的姓名集合, 读不到几条)。只读 2 字节/条。"""
        drift = set()
        bad = 0
        stride = config.WJ_STRIDE
        off = config.WJ_SND
        for nm, exp in want.items():
            idxs = self.index.get(nm)
            if not idxs:
                continue
            for i in idxs:
                b = self.proc.read(self.base + i * stride + off, 2)
                if not b or len(b) < 2:
                    bad += 1
                    break
                if G.snd_of_pair(b[0], b[1]) != exp:
                    drift.add(nm)
                    break
        return drift, bad

    def _watch_custom(self):
        """盯住 1000..1228 这段自建武将槽位：一出现/消失就让界面重读列表。

        真实场景：停在标题画面时这段是空的，打开游戏内「登錄新武將」名单后
        立刻被整段填上（实测 1000 号 = 楊遜，1150 起 = 英布、范增…），
        退出名单又清空。以前用户只能自己点「刷新」，还以为工具坏了。
        """
        now = time.time()
        if now - self._scan_t < SCAN_EVERY:
            return
        self._scan_t = now
        stride = config.WJ_STRIDE
        n = CUSTOM_LAST - CUSTOM_FIRST + 1
        blob = self.proc.read(self.base + CUSTOM_FIRST * stride, n * stride)
        if not blob or len(blob) < n * stride:
            return
        names = []
        for k in range(n):
            o = k * stride
            if blob[o] or blob[o + 1]:              # +0x00 名 的第一个字节
                # +0x00 是名、+0x05 是姓，中文要姓在前
                nm = (G._decode_field(blob[o + 5:o + 9]) +
                      G._decode_field(blob[o:o + 4]))
                if nm:
                    names.append(nm)
        cur = tuple(names)
        if self._custom is None:                    # 第一次只记基线，不打扰界面
            self._custom = cur
            return
        if cur == self._custom:
            return
        self._custom = cur
        self.index = {}                             # 姓名→下标 得重扫
        self._log('自建武将区变了（%d 位：%s），重读表格…'
                  % (len(cur), '、'.join(cur[:4]) if cur else '已清空'))
        self._emit('table', cur)

    def _check(self):
        if not self._ensure_index():
            return
        self._watch_custom()
        drift = set()
        want = self._want()
        if want:
            drift, bad = self._sample(want)
            if bad * 2 > len(want):
                return                       # 大半读不到：表正在重建，本轮不算数

        # 声型对不代表内容对：读档重建语音表时，用户逐格换过的语音
        # 也会被换回旧的一套，光看声型永远发现不了。
        md = self._mods_drift()
        if md >= MODS_DRIFT:
            self._mods_run += 1
        else:
            self._mods_run = 0

        drift_hit = len(drift) >= PANIC_DRIFT
        self._drift_run = self._drift_run + 1 if drift_hit else 0
        if self._mods_run >= CONFIRM:
            self._drift_run = max(self._drift_run, CONFIRM)

        if self._drift_run >= CONFIRM:
            self._drift_run = 0
            self._mods_run = 0
            if drift_hit:
                self._redo(len(drift), drift)
            else:
                self._redo(md, set(), why='%d 处逐格改动被换回了旧值' % md)

    # ---------------- 动作 ----------------
    def _redo(self, n, names, why=''):
        # 限流用「时间窗里最多几次」。不能用纯计数：读档如果持续十几秒，
        # 计数一旦顶到上限就再也不会归零，反而把后续正常读档永久堵死。
        now = time.time()
        self._redo_times = [t for t in self._redo_times if now - t < COOLDOWN]
        if len(self._redo_times) >= MAX_REDO:
            if now - self._last_warn > 4:
                self._last_warn = now
                self._log('最近 %d 秒内已经重放 %d 次，读档可能还没结束 —— 先缓一缓。'
                          % (COOLDOWN, MAX_REDO), 'warn')
            return
        self._redo_times.append(now)
        if why:
            self._log('检测到 %s，自动重放…' % why)
        else:
            head = '、'.join(sorted(names)[:3])
            if len(names) > 3:
                head += ' 等'
            self._log('检测到 %d 位武将的声型被存档盖回原版（%s），自动重放…'
                      % (n, head))
        # 补丁是代码段补丁，读档不会丢，所以这里只重放配置，不再跑一遍安装
        if self._bring_up(reason='读档', install=False):
            self.redos += 1

    def _bring_up(self, reason='', install=True):
        """补齐补丁 + 重放配置。幂等：补丁已装则秒过，声型已对则 0 条改动。

        install=False 用于「读档后」：只检查补丁还在不在（`all_installed`），
        在就跳过 —— 否则每次读档都要把 31 行数据重新归位一遍，白挂起游戏线程。
        """
        if not self.proc:
            return False
        try:
            pt = P.Patch(self.proc, self._log)
            if install or not pt.all_installed():
                res = pt.install_all(only_missing=True)
                bad = [r for r in res if not r[1]]
                if bad:
                    self._err('补丁没装全（%s）：%s' % (bad[0][0], bad[0][2]))
                    return False
            out = pt.apply_user()
            oks = [r[2] for r in out if r[1]]
            fails = [r for r in out if not r[1]]
            self.base = None          # 装过补丁之后表地址可能变了
            self.index = {}
            self._tabs = None         # 表句柄里缓存的是旧地址，必须重读
            self._drift_run = 0
            self._last_err = ''
            msg = '；'.join(oks) if oks else '没有需要改的'
            self._log('自动重放完成（%s）：%s' % (reason, msg), 'ok')
            if fails:
                self._log('其中 %s 没成功：%s' % (fails[0][0], fails[0][2]), 'warn')
            # 带上原因，界面才能分清「刚连上」和「真的读档了」
            self._emit('replayed', (reason, msg))
            return True
        except Exception as e:
            self._err('自动重放出错：%s' % e)
            return False

    def _err(self, msg):
        """同样的错误只报一次，免得读档期间每 0.8 秒刷一遍日志。"""
        if msg == self._last_err:
            return
        self._last_err = msg
        self._log(msg, 'err')
        self._emit('error', msg)

    def _emit(self, kind, payload):
        self.events.put((kind, payload))

    # ---------------- 给界面用 ----------------
    def hold(self):
        """界面开始写内存了，守护暂停。**必须**与 release() 成对。"""
        with self._hold_lock:
            self._holds += 1
            self.suspended.set()

    def release(self):
        with self._hold_lock:
            self._holds = max(0, self._holds - 1)
            if not self._holds:
                self.suspended.clear()
                self.poke()

    def poke(self):
        """清掉累积的判定计数（用户刚手动重放过，别拿着旧状态再跑一遍）。"""
        self._drift_run = 0
