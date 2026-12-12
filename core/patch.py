# -*- coding: utf-8 -*-
"""运行时补丁引擎：把 S12Voice 那整套内存补丁搬进软件里。

为什么不照抄脚本
----------------
旧脚本靠一堆 `*_state.json` 记录「这次进程里分配在哪」，换进程就作废，
而且必须按固定顺序手工跑十几个 py 文件。本模块：

  1. **表地址一律从代码里的 disp32 反读**（和 core/tables.py 同一套思路），
     所以「我们装的 / 别人装的 / 压根没装」都能判对，不会重复分配、不会重复打补丁；
  2. 每一步都是**幂等**的：已经打了就跳过，字节不对就报错停下，绝不硬写；
  3. 用户配置（语音条目、语音包绑定、技能组表借用、名字重定向）单独持久化，
     换进程后由 `apply_user()` 自动重放。

补丁顺序有依赖，不能换（见 S12Voice/s12go.py 的注释）：
    1 声型取值无符号化        sar -> shr
    2 战斗/单挑表扩容         45 行 -> 1024 行 + 声型上限 0x2c -> 0x7f
    3 战法组表扩容            10 张 x 45 行 -> 10 张 x 1024 行
    4 声型 7 位 -> 10 位      另把内政表重建为 1024 行
    5 内政表固化折回结果      行 24..44 填上「本该折回的那一行」
    6 内政表绕过折回表        否则 45 行以上永远读第 0 行
    7 soundID 表扩容          可追加自定义语音条目
    8 按编号归位              行号 = 编号
    9 行军 01/02 交替
   10 按名字重定向            自建武将（声型存 0）靠名字找槽位
   11 技能语音轮流播放        跳板 + 开关位图（默认关，勾选后生效）

字节常量全部来自实测（详见 S12Voice 里各脚本的注释），
改任何一个都得先想清楚为什么。
"""
import contextlib
import json
import os
import re
import struct
import threading

from . import config, generals as G, mem as M, number
from . import sounddb

# 守护线程和主线程都可能写这几份 state.json（守护在后台重放，用户同时点按钮）。
# 同一个 tmp 路径被两边同时 rename 会互相踩掉，所以写盘统一排队。
_JSON_LOCK = threading.Lock()

# ====================== 补丁点 ======================
# 8 处「取声型」：shl eax,0x13 ; sar eax,0x19   → 净右移 6 位，取 7 位
# 改成 shl eax,0x10 ; shr eax,0x16            → 净右移 6 位，取 10 位
SAR_SITES = (0x4AC518, 0x549A12, 0x570ABF, 0x570B4F,
             0x570B6F, 0x5F4BC7, 0x5F7603, 0x60B0E4)
B_SHL_SAR = bytes.fromhex('c1e013c1f819')
B_SHL_SHR = bytes.fromhex('c1e013c1e819')
B_WIDE = bytes.fromhex('c1e010c1e816')

A_DISP = 0x549A43          # mov esi,[eax*4 + 内政表] 的 disp32
A_ROW_CMP = 0x549A31       # cmp eax,0x17 ; ja        （内政表声型上界，5 字节）
A_IMUL = 0x549A3B          # imul eax,eax,0x2c        （列数，永远保持）
B_DISP = 0x549F9F
B_CMP_I = 0x549F91         # cmp eax,0x2c ; ja        （5 字节）
C_DISP = 0x54A0CF
C_CMP_I = 0x54A0C1
NOP5 = b'\x90' * 5

AFIX = 0x549A61            # cmp eax,0x17 ; jbe +5 ; call 0x73B5C0
AFIX_ORIG = bytes.fromhex('83f8177605e8551b1f00')
AFIX_NEW = bytes.fromhex('eb08') + b'\x90' * 8

BYID_SITE = 0x549A09       # mov eax,[eax+4] 起 9 字节
BYID_ORIG = bytes.fromhex('8b40048b80e0000000')
BYID_HIT = 0x549A18
BYID_BACK = 0x549A12
BYID_MAX = 16
BYID_ENTRY = 12
BYID_TBL_OFF = 0x80
BYID_CTR_OFF = 0x70

ALT_SITE = 0x549FEC        # call 0x598790（行军分支判断）
ALT_ORIG = bytes.fromhex('e89fe70400')
ALT_BACK = 0x549FF1

# ---- 技能语音轮流播放（spcycle）----
# 游戏选战法变体的两条路径都以「随机字段 % 变体数」挑变体（详见 README
# 「技能语音轮流播放」一节），同一行永远在几条录音里乱跳；而自定义语音包
# 的行只填 1 个变体位，等于每次都放同一句。这里把两处
#     call 0x5499C0        （取该行该类型的变体数）
# 换成跳板：跳板先照原样调变体数函数，若「开关开着 + 该行在启用位图里 +
# 变体数 >= 2」，就把取模源换成「该行专属的递增计数器」—— 第一次放战法
# 播 01、第二次播 02…… 严格顺序轮流。位图 / 计数器都在跳板内存块里，
# 不装开关（位图全 0）时跳板纯转发，行为与原版一致。
SPC_MAIN = 0x54A354            # 主路径：call 0x5499C0，取模源 esi（寄存器）
SPC_MAIN_ORIG = bytes.fromhex('e867f6ffff')
SPC_MAIN_BACK = 0x54A359
SPC_ALT = 0x54A1BD             # 备用路径：call 0x5499C0，取模源 [ebp+8]（栈）
SPC_ALT_ORIG = bytes.fromhex('e8fef7ffff')
SPC_ALT_BACK = 0x54A1C2
SPC_ALT_STUB = 0x100           # 备用跳板在块内的偏移
SPC_LAYOUT = 2                 # 数据区布局版本（1 = 早期单计数器版本）
SPC_VER_OFF = 0x7F0            # 布局版本 dword
SPC_FLAG_OFF = 0x800           # 开关 dword
SPC_MAP_OFF = 0x900            # 启用行位图（1024 行 = 128 字节）
SPC_CTR_OFF = 0xA00            # 主路径计数器（1024 dword）
SPC_CTR_ALT_OFF = 0x1A00       # 备用路径计数器（各走一套，一次释放只推进一格）
SPC_BLK_SIZE = 0x3000
# 探针区（仅诊断用，正常补丁不写）：主/备路径调用次数、最后一次的行/类型/变体数/取值/阶段
SPC_PROBE_HITS = 0x2A00        # [0]=主路径调用数 [4]=备用路径调用数
SPC_PROBE_ROW = 0x2A10         # 最后一次的行号（声型）
SPC_PROBE_TYPE = 0x2A14        # 最后一次的战法类型（0..9）
SPC_PROBE_CNT = 0x2A18         # 最后一次的变体数
SPC_PROBE_VAL = 0x2A1C         # 最后一次写入的取模源（计数器旧值）
SPC_PROBE_STAGE = 0x2A20       # 走到第几步：1 进入 2 开关开 3 行启用 4 变体≥2 5 已取值

SP_LIMITS = ((0x5499C0, '变体数函数'), (0x54A331, '战法主路径'), (0x54A1B4, '战法备用路径'))
SP_TYPES, SP_COLS, SP_ROWS0, SP_ROWS = 10, 5, 45, 1024

FOLD_VA = 0x1E11C90        # 折回表，45 项（下标 = 声型，值 = 目标行 0..23）
# 别按「44 项」处理：折回函数 0x73B5C0 是
#     83 f8 2c   cmp eax,0x2c   ; 44
#     77 08      ja  +8         ; >44 才返回 0
#     8b 04 85 90 1c e1 01      ; mov eax,[eax*4+折回表]
# 所以下标 0..44 全部有效，表里第 45 项（声型 44 = 黃忠）= 4（老將男 988）。
# 以前只固化到 43，行 44 一直是第 0 行的副本，黄忠的内政/出征就成了年轻男 984。
FOLD_N = 45
FOLD_ROWS = tuple(range(24, FOLD_N))    # 24..44：绕开折回表后要用到的行

SND_MOV = (0x54B9C8, 0x54BB87)   # mov esi,[ecx+disp32]
SND_VAR = 0x549966               # movzx eax,byte ptr [eax+disp32]
SND_BND = 0x549956               # cmp ecx,0xC20
SND_BND2 = 0x54D101              # cmp ebx,0xCEC
SND_BASE = 0x1E9FEC0             # 代码里引用的地址 = gid 204 的条目
SND_TAB0 = 0x1E9F200             # 数组起点 = gid 0
SND_GID0 = 204
SND_N0 = 3104                    # 原版条目 3104 条（gid 204..3307）
SND_NGID = 3308
SND_SLOT = 16
SND_ADD = 12000                  # 追加空位
SND_STR = 96                     # 每条路径独占 96 字节
SND_PAD = 0x20000                # 表前后安全区（gid<204 时索引为负）

# 声型行 -> 文件编号（31 位名将），归位与「波型指派」共用
IDMAP = {
    14: 635, 15: 98, 16: 432, 17: 343, 18: 365, 19: 370, 20: 367, 21: 289,
    22: 660, 23: 395, 24: 439, 25: 515, 26: 245, 27: 602, 28: 136, 29: 293,
    30: 63, 31: 225, 32: 85, 33: 118, 34: 557, 35: 60, 36: 124, 37: 18,
    38: 403, 39: 493, 40: 144, 41: 471, 42: 290, 43: 558, 44: 134,
}
GENERIC = {i: 984 + i for i in range(14)}       # 0..13 -> 984..997
IDMAP_NAME = {14: '劉備', 15: '關羽', 16: '張飛', 17: '曹操', 18: '孫堅', 19: '孫策',
              20: '孫權', 21: '諸葛亮', 22: '呂布', 23: '趙雲', 24: '張遼', 25: '馬超',
              26: '周瑜', 27: '陸遜', 28: '姜維', 29: '徐庶', 30: '郭嘉', 31: '司馬懿',
              32: '夏侯惇', 33: '甘寧', 34: '龐統', 35: '賈詡', 36: '魏延', 37: '袁紹',
              38: '張角', 39: '董卓', 40: '許褚', 41: '典韋', 42: '徐晃', 43: '龐德',
              44: '黃忠'}
# 编号 -> 武将名（给「按名字指声型」用），以及反向表
NAME_OF_NUM = {num: IDMAP_NAME[src] for src, num in IDMAP.items()}
NUM_OF_NAME = {nm: num for num, nm in NAME_OF_NUM.items()}

PATCH_DIR = os.path.join(config.DATA_DIR, 'patch')
os.makedirs(PATCH_DIR, exist_ok=True)

# 旧脚本目录：首次运行把它的状态迁过来，省得用户重新配一遍
LEGACY_DIR = os.path.join(os.path.dirname(config.HERE), 'S12Voice')


def _path(name):
    return os.path.join(PATCH_DIR, name)


def load_json(name, default):
    p = _path(name)
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def save_json(name, data):
    p = _path(name)
    tmp = p + '.tmp'
    with _JSON_LOCK:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, p)


class PatchError(RuntimeError):
    pass


class Patch(object):
    """一个游戏进程对应一个实例。所有写操作都带校验，失败即中止。"""

    def __init__(self, proc, log=None):
        self.proc = proc
        self._log = log or (lambda s: None)
        self.state = load_json('state.json', {})
        if self.state.get('pid') != proc.pid:
            self.state = {'pid': proc.pid, 'owned': {}}
        # soundID 表相关（第一次用到时再解析）
        self.snd_tab = None
        self.snd_sbuf = None
        self.snd_used = 0
        self.snd_mine = False
        self.migrated = self.migrate()

    # ---------------- 旧状态迁移 ----------------
    def migrate(self):
        """把旧脚本（S12Voice/）留下的配置迁过来，只做一次。

        旧目录里有四样东西值得继承：语音登记表（哪些文件登记成了 gid）、
        名字重定向（袁术/杨逊绑到哪个槽）、技能组表映射（名将借源行 + 袁术的 10 个组ID）。
        不迁的话用户得重新配一遍，而且技能语音会退回 984 通用音。
        """
        did = []
        # 1) 语音登记
        if load_json('entries.json', None) is None:
            items = []
            p = os.path.join(LEGACY_DIR, 'sndtab_state.json')
            if os.path.exists(p):
                try:
                    d = json.load(open(p, encoding='utf-8'))
                    m = d.get('map') or {}
                    for k in sorted(m, key=lambda x: int(x)):
                        items.append({'rel': m[k], 'var': 1})
                except Exception:
                    items = []
            if items:
                save_json('entries.json', items)
                did.append('语音登记 %d 条' % len(items))

        # 2) 名字重定向：优先读运行中的表（最新），读不到再退回旧 json
        if not self.byid_map():
            cfg = {}
            tbl = None
            try:
                tbl = self._byid_tbl_addr()
            except Exception:
                tbl = None
            if tbl:
                for q0, q1, slot in self._byid_entries(tbl):
                    nm = G._name_from_dwords(q0, q1)
                    if nm:
                        cfg[nm] = int(slot)
            if not cfg:
                p = os.path.join(LEGACY_DIR, 'byid.json')
                if os.path.exists(p):
                    try:
                        cfg = {k: int(v) for k, v in
                               json.load(open(p, encoding='utf-8')).items()}
                    except Exception:
                        cfg = {}
            if cfg:
                save_json('byid.json', cfg)
                did.append('名字重定向 %d 条' % len(cfg))

        # 3) 技能组表映射
        if not load_json('sptab.json', None):
            p = os.path.join(LEGACY_DIR, 'sptab_map.json')
            if os.path.exists(p):
                try:
                    d = json.load(open(p, encoding='utf-8'))
                    out = {}
                    if d.get('borrow'):
                        out['borrow'] = {str(k): int(v) for k, v in d['borrow'].items()}
                    if d.get('explicit'):
                        out['explicit'] = {str(k): [int(x) for x in v]
                                           for k, v in d['explicit'].items()}
                    if out:
                        save_json('sptab.json', out)
                        did.append('技能组表映射 %d 借用 / %d 显式'
                                   % (len(out.get('borrow') or {}),
                                      len(out.get('explicit') or {})))
                except Exception:
                    pass
        return did

    # ---------------- 基础 ----------------
    def log(self, msg):
        self._log(msg)

    def rd(self, va, n):
        d = self.proc.read(va, n)
        return d if d else b''

    def wr(self, va, data):
        return self.proc.write(va, data)

    def wrv(self, va, data):
        if not self.proc.write(va, data):
            raise PatchError('写 0x%08X 失败（%d 字节）' % (va, len(data)))
        back = self.rd(va, len(data))
        if back != bytes(data):
            raise PatchError('写 0x%08X 校验不符：%s != %s'
                             % (va, back.hex(' '), bytes(data).hex(' ')))
        return True

    def u32(self, va):
        d = self.rd(va, 4)
        return struct.unpack('<I', d)[0] if len(d) == 4 else None

    def i32(self, va):
        d = self.rd(va, 4)
        return struct.unpack('<i', d)[0] if len(d) == 4 else None

    @contextlib.contextmanager
    def suspended(self):
        """写代码段前挂起目标进程全部线程。

        不挂起的话，目标线程可能正好执行到被改指令的中间几个字节，
        取到半新半旧的指令流 —— 这是外部写代码段最经典的崩法。
        """
        handles = self.proc.suspend_all()
        try:
            yield len(handles)
        finally:
            M.Proc.resume_all(handles)

    def _own(self, key, addr):
        self.state.setdefault('owned', {})[key] = addr
        save_json('state.json', self.state)

    # ---------------- 状态 ----------------
    def shr_done(self):
        return sum(1 for va in SAR_SITES if self.rd(va, 6)[4:5] == b'\xe8')

    def wide_done(self):
        return sum(1 for va in SAR_SITES if self.rd(va, 6) == B_WIDE)

    def status(self):
        """逐项返回 {key,label,state,detail}，state: ok / off / part / na"""
        out = []
        p = self.proc

        n = self.shr_done()
        out.append(dict(key='shr', label='声型取值无符号化（sar→shr）',
                        state='ok' if n == 8 else ('part' if n else 'off'),
                        detail='%d/8 处' % n))

        n = self.wide_done()
        a = self.u32(A_DISP)
        a_ok = a is not None and a != config.ORIG_A
        state = 'ok' if (n == 8 and a_ok) else ('part' if (n or a_ok) else 'off')
        out.append(dict(key='wide', label='声型 7 位→10 位（128→1024 槽位）',
                        state=state,
                        detail='%d/8 处指令，内政表 %s' % (n, '已重建' if a_ok else '未重建')))

        b, c = self.u32(B_DISP), self.u32(C_DISP)
        bc_ok = (b != config.ORIG_B) and (c != config.ORIG_C)
        out.append(dict(key='bc', label='战斗/单挑表扩容到 1024 行',
                        state='ok' if bc_ok else 'off',
                        detail='战斗 0x%X / 单挑 0x%X' % (b or 0, c or 0)))

        n = 0
        for va, _nm in SP_LIMITS:
            d = self.rd(va, 5)
            if d[:2] in (b'\x85\xd2', b'\x85\xdb', b'\x85\xf6'):
                n += 1
        out.append(dict(key='splim', label='战法语音声型上限解除',
                        state='ok' if n == 3 else ('part' if n else 'off'),
                        detail='%d/3 处' % n))

        ptrs = [self.u32(0x1E85934 + k * 4) for k in range(SP_TYPES)]
        sp_ok = all(p0 and p0 != o for p0, o in zip(ptrs, config.SP_ORIG_PTRS))
        out.append(dict(key='sptab', label='战法组表扩容到 1024 行',
                        state='ok' if sp_ok else 'off',
                        detail=('10 张 x %d 行' % SP_ROWS) if sp_ok else '原版 10 张 x 45 行'))

        tab = self.u32(SND_MOV[0] + 2)
        snd_ok = tab is not None and tab != SND_BASE
        out.append(dict(key='sndtab', label='语音表扩容（可追加自定义语音）',
                        state='ok' if snd_ok else 'off',
                        detail=('表 0x%X' % tab) if snd_ok else '原版 3104 条'))

        folded = 0
        total = 0
        if a_ok:
            fold = self.rd(FOLD_VA, FOLD_N * 4)
            if len(fold) == FOLD_N * 4:
                tabv = struct.unpack('<%di' % FOLD_N, fold)
                for r in FOLD_ROWS:
                    src = tabv[r]
                    if not (0 <= src < config.ORIG_A_ROWS) or src == r:
                        continue
                    total += 1
                    if self.rd(a + r * 44 * 4, 16) == self.rd(a + src * 44 * 4, 16):
                        folded += 1
        if not total:
            total = len(FOLD_ROWS)      # 读不到折回表：按「21 行都该固化」算
        out.append(dict(key='fold', label='内政表固化折回结果（名将声线不变）',
                        state='ok' if folded >= total else ('part' if folded else 'off'),
                        detail='%d/%d 行' % (folded, total)))

        d = self.rd(AFIX, 10)
        out.append(dict(key='afix', label='内政/出征不再折回通用声线',
                        state='ok' if d == AFIX_NEW else ('off' if d == AFIX_ORIG else 'part'),
                        detail='0x%08X' % AFIX))

        d = self.rd(ALT_SITE, 5)
        alt_ok = d[:1] == b'\xe9'
        out.append(dict(key='alt', label='行军语音 01/02 交替',
                        state='ok' if alt_ok else 'off',
                        detail='已接管' if alt_ok else ''))

        d = self.rd(BYID_SITE, 9)
        byid_ok = d[:1] == b'\xe9'
        out.append(dict(key='byid', label='自建武将按名字绑定语音',
                        state='ok' if byid_ok else 'off',
                        detail=('%d 条' % len(self.byid_map())) if byid_ok else ''))

        on = bool((load_json('spcycle.json', {}) or {}).get('on'))
        d = self.rd(SPC_MAIN, 5)
        spc_ok = d[:1] == b'\xe9'
        out.append(dict(key='spcycle', label='技能语音轮流播放挂钩',
                        state='ok' if spc_ok else 'off',
                        detail=('已接管，轮播%s' % ('开启' if on else '关闭')) if spc_ok
                        else '未装（勾选后自动安装）'))

        # 归位状态：看有多少名将的声型已经等于自己的编号
        try:
            base, gens = G.load_all(p)
            hit = 0
            for g in gens:
                if not g.name:
                    continue
                tgt = NUM_OF_NAME.get(g.name)
                if tgt is not None and g.row == tgt:
                    hit += 1
            out.append(dict(key='idmode', label='按编号归位（行号 = 编号）',
                            state='ok' if hit >= 25 else ('part' if hit else 'off'),
                            detail='%d/31 位名将' % hit))
        except Exception as e:
            out.append(dict(key='idmode', label='按编号归位（行号 = 编号）',
                            state='na', detail=str(e)))
        return out

    def all_installed(self):
        return all(s['state'] == 'ok' for s in self.status() if s['state'] != 'na')

    # ====================== 各步 ======================
    def step_shr(self):
        """8 处 sar -> shr。只改 ModRM 一个字节，指令长度不变。"""
        todo = []
        for va in SAR_SITES:
            cur = self.rd(va, 6)
            if len(cur) != 6:
                raise PatchError('0x%08X 读取失败' % va)
            if cur[4:5] == b'\xe8':
                continue                      # 已改（shr 或已是 10 位版）
            if cur != B_SHL_SAR:
                raise PatchError('0x%08X 字节不符：%s' % (va, cur.hex(' ')))
            todo.append(va)
        if not todo:
            return '8/8 处已是最新'
        with self.suspended():
            for va in todo:
                self.wrv(va + 4, b'\xe8')
        return '本次改 %d 处，累计 8/8' % len(todo)

    def step_bc(self):
        """战斗/单挑表扩容 + 声型上限 0x2c -> 0x7f。"""
        done = 0
        for tag, disp_site, cmp_i, orig, rows0, cols in (
                ('B', B_DISP, B_CMP_I, config.ORIG_B, config.ORIG_B_ROWS, config.B_COLS),
                ('C', C_DISP, C_CMP_I, config.ORIG_C, config.ORIG_B_ROWS, config.C_COLS)):
            cur = self.u32(disp_site)
            if cur is None:
                raise PatchError('%s 表 disp32 读不到' % tag)
            if cur != orig:
                self.log('  %s 表已扩容（0x%08X），复用' % (tag, cur))
                done += 1
                continue
            raw = self.rd(orig, rows0 * cols * 4)
            if len(raw) != rows0 * cols * 4:
                raise PatchError('读原版 %s 表失败' % tag)
            e = struct.unpack('<%di' % (rows0 * cols), raw)
            row0 = list(e[:cols])
            vals = []
            for r in range(config.MAX_ROW):
                vals += list(e[r * cols:(r + 1) * cols]) if r < rows0 else row0
            blob = struct.pack('<%di' % len(vals), *vals)
            blk = self.proc.alloc(len(blob))
            if not self.proc.write(blk, blob):
                raise PatchError('写新 %s 表失败' % tag)
            if self.rd(blk, cols * 4) != raw[:cols * 4]:
                raise PatchError('新 %s 表第 0 行校验失败' % tag)
            self._own(tag, blk)
            with self.suspended():
                self.wrv(disp_site, struct.pack('<I', blk))
                self.wrv(cmp_i + 2, b'\x7f')
            self.log('  %s 表 -> 0x%08X  %d 行 x %d 列' % (tag, blk, config.MAX_ROW, cols))
            done += 1
        return ('本次扩容 %d 张表' % done) if done else '两张表都已扩容'

    def step_splim(self):
        """战法语音三处声型上限：cmp imm8 -> test+nop+js。

        cmp 的立即数是 imm8，装不下 1023，所以不能简单改数；
        改写成「只挡负数、不挡高位」，安全性由 1024 行表保证。
        """
        done = 0
        todo = []
        for va, name in SP_LIMITS:
            cur = self.rd(va, 5)
            if len(cur) < 5:
                raise PatchError('0x%08X 读取失败' % va)
            if cur[:2] in (b'\x85\xd2', b'\x85\xdb', b'\x85\xf6'):
                done += 1
                continue
            if cur[0] != 0x83 or cur[2] not in (0x2c, 0x7f):
                raise PatchError('0x%08X（%s）不是 cmp reg,0x2c：%s'
                                 % (va, name, cur.hex(' ')))
            if cur[1] not in (0xfa, 0xfb, 0xfe):
                raise PatchError('0x%08X（%s）寄存器不认识：%s' % (va, name, cur.hex(' ')))
            rm = cur[1] & 7
            new = bytes([0x85, 0xc0 | (rm << 3) | rm, 0x90, 0x78, cur[4]])
            todo.append((va, new, name))
        if todo:
            with self.suspended():
                for va, new, name in todo:
                    self.wrv(va, new)
                    self.log('  0x%08X %s -> %s' % (va, name, new.hex(' ')))
        return '3/3 处上限已解除' if not todo else '本次改 %d 处' % len(todo)

    def step_sptab(self):
        """战法组表 10 张扩到 1024 行，并把指针表指过去。

        原版 10 张表在 SP_ORIG_PTRS（.data 段，地址固定），扩充只改
        0x1E85934 那张指针表，原表原地不动，任何时候都能再读。
        """
        ptrs = [self.u32(0x1E85934 + k * 4) for k in range(SP_TYPES)]
        if any(p is None for p in ptrs):
            raise PatchError('战法组表指针读不到')
        if all(p != o for p, o in zip(ptrs, config.SP_ORIG_PTRS)):
            self.log('  战法组表已扩展（0x%08X…），复用' % ptrs[0])
            return '已扩展，复用 0x%08X' % ptrs[0]
        tabs = []
        for p in config.SP_ORIG_PTRS:
            raw = self.rd(p, SP_ROWS0 * SP_COLS * 4)
            if len(raw) != SP_ROWS0 * SP_COLS * 4:
                raise PatchError('读原战法表失败 0x%08X' % p)
            tabs.append(list(struct.unpack('<%di' % (SP_ROWS0 * SP_COLS), raw)))
        blk = self.proc.alloc(SP_TYPES * SP_ROWS * SP_COLS * 4)
        newptrs = []
        for k in range(SP_TYPES):
            row0 = tabs[k][:SP_COLS]
            vals = list(tabs[k])
            vals += [0] * ((SP_ROWS - SP_ROWS0) * SP_COLS)
            for r in range(SP_ROWS0, SP_ROWS):
                vals[r * SP_COLS:(r + 1) * SP_COLS] = row0
            va = blk + k * SP_ROWS * SP_COLS * 4
            if not self.proc.write(va, struct.pack('<%di' % len(vals), *vals)):
                raise PatchError('写战法扩展表失败 类型%d' % k)
            newptrs.append(va)
        self._own('spblk', blk)
        with self.suspended():
            self.wrv(0x1E85934, struct.pack('<10I', *newptrs))
        self.log('  战法组表 -> 0x%08X  10 张 x %d 行' % (blk, SP_ROWS))
        return '10 张 x %d 行' % SP_ROWS

    def step_wide(self):
        """声型 7 位 -> 10 位，并把内政表从 24 行重建为 1024 行。"""
        todo = []
        for va in SAR_SITES:
            cur = self.rd(va, 6)
            if cur == B_WIDE:
                continue
            if len(cur) != 6 or cur[:3] != b'\xc1\xe0\x13' or cur[3] != 0xc1 or cur[5] != 0x19:
                raise PatchError('0x%08X 不是 shl/sar 序列：%s' % (va, cur.hex(' ')))
            todo.append(va)
        nops = []
        for va, name in ((A_ROW_CMP, '内政'), (B_CMP_I, '战斗'), (C_CMP_I, '单挑')):
            cur = self.rd(va, 5)
            if cur == NOP5:
                continue
            if len(cur) != 5 or cur[0] != 0x83 or cur[3] != 0x77:
                raise PatchError('0x%08X（%s 上界）不是 cmp+ja：%s' % (va, name, cur.hex(' ')))
            nops.append(va)
        if self.rd(A_IMUL, 3) != b'\x6b\xc0\x2c':
            raise PatchError('0x%08X 不是 imul eax,eax,0x2c：%s'
                             % (A_IMUL, self.rd(A_IMUL, 3).hex(' ')))

        a_new = None
        a_cur = self.u32(A_DISP)
        if a_cur == config.ORIG_A:
            raw = self.rd(config.ORIG_A, config.ORIG_A_ROWS * config.ORIG_A_COLS * 4)
            need = config.ORIG_A_ROWS * config.ORIG_A_COLS * 4
            if len(raw) != need:
                raise PatchError('读原版内政表失败（%d/%d 字节）' % (len(raw), need))
            cols = config.ORIG_A_COLS
            e = struct.unpack('<%di' % (config.ORIG_A_ROWS * cols), raw)
            vals = []
            for r in range(config.MAX_ROW):
                vals += list(e[r * cols:(r + 1) * cols]) if r < config.ORIG_A_ROWS \
                    else list(e[:cols])
            blob = struct.pack('<%di' % len(vals), *vals)
            a_new = self.proc.alloc(len(blob))
            if not self.proc.write(a_new, blob):
                raise PatchError('写新内政表失败')
            if self.rd(a_new, cols * 4) != raw[:cols * 4]:
                raise PatchError('新内政表第 0 行校验失败')
            self._own('A', a_new)
            self.log('  内政表 -> 0x%08X  %d 行 x %d 列' % (a_new, config.MAX_ROW, cols))

        with self.suspended():
            for va in todo:
                self.wrv(va, B_WIDE)
            for va in nops:
                self.wrv(va, NOP5)
            if a_new:
                self.wrv(A_DISP, struct.pack('<I', a_new))
        self.log('  指令 %d/8，边界 %d/3' % (8 - len(todo), 3 - len(nops)) if (todo or nops)
                 else '  指令与边界都已是 10 位版')
        return '指令 %d/8，边界 %d/3' % (8 - len(todo), 3 - len(nops))

    def step_fold(self):
        """把折回表的结果预写进行 24..44，并同步到「行号=编号」的行。

        绕过折回表后（step_afix），这 21 位名将会直接读自己的行；
        这些行原本是第 0 行的副本（984），声线会变。按原折回表把
        「本该折到的那一行」复制过来，听感与原来完全一致。

        行 44 = 黃忠必须一起做：折回函数的上界是 `cmp eax,0x2c`（44 有效），
        折回表里第 45 项就是 4（老將男 988）。只做到 43 的话，黄忠的
        內政/出征会停在 984（年輕男）—— 就是「援军主帅黄忠喊 S_ST_02_984_01」。

        顺手把内容写进 IDMAP 的目标行（如 44 -> 134）：`step_idmode` 的
        状态只看声型有没有指对，已经跑过的进程不会因为它重跑一遍，
        不在这里补一次，编号行就会一直是旧的 984。
        """
        a = self.u32(A_DISP)
        if a is None or a == config.ORIG_A:
            raise PatchError('内政表还没重建，先装「10 位扩展」')
        raw = self.rd(FOLD_VA, FOLD_N * 4)
        if len(raw) != FOLD_N * 4:
            raise PatchError('读折回表失败')
        tab = struct.unpack('<%di' % FOLD_N, raw)
        cols = config.ORIG_A_COLS
        n = n_dst = 0
        for r in FOLD_ROWS:
            src = tab[r]
            if not (0 <= src < config.ORIG_A_ROWS) or src == r:
                continue
            row = self.rd(a + src * cols * 4, cols * 4)
            if len(row) != cols * 4:
                raise PatchError('读内政表行 %d 失败' % src)
            if not self.proc.write(a + r * cols * 4, row):
                raise PatchError('写内政表行 %d 失败' % r)
            n += 1
            dst = IDMAP.get(r)
            # 目标行不能是别的名将的源行：袁绍的编号 18 就是孙坚的声型行，
            # 在这里写进去会把孙坚的内政语音顶掉，之后归位就再也拿不回原样。
            # 这种撞值行交给 step_idmode（它会从原版快照取源头）。
            if dst is not None and dst not in IDMAP and \
                    self.proc.write(a + dst * cols * 4, row):
                n_dst += 1
        self.log('  固化 %d 行（含编号行 %d）' % (n, n_dst))
        return '固化 %d 行（含编号行 %d）' % (n, n_dst)

    def step_afix(self):
        """内政/出征行号不再被折回 0..23。

        不能只 NOP 掉 cmp+jbe —— 那样 call 0x73B5C0 变成无条件执行，
        功能正好反了（每个查询都被折回）。必须 jmp 跳过这 10 字节。
        """
        cur = self.rd(AFIX, 10)
        if cur == AFIX_NEW:
            return '已绕过折回表'
        if cur != AFIX_ORIG:
            raise PatchError('0x%08X 字节意外：%s' % (AFIX, cur.hex(' ')))
        with self.suspended():
            self.wrv(AFIX, AFIX_NEW)
        return '已绕过折回表'

    def step_alt(self):
        """行军 01/02 交替：把一次 call 换成跳板，返回递增值 & 1。"""
        cur = self.rd(ALT_SITE, 5)
        if cur[:1] == b'\xe9':
            return '已装，行军 01/02 交替生效'
        if cur != ALT_ORIG:
            raise PatchError('0x%08X 原始字节不符：%s' % (ALT_SITE, cur.hex(' ')))
        blk = self.proc.alloc(0x1000)
        ctr = blk + 0x40
        rel_back = ALT_BACK - (blk + 19)
        if not (-0x80000000 <= rel_back <= 0x7FFFFFFF):
            raise PatchError('跳板太远，rel32 装不下')
        stub = (b'\xa1' + struct.pack('<I', ctr)
                + b'\xff\x05' + struct.pack('<I', ctr)
                + b'\x83\xe0\x01'
                + b'\xe9' + struct.pack('<I', rel_back & 0xFFFFFFFF))
        if len(stub) != 19:
            raise PatchError('跳板长度异常 %d' % len(stub))
        if not self.proc.write(blk, stub) or not self.proc.write(ctr, b'\x00\x00\x00\x00'):
            raise PatchError('写跳板失败')
        rel = blk - (ALT_SITE + 5)
        if not (-0x80000000 <= rel <= 0x7FFFFFFF):
            raise PatchError('跳板太远')
        self._own('alt', blk)
        with self.suspended():
            self.wrv(ALT_SITE, b'\xe9' + struct.pack('<I', rel & 0xFFFFFFFF))
        self.log('  跳板 0x%08X' % blk)
        return '本次装好，行军 01/02 交替生效'

    # ---------------- soundID 表 ----------------
    def _snd_locate(self):
        """解析当前 soundID 表：表基址、字符串区、已用条数。"""
        if self.snd_tab is not None:
            return
        tab = self.u32(SND_MOV[0] + 2)
        if tab is None:
            raise PatchError('读不到语音表地址')
        self.snd_tab = tab
        self.snd_mine = (tab != SND_BASE)
        # 已用条数：从第一条追加位置往后数，遇到 path==0 停
        used = 0
        base = tab + SND_N0 * SND_SLOT
        for k in range(SND_ADD):
            d = self.rd(base + k * SND_SLOT, SND_SLOT)
            if len(d) < 4:
                break
            if struct.unpack('<I', d[:4])[0] == 0:
                break
            used += 1
        self.snd_used = used
        # 字符串区：沿用旧的就够了；没有就自己分配一块
        st = self.state.get('snd') or {}
        if st.get('sbuf'):
            self.snd_sbuf = st['sbuf']
        else:
            self.snd_sbuf = self.proc.alloc(SND_ADD * SND_STR)
            self._own('sndstr', self.snd_sbuf)
            self.state['snd'] = {'sbuf': self.snd_sbuf}
            save_json('state.json', self.state)

    def step_snd(self):
        """soundID 表扩容：整表复制到新内存，尾部加 12000 条空位。"""
        tab = self.u32(SND_MOV[0] + 2)
        if tab is None:
            raise PatchError('读不到语音表地址')
        if tab != SND_BASE:
            self.log('  语音表已扩容（0x%08X），复用' % tab)
            self._snd_locate()
            self.log('  已登记自定义条目 %d 条' % self.snd_used)
            self._adopt_entries()
            return '已扩容，复用（已登记 %d 条）' % self.snd_used

        raw = self.rd(SND_TAB0, SND_NGID * SND_SLOT)
        if len(raw) != SND_NGID * SND_SLOT:
            raise PatchError('读原语音表失败（%d 字节）' % len(raw))
        ntotal = SND_N0 + SND_ADD
        buf = bytearray(SND_PAD + (SND_BASE - SND_TAB0) + ntotal * SND_SLOT + SND_PAD)
        pren = SND_BASE - SND_TAB0
        buf[SND_PAD:SND_PAD + SND_NGID * SND_SLOT] = raw
        blk = self.proc.alloc(len(buf))
        sbuf = self.proc.alloc(SND_ADD * SND_STR)
        if not self.proc.write(blk, bytes(buf)):
            raise PatchError('写新语音表失败')
        newtab = blk + SND_PAD + pren
        newvar = newtab + 4
        nbnd = 0xC20 + SND_ADD
        nbnd2 = 0xCEC + SND_ADD

        with self.suspended():
            for va in SND_MOV:
                cur = self.rd(va, 7)
                if len(cur) < 7 or cur[0] != 0x8b or cur[1] & 0xc7 != 0x81:
                    raise PatchError('0x%08X 不是 mov esi,[ecx+disp]：%s' % (va, cur.hex(' ')))
                self.wrv(va + 2, struct.pack('<I', newtab))
            if self.rd(SND_VAR, 3) != b'\x0f\xb6\x80':
                raise PatchError('0x%08X 不是 movzx' % SND_VAR)
            self.wrv(SND_VAR + 3, struct.pack('<I', newvar))
            if self.rd(SND_BND, 2) != b'\x81\xf9':
                raise PatchError('0x%08X 不是 cmp ecx,imm32' % SND_BND)
            self.wrv(SND_BND + 2, struct.pack('<I', nbnd))
            if self.rd(SND_BND2, 2) != b'\x81\xfb':
                raise PatchError('0x%08X 不是 cmp ebx,imm32' % SND_BND2)
            self.wrv(SND_BND2 + 2, struct.pack('<I', nbnd2))

        self._own('sndtbl', blk)
        self.state['snd'] = {'sbuf': sbuf}
        save_json('state.json', self.state)
        self.snd_tab = newtab
        self.snd_sbuf = sbuf
        self.snd_used = 0
        self.snd_mine = True
        self.log('  语音表 -> 0x%08X（原 3104 + 空位 %d）' % (newtab, SND_ADD))
        self.log('  字符串区 0x%08X  %d 字节' % (sbuf, SND_ADD * SND_STR))
        self._replay_entries()
        return '本次扩容 +%d 个空位' % SND_ADD

    # ---------------- 追加语音条目 ----------------
    def entries(self):
        """当前表里已登记的自定义条目：[(gid, 相对路径, 变体数)]"""
        self._snd_locate()
        out = []
        base = self.snd_tab + SND_N0 * SND_SLOT
        for k in range(self.snd_used):
            d = self.rd(base + k * SND_SLOT, SND_SLOT)
            if len(d) < SND_SLOT:
                break
            ptr, var = struct.unpack_from('<IB', d, 0)
            if not ptr:
                break
            s = self.rd(ptr, SND_STR).split(b'\x00')[0].decode('gbk', 'replace')
            out.append((SND_GID0 + SND_N0 + k, s, var or 1))
        return out

    def _adopt_entries(self):
        """表里已有的条目（可能是别的工具登记的）收进本地清单，方便界面显示。"""
        if load_json('entries.json', None) is not None:
            return
        got = self.entries()
        if got:
            save_json('entries.json', [{'rel': s, 'var': v} for _g, s, v in got])

    def _replay_entries(self):
        data = load_json('entries.json', [])
        if not data:
            return 0
        self.add_entries([d['rel'] for d in data],
                         {d['rel']: int(d.get('var') or 1) for d in data},
                         save=False)
        return len(data)

    def add_entries(self, rels, variants=None, save=True):
        """把相对路径追加进语音表，返回 [(gid, rel, var)]。"""
        self._snd_locate()
        if self.snd_used + len(rels) > SND_ADD:
            raise PatchError('语音表空位不足：已用 %d / %d' % (self.snd_used, SND_ADD))
        variants = variants or {}
        base = self.snd_tab + SND_N0 * SND_SLOT
        out = []
        for i, rel in enumerate(rels):
            k = self.snd_used + i
            gid = SND_GID0 + SND_N0 + k
            b = rel.encode('ascii')
            if len(b) + 1 > SND_STR:
                raise PatchError('路径过长：%s' % rel)
            strp = self.snd_sbuf + k * SND_STR
            if not self.proc.write(strp, b + b'\x00' * (SND_STR - len(b))):
                raise PatchError('写路径字符串失败：%s' % rel)
            var = int(variants.get(rel, 1) or 1)
            ent = struct.pack('<IB3xII', strp, var, gid + 1, 1)
            if not self.proc.write(base + k * SND_SLOT, ent):
                raise PatchError('写语音表条目失败：%s' % rel)
            out.append((gid, rel, var))
        self.snd_used += len(rels)
        if save:
            data = load_json('entries.json', [])
            for _g, rel, var in out:
                data.append({'rel': rel, 'var': var})
            save_json('entries.json', data)
        return out

    def gid_of_rel(self, rel):
        """相对路径 -> 已登记的 gid；没有返回 None。"""
        self._snd_locate()
        want = os.path.normcase(rel.replace('/', '\\'))
        for gid, s, _v in self.entries():
            if os.path.normcase(s.replace('/', '\\')) == want:
                return gid
        return None

    def ensure_gid(self, rel, var=1):
        gid = self.gid_of_rel(rel)
        if gid is not None:
            return gid
        return self.add_entries([rel], {rel: var})[0][0]

    # ---------------- 按编号归位 ----------------
    def _orig_row(self, tag, row):
        """从原版快照取某行。取不到返回 None。

        A 表快照只有 24 行（0..23），B/C 有 45 行，所以源行基本都在里面。
        """
        from . import defaults as D
        snap = D.load()
        if not snap:
            return None
        if tag == 'A':
            return D.default_a(snap, row)
        return D.default_bc(snap, tag, row)

    def step_idmode(self):
        """把行 14..44 复制到「行号 = 编号」，并把名将的声型指过去。

        注意：声型一律**按名字**改，不按当前声型值反查 ——
        袁绍的编号 18 正好和孙坚的源行号 18 撞值，按值反查会把袁绍改成孙坚，
        那就是「孙坚说袁绍台词」那个坑。

        撞值还有第二个坑：行 18 同时是「孙坚的源行」和「袁绍的目标行」。
        边读边写时，先写 37 -> 18 再写 18 -> 365，就会把已经被袁绍覆盖的
        18 行当成孙坚的源头，孙坚从此说袁绍的话（同一进程里跑第二次必然发生，
        因为第一次已经把行 18 占掉了）。所以：
          1. 先把所有源行读进内存，再统一写（单次运行不会自污染）；
          2. 撞值的那几行（18）一律从**原版快照**取，不读实时内存，
             这样跑第几次、工具重启过几次都拿到同一份源头。
        """
        b = self.u32(B_DISP)
        c = self.u32(C_DISP)
        a = self.u32(A_DISP)
        if None in (b, c, a):
            raise PatchError('表地址读不到')
        if b == config.ORIG_B or a == config.ORIG_A:
            raise PatchError('扩容补丁还没装，不能归位')
        bcols, ccols, acols = config.B_COLS, config.C_COLS, config.ORIG_A_COLS
        bw, cw, aw = bcols * 4, ccols * 4, acols * 4
        where = {'A': (a, aw), 'B': (b, bw), 'C': (c, cw)}
        clash = set(IDMAP) & set(IDMAP.values())      # 目前就是 {18}
        rows = {}
        for tag, (base, w) in where.items():
            for src in IDMAP:
                if src in clash:
                    d = self._orig_row(tag, src)
                    if d is not None:
                        rows[(tag, src)] = bytes(struct.pack('<%di' % len(d), *d))
                        continue
                    self.log('  !! 原版快照缺失：撞值行 %d（%s 表）只能读实时内存，'
                             '这一行的源头可能已被别的名将占掉' % (src, tag))
                d = self.rd(base + src * w, w)
                if len(d) != w:
                    raise PatchError('读 %s 表行 %d 失败' % (tag, src))
                rows[(tag, src)] = d
        moved = 0
        with self.suspended():
            for src, dst in IDMAP.items():
                for tag, (base, w) in where.items():
                    self.wrv(base + dst * w, rows[(tag, src)])
                moved += 1
        n = self.assign_voices()
        self.log('  归位 %d 行，声型改写 %d 条' % (moved, n))
        return '归位 %d 行，声型改写 %d 条' % (moved, n)

    def assign_voices(self, extra=None):
        """把声型按名字指到目标行。extra: {姓名: 行号}（用户绑定优先）。"""
        mapping = {}
        for src, num in IDMAP.items():
            nm = IDMAP_NAME.get(src)
            if nm:
                mapping[nm] = num
        mapping.update(self.byid_map())
        mapping.update(extra or {})
        base, gens = G.load_all(self.proc)
        todo = []
        for g in gens:
            if not g.name or g.name not in mapping:
                continue
            want = int(mapping[g.name])
            if g.row != want:
                todo.append((g.index, g.name, want))
        if not todo:
            return 0
        changed = 0
        with self.suspended():
            for idx, nm, want in todo:
                rec = bytearray(self.proc.read(base + idx * config.WJ_STRIDE, config.WJ_STRIDE)
                                or b'\x00' * config.WJ_STRIDE)
                G.set_snd_of(rec, want)
                off = config.WJ_SND
                if self.wrv(base + idx * config.WJ_STRIDE + off, bytes(rec[off:off + 2])):
                    changed += 1
        return changed

    # ---------------- 按名字重定向 ----------------
    def byid_raw(self):
        """原始登记表：{姓名: {'slot': 46, 'q0': ..., 'q1': ...}}。

        兼容旧格式（值只有一个 int）。q0/q1 是武将记录开头 8 字节的姓名字块，
        存下来之后重放就不必依赖「这个武将此刻在不在表里」——
        自建武将没读档时不在表里，以前会整条跳过，读档后语音变回通用音。
        """
        raw = load_json('byid.json', {}) or {}
        out = {}
        for k, v in raw.items():
            if isinstance(v, dict):
                out[k] = {'slot': int(v.get('slot', 0)),
                          'q0': int(v.get('q0', 0)),
                          'q1': int(v.get('q1', 0))}
            else:
                out[k] = {'slot': int(v), 'q0': 0, 'q1': 0}
        return out

    def byid_map(self):
        """{姓名: 槽位}，给 assign_voices / 界面用。"""
        return {k: v['slot'] for k, v in self.byid_raw().items()}

    def _byid_stub(self, blk):
        """生成跳板机器码（逐字节对应 S12Voice/s12byid.py 的 build）。"""
        tbl = blk + BYID_TBL_OFF
        ctr = blk + BYID_CTR_OFF
        code = bytearray()
        fix = []
        labels = {}

        def emit(b):
            code.extend(b)

        def jcc8(op, label):
            emit(bytes([op, 0x00]))
            fix.append((len(code) - 1, label))

        def jmp8(label):
            emit(b'\xeb\x00')
            fix.append((len(code) - 1, label))

        def jmp_abs(target):
            emit(b'\xe9' + struct.pack('<I', (target - (blk + len(code) + 5)) & 0xFFFFFFFF))

        emit(b'\x52')                                   # push edx
        emit(b'\x51')                                   # push ecx
        emit(b'\x8b\x50\x04')                           # mov edx,[eax+4]
        emit(b'\x85\xd2')                               # test edx,edx
        jcc8(0x74, 'orig')                              # jz orig
        emit(b'\xb9' + struct.pack('<I', tbl))          # mov ecx,tbl
        labels['loop'] = len(code)
        emit(b'\x8b\x01')                               # mov eax,[ecx]
        emit(b'\x85\xc0')
        jcc8(0x74, 'orig')
        emit(b'\x3b\x02')                               # cmp eax,[edx]
        jcc8(0x75, 'try2')
        emit(b'\x8b\x41\x04')                           # mov eax,[ecx+4]
        emit(b'\x3b\x42\x04')                           # cmp eax,[edx+4]
        jcc8(0x74, 'hit')
        labels['try2'] = len(code)
        emit(b'\x8b\x01')
        emit(b'\x3b\x42\x04')
        jcc8(0x75, 'next')
        emit(b'\x8b\x41\x04')
        emit(b'\x3b\x42\x08')
        jcc8(0x74, 'hit')
        labels['next'] = len(code)
        emit(b'\x83\xc1\x0c')                           # add ecx,12
        jmp8('loop')
        labels['hit'] = len(code)
        emit(b'\xff\x05' + struct.pack('<I', ctr))      # inc dword [ctr]
        emit(b'\x8b\x41\x08')                           # mov eax,[ecx+8]
        emit(b'\x59')                                   # pop ecx
        emit(b'\x5a')                                   # pop edx
        jmp_abs(BYID_HIT)
        labels['orig'] = len(code)
        emit(b'\x8b\x82\xe0\x00\x00\x00')               # mov eax,[edx+0xe0]
        emit(b'\x59')
        emit(b'\x5a')
        jmp_abs(BYID_BACK)
        for pos, lab in fix:
            off = labels[lab] - (pos + 1)
            if not -128 <= off <= 127:
                raise PatchError('跳板短跳超范围 %s' % lab)
            code[pos] = off & 0xFF
        return bytes(code), tbl, ctr

    def _byid_tbl_addr(self):
        """当前 hook 的表地址。已装就顺着跳转找，没装返回 None。"""
        d = self.rd(BYID_SITE, 5)
        if d[:1] != b'\xe9':
            return None
        blk = BYID_SITE + 5 + struct.unpack('<i', d[1:5])[0]
        # 跳板开头：52 51 8B 50 04 ... B9 <tbl>
        probe = self.rd(blk, 0x40)
        i = probe.find(b'\xb9')
        if i < 0 or len(probe) < i + 5:
            return None
        tbl = struct.unpack('<I', probe[i + 1:i + 5])[0]
        if tbl < blk or tbl > blk + 0x1000:
            return None
        return tbl

    def step_byid(self):
        """按名字重定向的 hook：命中表项就直接返回槽位。"""
        tbl = self._byid_tbl_addr()
        if tbl is not None:
            self.state['byid_tbl'] = tbl
            save_json('state.json', self.state)
            self.log('  名字重定向已装（表 0x%08X），重放 %d 条' % (tbl, len(self.byid_map())))
            self.byid_replay(tbl)
            return '已装，重放 %d 条名字重定向' % len(self.byid_map())
        cur = self.rd(BYID_SITE, 9)
        if cur != BYID_ORIG:
            raise PatchError('0x%08X 不是预期原版字节：%s' % (BYID_SITE, cur.hex(' ')))
        blk = self.proc.alloc(0x1000)
        stub, tbl, ctr = self._byid_stub(blk)
        if not self.proc.write(blk, stub):
            raise PatchError('写名字跳板失败')
        if not self.proc.write(tbl, b'\x00' * (BYID_MAX * BYID_ENTRY)):
            raise PatchError('清空名字表失败')
        rel = blk - (BYID_SITE + 5)
        if not (-0x80000000 <= rel <= 0x7FFFFFFF):
            raise PatchError('跳板太远')
        patch = b'\xe9' + struct.pack('<I', rel & 0xFFFFFFFF) + b'\x90' * 4
        self._own('byid', blk)
        self.state['byid_tbl'] = tbl
        save_json('state.json', self.state)
        with self.suspended():
            self.wrv(BYID_SITE, patch)
        self.log('  跳板 0x%08X  表 0x%08X' % (blk, tbl))
        self.byid_replay(tbl)
        return '本次装好，重放 %d 条名字重定向' % len(self.byid_map())

    def _byid_entries(self, tbl):
        raw = self.rd(tbl, BYID_MAX * BYID_ENTRY)
        out = []
        for k in range(BYID_MAX):
            o = k * BYID_ENTRY
            if len(raw) < o + BYID_ENTRY:
                break
            q0, q1, slot = struct.unpack('<III', raw[o:o + BYID_ENTRY])
            if q0 == 0 and q1 == 0:
                break
            out.append((q0, q1, slot))
        return out

    def byid_replay(self, tbl=None):
        """把「姓名 -> 槽位」写进运行时表。"""
        tbl = tbl or self.state.get('byid_tbl') or self._byid_tbl_addr()
        if not tbl:
            return 0
        cfg = self.byid_raw()
        if not cfg:
            return 0
        base, gens = G.load_all(self.proc)
        by_name = {}
        for g in gens:
            if g.name:
                by_name.setdefault(g.name, []).append(g.index)
        entries = []
        dirty = False
        for nm, ent in cfg.items():
            slot = ent['slot']
            idxs = by_name.get(nm)
            if idxs:
                # 表里能找到：直接从记录里取最新的名字块，顺手更新缓存
                i = idxs[0]
                raw = self.rd(base + i * config.WJ_STRIDE, 8)
                if len(raw) != 8:
                    continue
                q0, q1 = struct.unpack('<II', raw)
                if (q0, q1) != (ent['q0'], ent['q1']):
                    ent['q0'], ent['q1'] = q0, q1
                    dirty = True
            elif ent['q0'] or ent['q1']:
                # 表里暂时找不到（还没读档 / 不在这个剧本）：用上次记下的名字块
                q0, q1 = ent['q0'], ent['q1']
                self.log('  「%s」不在当前武将表里，按上次记下的名字块写入' % nm)
            else:
                self.log('  「%s」不在当前武将表里，也没有名字块缓存，跳过' % nm)
                continue
            entries.append((q0, q1, int(slot)))
        buf = bytearray(BYID_MAX * BYID_ENTRY)
        for k, (q0, q1, slot) in enumerate(entries[:BYID_MAX]):
            buf[k * BYID_ENTRY:(k + 1) * BYID_ENTRY] = struct.pack('<III', q0, q1, slot)
        if not self.proc.write(tbl, bytes(buf)):
            raise PatchError('写名字表失败 0x%08X' % tbl)
        if dirty:
            save_json('byid.json', cfg)
        return len(entries)

    def byid_add(self, name, slot):
        cfg = self.byid_raw()
        ent = cfg.get(name) or {'slot': 0, 'q0': 0, 'q1': 0}
        ent['slot'] = int(slot)
        # 能读到记录就把名字块一起记下来，以后重放不依赖武将是否在表里
        found = False
        try:
            base, gens = G.load_all(self.proc)
            for g in gens:
                if g.name == name:
                    raw = self.rd(base + g.index * config.WJ_STRIDE, 8)
                    if len(raw) == 8:
                        ent['q0'], ent['q1'] = struct.unpack('<II', raw)
                        found = True
                    break
        except Exception:
            pass
        if not found:
            # 武将本局没加载：名字块直接从 MakeData.s12 里取。
            # 少了这一步，绑定时缓存是 0/0，等武将真出现时跳板比对不上，
            # 表现就是「主菜单里绑了语音包，进剧本却还是通用音」。
            try:
                from . import makedata
                blk = makedata.name_block(name)
                if blk:
                    ent['q0'], ent['q1'] = blk
            except Exception:
                pass
        cfg[name] = ent
        save_json('byid.json', cfg)
        tbl = self.state.get('byid_tbl') or self._byid_tbl_addr()
        if tbl:
            self.byid_replay(tbl)
        return self.byid_map()

    # ---------------- 技能语音轮流播放 ----------------
    def _spc_stub(self, blk, off, back_va, snd_reg, src_slot, probe=False,
                  ctr_va=None):
        """生成一段跳板。进入时 eax=类型、edx=声型（与原 call 的参数一致）。

        snd_reg  声型所在的寄存器（'ebx' 主路径 / 'esi' 备用路径）
        src_slot 取模源放哪：('reg', 'esi') 直接覆盖 esi；
                 ('stack', 8) 写 [ebp+8]（备用路径取模源在栈参数里）
        ctr_va   计数器数组基址（每条路径各一套，互不干扰）
        probe    诊断用：顺手把调用次数 / 行号 / 类型 / 变体数 / 取值记到探针区，
                 不改任何行为。

        注意 `bt [disp32], reg` 的编码：ModRM 的 r/m 必须是 101（disp32），
        绝不能带 SIB —— 带 SIB 时 index 又加了一遍行号，实际测到的是
        「位图基址 + 行号」处的位，行永远判为未启用（0x1109 踩过这个坑）。
        """
        base = blk + off
        flag = blk + SPC_FLAG_OFF
        mp = blk + SPC_MAP_OFF
        ctr = blk + SPC_CTR_OFF if ctr_va is None else ctr_va
        code = bytearray()
        fix = []
        labels = {}

        def emit(b):
            code.extend(b)

        def jcc8(op, label):
            emit(bytes([op, 0x00]))
            fix.append((len(code) - 1, label))

        def stage(n):
            if probe:
                emit(b'\xc6\x05' + struct.pack('<I', blk + SPC_PROBE_STAGE) + bytes([n]))

        if probe:
            hits = blk + SPC_PROBE_HITS + (0 if snd_reg == 'ebx' else 4)
            emit(b'\xff\x05' + struct.pack('<I', hits))          # inc [hits]
            if snd_reg == 'ebx':
                emit(b'\x89\x1d' + struct.pack('<I', blk + SPC_PROBE_ROW))
            else:
                emit(b'\x89\x35' + struct.pack('<I', blk + SPC_PROBE_ROW))
            emit(b'\xa3' + struct.pack('<I', blk + SPC_PROBE_TYPE))  # mov [type],eax
            stage(1)
        emit(b'\x51')                                    # push ecx
        emit(b'\x52')                                    # push edx
        emit(b'\xe8' + struct.pack('<i', 0x5499C0 - (base + len(code) + 5)))
        emit(b'\x89\xc2')                                # mov edx,eax（变体数）
        if probe:
            emit(b'\x89\x15' + struct.pack('<I', blk + SPC_PROBE_CNT))
        emit(b'\x83\x3d' + struct.pack('<I', flag) + b'\x00')   # cmp [flag],0
        jcc8(0x74, 'out')                                # je out（开关关着）
        stage(2)
        # 行号越界保护：位图只有 1024 位，行号超了会读到别处的字节
        if snd_reg == 'ebx':
            emit(b'\x81\xfb' + struct.pack('<I', 1024))          # cmp ebx,1024
            jcc8(0x73, 'out')                            # jae out
            emit(b'\x0f\xa3\x1d' + struct.pack('<I', mp))        # bt [map],ebx
        else:
            emit(b'\x81\xfe' + struct.pack('<I', 1024))          # cmp esi,1024
            jcc8(0x73, 'out')                            # jae out
            emit(b'\x0f\xa3\x35' + struct.pack('<I', mp))        # bt [map],esi
        jcc8(0x73, 'out')                                # jnc out（行没启用）
        stage(3)
        emit(b'\x83\xfa\x02')                            # cmp edx,2
        jcc8(0x7c, 'out')                                # jl out（只有 1 条，轮不起来）
        stage(4)
        # ecx 在入口已压栈，这里放心当临时寄存器用（出口会还原）
        emit(b'\x89\xd9' if snd_reg == 'ebx' else b'\x89\xf1')   # mov ecx,reg
        emit(b'\x8b\x04\x8d' + struct.pack('<I', ctr))   # mov eax,[ecx*4+ctr]
        if probe:
            emit(b'\xa3' + struct.pack('<I', blk + SPC_PROBE_VAL))
        emit(b'\xff\x04\x8d' + struct.pack('<I', ctr))   # inc dword [ecx*4+ctr]
        stage(5)
        if src_slot[0] == 'reg':
            emit(b'\x89\xc6')                            # mov esi,eax
        else:
            emit(b'\x89\x45\x08')                        # mov [ebp+8],eax
        labels['out'] = len(code)
        emit(b'\x89\xd0')                                # mov eax,edx（还原返回值）
        emit(b'\x5a')                                    # pop edx
        emit(b'\x59')                                    # pop ecx
        emit(b'\xe9' + struct.pack('<i', back_va - (base + len(code) + 5)))
        for pos, lab in fix:
            rel = labels[lab] - (pos + 1)
            if not -128 <= rel <= 127:
                raise PatchError('轮播跳板短跳超范围 %s' % lab)
            code[pos] = rel & 0xFF
        return bytes(code)

    def spcycle_blk(self):
        """已装就顺 jmp 找到跳板块地址，没装返回 None。"""
        d = self.rd(SPC_MAIN, 5)
        if len(d) != 5 or d[:1] != b'\xe9':
            return None
        blk = SPC_MAIN + 5 + struct.unpack('<i', d[1:5])[0]
        if not (0x10000 < blk < 0x80000000):
            return None
        return blk

    def step_spcycle(self):
        """装两处跳板并按持久配置启用。开关数据全在跳板块里，切换不动代码。"""
        blk = self.spcycle_blk()
        if blk is not None:
            ver = self.u32(blk + SPC_VER_OFF)
            if ver == SPC_LAYOUT:
                self.log('  轮播跳板已装（0x%08X，布局 v%d），复用' % (blk, ver))
                return '已装，复用 0x%08X' % blk
            # 旧布局（v1 单计数器 + bt 编码有误）：先把钩子摘掉、放掉旧块，重装
            self.log('  轮播跳板是旧布局 v%s，重装' % ver)
            with self.suspended():
                for va, orig in ((SPC_MAIN, SPC_MAIN_ORIG), (SPC_ALT, SPC_ALT_ORIG)):
                    if self.rd(va, 5)[:1] == b'\xe9':
                        self.proc.write(va, orig)
            try:
                self.proc.free(blk)
            except Exception:
                pass
        for va, orig, name in ((SPC_MAIN, SPC_MAIN_ORIG, '主路径'),
                                (SPC_ALT, SPC_ALT_ORIG, '备用路径')):
            cur = self.rd(va, 5)
            if cur != orig:
                raise PatchError('0x%08X（%s）不是预期原版字节：%s'
                                 % (va, name, cur.hex(' ')))
        blk = self.proc.alloc(SPC_BLK_SIZE)
        stub_main = self._spc_stub(blk, 0, SPC_MAIN_BACK, 'ebx', ('reg', 'esi'),
                                   ctr_va=blk + SPC_CTR_OFF)
        stub_alt = self._spc_stub(blk, SPC_ALT_STUB, SPC_ALT_BACK, 'esi', ('stack', 8),
                                  ctr_va=blk + SPC_CTR_ALT_OFF)
        if not self.proc.write(blk, stub_main) or \
                not self.proc.write(blk + SPC_ALT_STUB, stub_alt):
            raise PatchError('写轮播跳板失败')
        if not self.proc.write(blk + SPC_VER_OFF, struct.pack('<I', SPC_LAYOUT)) or \
                not self.proc.write(blk + SPC_FLAG_OFF, b'\x00' * 4) or \
                not self.proc.write(blk + SPC_MAP_OFF, b'\x00' * 128) or \
                not self.proc.write(blk + SPC_CTR_OFF, b'\x00' * 4096) or \
                not self.proc.write(blk + SPC_CTR_ALT_OFF, b'\x00' * 4096):
            raise PatchError('写轮播数据区失败')
        self._own('spcycle', blk)
        with self.suspended():
            self.wrv(SPC_MAIN, b'\xe9' + struct.pack('<i', blk - (SPC_MAIN + 5)))
            self.wrv(SPC_ALT, b'\xe9' + struct.pack(
                '<i', (blk + SPC_ALT_STUB) - (SPC_ALT + 5)))
        self.log('  轮播跳板 0x%08X（默认关闭，勾选后生效）' % blk)
        return '已装（默认关闭）'

    def spcycle_set(self, rows):
        """写开关 / 启用位图 / 清计数器。rows 为空集合 = 全部回到原版行为。"""
        blk = self.spcycle_blk()
        if blk is None:
            raise PatchError('轮播跳板未安装，请先「一键安装全部补丁」')
        mp = bytearray(128)
        for r in rows:
            if 0 <= r < 1024:
                mp[r >> 3] |= 1 << (r & 7)
        with self.suspended():
            if rows:
                self.proc.write(blk + SPC_MAP_OFF, bytes(mp))
                self.proc.write(blk + SPC_CTR_OFF, b'\x00' * 4096)
                self.proc.write(blk + SPC_CTR_ALT_OFF, b'\x00' * 4096)
                self.wrv(blk + SPC_FLAG_OFF, struct.pack('<I', 1))
            else:
                # 先关开关再清位图：挂着的时候不会有线程去读位图
                self.wrv(blk + SPC_FLAG_OFF, struct.pack('<I', 0))
                self.proc.write(blk + SPC_MAP_OFF, b'\x00' * 128)

    def _spcycle_rows(self):
        """候选行 = 语音包显式槽位行（sptab.json explicit 的键）。"""
        data = load_json('sptab.json', {}) or {}
        return sorted(int(k) for k in (data.get('explicit') or {}))

    def _sp_variants_of_slot(self, slot):
        """槽位行的编号拥有的 B_SP 全部变体 gid（按 01..05 排序）。

        编号从该行已登记的组 ID 反查文件名得到，因此只对「语音包装过」的
        行有效 —— 这正好就是「使用非游戏内置语音」的武将。
        """
        data = load_json('sptab.json', {}) or {}
        explicit = {int(k): [int(x) for x in v]
                    for k, v in (data.get('explicit') or {}).items()}
        gids10 = explicit.get(slot) or []
        db = sounddb.SoundDB(self.proc)
        num_text = None
        for g in gids10:
            if g and g > 0:
                fn = db.file_of(g)
                prefix, num, _v = sounddb.split_name_text(fn or '')
                if prefix == 'B_SP' and num:
                    num_text = num
                    break
        if not num_text:
            return []
        out = []
        for var in range(1, 6):
            fn = 'B_SP_%s_%02d.g1l' % (num_text, var)
            if not os.path.exists(os.path.join(config.voice_dir('Battle'), fn)):
                continue
            gid = self.ensure_gid('SND\\VOICE\\Battle\\' + fn)
            if gid:
                out.append(gid)
        return out

    def _sp_fill_row(self, slot, gids):
        """把一行的 10 类型 x 前 N 个变体位填成同一序列（其余 -1）。"""
        ptrs = self.sp_ptrs()
        with self.suspended():
            for k in range(SP_TYPES):
                vals = [gids[j] if j < len(gids) else -1 for j in range(SP_COLS)]
                self.wrv(ptrs[k] + slot * SP_COLS * 4,
                         struct.pack('<%di' % SP_COLS, *vals))

    def _spcycle_disk_variants(self):
        """磁盘扫描：{编号: [B_SP_编号_01..05 的 gid]}，只留 >= 2 条的。

        内置编号（如 403 张角）不走 sptab.explicit 的槽位行，但用「编号语音
        文件」补了多条 B_SP 之后一样该轮播；原版内置语音每类型只有一条，
        且这里只认 voice_edit.json 里工具动过 B_SP 的编号，所以「游戏内置
        语音不受影响」仍成立（984..997 通用声线自带 10 条也不会被填池）。
        """
        out = {}
        edited = set()
        try:
            with open(os.path.join(config.DATA_DIR, 'voice_edit.json'),
                      encoding='utf-8') as f:
                rec = (json.load(f) or {}).get('items') or {}
            for fn, info in rec.items():
                if str(fn).upper().startswith('B_SP_'):
                    n = number.to_int(info.get('num'), -1)
                    if n >= 0:
                        edited.add(n)
        except Exception:
            pass
        by_num = {}
        try:
            files = os.listdir(config.voice_dir('Battle'))
        except OSError:
            return out
        for fn in files:
            m = re.match(r'^B_SP_(\d+)_(\d+)\.g1l$', fn, re.I)
            if m:
                by_num.setdefault(m.group(1), []).append((int(m.group(2)), fn))
        for num, seq in by_num.items():
            if number.to_int(num, -1) not in edited:
                continue
            db = sounddb.SoundDB(self.proc)
            gids = []
            for _var, fn in sorted(seq):
                # 先查全表（原版区也有），ensure_gid 只看扩展区，直接调会
                # 把原版已有的文件重复登记成第二个 gid（曾让 01 播两次）
                gid = db.gid_of(fn)
                if gid is None:
                    gid = self.ensure_gid('SND\\VOICE\\Battle\\' + fn)
                if gid:
                    gids.append(gid)
            if len(gids) >= 2:
                out[num] = gids
        return out

    def _spcycle_num_rows(self, variants):
        """编号 -> 内存行；已在 explicit 的槽位行交给老逻辑，这里只补编号行。"""
        if not variants:
            return {}
        from . import collect
        st = collect.Studio(readonly=True)
        explicit = set(self._spcycle_rows())
        out = {}
        for num, gids in variants.items():
            row = st.source_row(num)
            if row is None or row >= 1024 or row in explicit:
                continue
            out[row] = (num, gids)
        return out

    def _sp_fill_num_row(self, row, gids):
        """编号行填池：变体 0 用 user_mods 的最终值，其余填同编号别的文件。

        关键在「最终值」：apply_user() 里 step_sptab_map 会先把变体 0 写成
        借用行/显式行的值，spcycle_fill 在它之后，apply_mods 又排在 spcycle
        之后把 user_mods 盖回来。若填池按当时的内存值排序列，重放完变体 0
        一换，序列里就会重复一条、缺一条（实测 13 处漂移）。直接读
        user_mods 里这一格的目标 gid，填池和重放的结果就完全一致。
        """
        from . import mods as MOD
        cells = MOD.Mods().cells
        ptrs = self.sp_ptrs()
        with self.suspended():
            for k in range(SP_TYPES):
                cur = self.sp_row(k, row) or [-1] * SP_COLS
                want = cells.get(MOD._key('SP', row, 0, k, 0))
                first = int(want) if want else (cur[0] if cur[0] > 0 else gids[0])
                pool = [g for g in gids if g != first]
                vals = [first] + [(pool[j - 1] if j - 1 < len(pool) else -1)
                                  for j in range(1, SP_COLS)]
                self.wrv(ptrs[k] + row * SP_COLS * 4,
                         struct.pack('<%di' % SP_COLS, *vals))

    def spcycle_fill(self):
        """开启轮播：填满启用行的变体池并打开开关。返回 [(行, 变体数)]。"""
        if self.spcycle_blk() is None:
            self.step_spcycle()
        rows = []
        for slot in self._spcycle_rows():
            gids = self._sp_variants_of_slot(slot)
            if len(gids) >= 2:
                self._sp_fill_row(slot, gids)
                rows.append((slot, len(gids)))
            else:
                self.log('  槽位 %d 的语音包只有 %d 条技能语音，无需轮流'
                         % (slot, len(gids)))
        # 内置编号行（403 张角等）：磁盘上补了多条战法语音就一起轮流
        for row, (num, gids) in sorted(
                self._spcycle_num_rows(self._spcycle_disk_variants()).items()):
            self._sp_fill_num_row(row, gids)
            rows.append((row, len(gids)))
            self.log('  编号 %s（行 %d）有 %d 条技能语音，加入轮流'
                     % (num, row, len(gids)))
        self.spcycle_set([r for r, _n in rows])
        save_json('spcycle.json', {'on': True})
        self.log('  技能语音轮流播放：启用 %d 行' % len(rows))
        return rows

    def spcycle_restore(self):
        """关闭轮播：启用行恢复成「每类型固定一条」（explicit 原样重放 /
        编号行清掉轮播填的变体 1..4）。"""
        data = load_json('sptab.json', {}) or {}
        explicit = {int(k): [int(x) for x in v]
                    for k, v in (data.get('explicit') or {}).items()}
        num_rows = self._spcycle_num_rows(self._spcycle_disk_variants())
        ptrs = self.sp_ptrs()
        with self.suspended():
            for slot, gids in explicit.items():
                if not (0 <= slot < SP_ROWS):
                    continue
                for k in range(SP_TYPES):
                    v = gids[k] if k < len(gids) else -1
                    self.wrv(ptrs[k] + slot * SP_COLS * 4,
                             struct.pack('<%di' % SP_COLS, v, -1, -1, -1, -1))
            # 编号行只清掉轮播填进去的变体 1..4，变体 0 保持补链 / 微调结果
            for row in num_rows:
                for k in range(SP_TYPES):
                    cur = self.sp_row(k, row) or [-1] * SP_COLS
                    self.wrv(ptrs[k] + row * SP_COLS * 4,
                             struct.pack('<%di' % SP_COLS,
                                         cur[0], -1, -1, -1, -1))
        blk = self.spcycle_blk()
        if blk is not None:
            self.spcycle_set([])
        save_json('spcycle.json', {'on': False})
        return len(explicit) + len(num_rows)

    # ---------------- 安装 / 重放 ----------------
    STEPS = (
        ('shr', '声型取值无符号化', 'step_shr'),
        ('bc', '战斗/单挑表扩容', 'step_bc'),
        ('splim', '战法语音上限解除', 'step_splim'),
        ('sptab', '战法组表扩容', 'step_sptab'),
        ('wide', '声型 10 位 + 内政表重建', 'step_wide'),
        ('fold', '内政表固化折回结果', 'step_fold'),
        ('afix', '内政表绕过折回表', 'step_afix'),
        ('sndtab', '语音表扩容', 'step_snd'),
        ('idmode', '按编号归位', 'step_idmode'),
        ('alt', '行军语音交替', 'step_alt'),
        ('byid', '按名字重定向', 'step_byid'),
        ('spcycle', '技能语音轮流播放挂钩', 'step_spcycle'),
    )

    def install_all(self, only_missing=False, log=None):
        """按依赖顺序装补丁。返回 [(key, ok, msg)]。"""
        out = []
        for key, label, fn in self.STEPS:
            if only_missing and key in self._ok_keys():
                out.append((key, True, '已装，跳过'))
                continue
            try:
                self.log('【%s】%s' % (key, label))
                r = getattr(self, fn)()
                msg = ('%s/%s' % r) if isinstance(r, tuple) else str(r)
                out.append((key, True, msg))
            except PatchError as e:
                self.log('  !! %s' % e)
                out.append((key, False, str(e)))
                break
            except Exception as e:
                self.log('  !! %s: %s' % (type(e).__name__, e))
                out.append((key, False, '%s: %s' % (type(e).__name__, e)))
                break
        return out

    def _ok_keys(self):
        return {s['key'] for s in self.status() if s['state'] == 'ok'}

    def apply_user(self, log=None):
        """补丁装好后重放用户配置：语音条目、技能组表、槽位行、声型指派。"""
        out = []
        self._snd_locate()
        try:
            if self.snd_mine and self.snd_used == 0:
                n = self._replay_entries()
                out.append(('entries', True, '重放 %d 条语音登记' % n))
            self.step_sptab_map()
            out.append(('sptab', True, '技能组表映射已重放'))
        except Exception as e:
            out.append(('sptab', False, str(e)))
        # 槽位行的 A/B/C 格：sptab 只管技能组表，这三张表没人管，
        # 重启游戏后槽位行变回空，语音包等于白装。
        try:
            n = self.step_slotrows()
            if n:
                out.append(('slotrows', True, '槽位行重放 %d 个' % n))
        except Exception as e:
            out.append(('slotrows', False, str(e)))
        try:
            n = self.assign_voices()
            out.append(('voice', True, '声型改写 %d 条' % n))
        except Exception as e:
            out.append(('voice', False, str(e)))
        # 名字重定向必须一起重放：自建武将的声型是 0，全靠这张表指到槽位，
        # 只写声型的话读档后又会被存档里的 0 盖回去。
        try:
            if self._byid_tbl_addr():
                n = self.byid_replay()
                out.append(('byid', True, '名字重定向 %d 条' % n))
            else:
                out.append(('byid', False, '名字重定向跳板还没装'))
        except Exception as e:
            out.append(('byid', False, str(e)))
        # 技能语音轮流播放：sptab 的 explicit 重放会把变体池冲回单条，
        # 所以开着轮播的话必须在它之后再填一遍池、再点亮开关。
        try:
            if (load_json('spcycle.json', {}) or {}).get('on'):
                rows = self.spcycle_fill()
                out.append(('spcycle', True, '技能语音轮流播放 %d 行' % len(rows)))
            elif self.spcycle_blk() is not None:
                self.spcycle_set([])
                out.append(('spcycle', True, '轮播开关为关（原版行为）'))
        except Exception as e:
            out.append(('spcycle', False, str(e)))
        # 最后一步：把用户逐格改过的格子（user_mods.json）盖回去。
        #   · 必须排在 step_slotrows 之后 —— 槽位行重放写的是「底子」，
        #     用户后来一格格换掉的语音不在 slotrows.json 里，顺序反了就全被冲掉；
        #   · 也必须排在 spcycle 之后 —— 轮播会把槽位行 10 个类型的变体位
        #     整行重填成语音包编号的 01..05，用户单独改过的那几格会被覆盖。
        # 漏了这一步，读档一次、守护自动重放一次，微调就全退回初始值，
        # 现象正是「改了半天，进游戏还是原来的」。
        try:
            n, skipped = self.apply_mods()
            if n or skipped:
                out.append(('mods', True, '逐格改动写回 %d 处%s'
                            % (n, ('（跳过 %d 处）' % len(skipped)) if skipped else '')))
        except Exception as e:
            out.append(('mods', False, str(e)))
        return out

    # ---------------- 战法组表映射 ----------------
    def sp_ptrs(self):
        return [self.u32(0x1E85934 + k * 4) for k in range(SP_TYPES)]

    def sp_row(self, k, row):
        p = self.sp_ptrs()[k]
        d = self.rd(p + row * SP_COLS * 4, SP_COLS * 4)
        if len(d) != SP_COLS * 4:
            return None
        return list(struct.unpack('<5i', d))

    def sp_set_row(self, row, gids):
        """把某行 10 个类型各写一个组ID（其余变体位清 -1）。"""
        ptrs = self.sp_ptrs()
        with self.suspended():
            for k in range(SP_TYPES):
                v = gids[k] if k < len(gids) else -1
                self.wrv(ptrs[k] + row * SP_COLS * 4,
                         struct.pack('<5i', v, -1, -1, -1, -1))

    def step_sptab_map(self):
        """重放技能组表映射：31 位名将借回源行 + 用户槽位的显式行。"""
        data = load_json('sptab.json', {}) or {}
        borrow = {int(k): int(v) for k, v in (data.get('borrow') or {}).items()}
        explicit = {int(k): list(v) for k, v in (data.get('explicit') or {}).items()}
        ptrs = self.sp_ptrs()
        if any(p is None for p in ptrs):
            raise PatchError('战法组表指针读不到')
        cols = SP_COLS
        with self.suspended():
            for dst, src in borrow.items():
                if not (0 <= dst < SP_ROWS and 0 <= src < SP_ROWS0):
                    continue
                for k in range(SP_TYPES):
                    row = self.rd(config.SP_ORIG_PTRS[k] + src * cols * 4, cols * 4)
                    if len(row) == cols * 4:
                        self.proc.write(ptrs[k] + dst * cols * 4, row)
            for row, gids in explicit.items():
                if not (0 <= row < SP_ROWS):
                    continue
                for k in range(SP_TYPES):
                    v = gids[k] if k < len(gids) else -1
                    self.proc.write(ptrs[k] + row * cols * 4,
                                    struct.pack('<5i', v, -1, -1, -1, -1))
        self.log('  技能组表：借用 %d 行，显式 %d 行' % (len(borrow), len(explicit)))
        return len(borrow) + len(explicit)

    def sptab_save(self, borrow=None, explicit=None):
        data = load_json('sptab.json', {}) or {}
        if borrow is not None:
            data['borrow'] = {str(k): int(v) for k, v in borrow.items()}
        if explicit is not None:
            data['explicit'] = {str(k): [int(x) for x in v] for k, v in explicit.items()}
        save_json('sptab.json', data)
        return data

    # ---------------- 语音包槽位行（A/B/C）----------------
    def slotrows_save(self, rows=None):
        """记录槽位的 A/B/C 行，重启游戏后由 apply_user -> step_slotrows 重放。

        {槽位: {'A': [44 个 gid], 'B': [12 个], 'C': [12 个]}}。
        Binder 绑定/换号后自动记；用户在弹窗里逐格改的由 user_mods 记，
        重放顺序：先槽位行（底子）后 user_mods（微调），互不打架。
        """
        data = load_json('slotrows.json', {}) or {}
        if rows is not None:
            for k, v in rows.items():
                data[str(k)] = {t: [int(x) for x in (v.get(t) or [])]
                                for t in ('A', 'B', 'C')}
            save_json('slotrows.json', data)
        return data

    def step_slotrows(self):
        """把 slotrows.json 里记的 A/B/C 行写回内存（幂等）。"""
        data = load_json('slotrows.json', {}) or {}
        if not data:
            return 0
        where = {'A': (self.u32(A_DISP), config.ORIG_A_COLS),
                 'B': (self.u32(B_DISP), config.B_COLS),
                 'C': (self.u32(C_DISP), config.C_COLS)}
        if any(base is None for base, _w in where.values()):
            raise PatchError('表地址读不到')
        if where['A'][0] == config.ORIG_A or where['B'][0] == config.ORIG_B:
            # 表还没扩容，槽位行根本放不下，写了就是越界砸别人
            return 0
        n = 0
        with self.suspended():
            for slot, cells in data.items():
                slot = int(slot)
                for tag, (base, cols) in where.items():
                    vals = (cells or {}).get(tag) or []
                    if len(vals) != cols or not (45 <= slot < SP_ROWS):
                        continue
                    self.proc.write(base + slot * cols * 4,
                                    struct.pack('<%di' % cols, *vals))
                n += 1
        self.log('  槽位行：重放 %d 个槽位' % n)
        return n

    def apply_mods(self):
        """把用户逐格改过的格子（data/user_mods.json）写回内存。

        `step_slotrows` 重放的是槽位「底子」，用户在详情窗里后来一格格
        换掉的语音不在 slotrows.json 里，只能从 user_mods.json 补。
        以前只有主窗口「连接」时才应用一次 mods，读档守护、补丁窗口的
        重放都漏了这一步 —— 于是每读一次档，槽位行就被底子盖回去，
        用户看着就是「改了个诸葛亮才生效，改杨逊永远没动静」。

        gid 有效性用 soundID 表条目的路径指针判断：跨进程/换版本后
        越界的 gid 指针是 0，写进表里游戏会读到空文件名。
        """
        from . import mods as MOD
        from . import tables as TB
        cells = MOD.Mods().cells
        if not cells:
            return 0, []
        self._snd_locate()
        tab = self.snd_tab
        if not tab:
            raise PatchError('读不到语音表地址')

        def live(gid):
            if not isinstance(gid, int) or gid <= 0:
                return False
            d = self.rd(tab + (gid - SND_GID0) * SND_SLOT, 4)
            return bool(d) and struct.unpack('<I', d)[0] != 0

        ok, skipped = MOD.apply_cells(TB.Tables(self.proc), cells, ok_gid=live)
        self.log('  逐格改动：写回 %d 处%s'
                 % (ok, ('，跳过 %d 处' % len(skipped)) if skipped else ''))
        return ok, skipped

    def sptab_borrow_default(self):
        """31 位名将各自借回源行 —— 不做这步，技能语音全退成 984 兜底。"""
        borrow = {dst: src for src, dst in IDMAP.items()}
        self.sptab_save(borrow=borrow)
        return borrow

    # ---------------- 还原 ----------------
    def uninstall(self):
        """把代码字节还原成原版，并释放我们申请的内存。

        注意：已经写进扩展表的语音绑定没法还原（原表在游戏重启后会自己回来），
        所以还原完建议直接重开游戏。
        """
        done = []
        with self.suspended():
            for va in SAR_SITES:
                if self.rd(va, 6) == B_WIDE or self.rd(va, 6) == B_SHL_SHR:
                    self.proc.write(va, B_SHL_SAR)
                    done.append('0x%08X' % va)
            for va in (A_ROW_CMP, B_CMP_I, C_CMP_I):
                if self.rd(va, 5) == NOP5:
                    self.proc.write(va, b'\x83\xf8\x17\x77\x00')
                    done.append('0x%08X' % va)
            if self.rd(AFIX, 10) == AFIX_NEW:
                self.proc.write(AFIX, AFIX_ORIG)
            if self.rd(ALT_SITE, 5)[:1] == b'\xe9':
                self.proc.write(ALT_SITE, ALT_ORIG)
            if self.rd(BYID_SITE, 5)[:1] == b'\xe9':
                self.proc.write(BYID_SITE, BYID_ORIG)
            for va, orig in ((SPC_MAIN, SPC_MAIN_ORIG), (SPC_ALT, SPC_ALT_ORIG)):
                if self.rd(va, 5)[:1] == b'\xe9':
                    self.proc.write(va, orig)
            for va in SND_MOV:
                if self.u32(va + 2) != SND_BASE:
                    self.proc.write(va + 2, struct.pack('<I', SND_BASE))
            if self.u32(SND_BND) is not None:
                self.proc.write(SND_BND + 2, struct.pack('<I', 0xC20))
                self.proc.write(SND_BND2 + 2, struct.pack('<I', 0xCEC))
            if self.u32(SND_VAR + 3):
                self.proc.write(SND_VAR + 3, struct.pack('<I', SND_BASE + 4))
        owned = self.state.get('owned') or {}
        for key, addr in owned.items():
            try:
                self.proc.free(addr)
            except Exception:
                pass
        self.state = {'pid': self.proc.pid, 'owned': {}}
        save_json('state.json', self.state)
        return done


# ====================== 离线自检 ======================
def selftest(image_path, base=0x400000):
    """用 32MB 内存镜像核对每个补丁点的原始字节，不需要开游戏。

    S12Voice/san12_img32.bin 是 exe 的 0x400000..0x2400000 映射副本，
    打补丁前的字节就能在这里验。
    """
    img = open(image_path, 'rb').read()

    def at(va, n):
        o = va - base
        return img[o:o + n] if 0 <= o < len(img) else b''

    checks = []
    checks.append(('shl/sar', [at(va, 6) for va in SAR_SITES],
                   lambda d: d in (B_SHL_SAR, B_SHL_SHR, B_WIDE)))
    checks.append(('内政表上界', [at(A_ROW_CMP, 5)],
                   lambda d: d[:3] == b'\x83\xf8\x17' and d[3] == 0x77))
    checks.append(('战斗表上界', [at(B_CMP_I, 5)],
                   lambda d: d[:3] == b'\x83\xf8\x2c' and d[3] == 0x77))
    checks.append(('单挑表上界', [at(C_CMP_I, 5)],
                   lambda d: d[:3] == b'\x83\xf8\x2c' and d[3] == 0x77))
    checks.append(('imul 列数', [at(A_IMUL, 3)], lambda d: d == b'\x6b\xc0\x2c'))
    checks.append(('内政表 disp', [at(A_DISP, 4)],
                   lambda d: struct.unpack('<I', d)[0] == config.ORIG_A))
    checks.append(('战斗表 disp', [at(B_DISP, 4)],
                   lambda d: struct.unpack('<I', d)[0] == config.ORIG_B))
    checks.append(('单挑表 disp', [at(C_DISP, 4)],
                   lambda d: struct.unpack('<I', d)[0] == config.ORIG_C))
    checks.append(('afix 站点', [at(AFIX, 10)], lambda d: d == AFIX_ORIG))
    checks.append(('byid 站点', [at(BYID_SITE, 9)], lambda d: d == BYID_ORIG))
    checks.append(('alt 站点', [at(ALT_SITE, 5)], lambda d: d == ALT_ORIG))
    checks.append(('轮播主路径', [at(SPC_MAIN, 5)], lambda d: d == SPC_MAIN_ORIG))
    checks.append(('轮播备用路径', [at(SPC_ALT, 5)], lambda d: d == SPC_ALT_ORIG))
    checks.append(('战法上限', [at(va, 5) for va, _ in SP_LIMITS],
                   lambda d: d[0] == 0x83 and d[2] in (0x2c, 0x7f)))
    checks.append(('语音表 mov1', [at(SND_MOV[0], 3)], lambda d: d == b'\x8b\xb1\xc0'))
    checks.append(('语音表 mov2', [at(SND_MOV[1], 3)], lambda d: d == b'\x8b\xb1\xc0'))
    checks.append(('语音表 movzx', [at(SND_VAR, 3)], lambda d: d == b'\x0f\xb6\x80'))
    checks.append(('语音表上界1', [at(SND_BND, 2)], lambda d: d == b'\x81\xf9'))
    checks.append(('语音表上界2', [at(SND_BND2, 2)], lambda d: d == b'\x81\xfb'))
    checks.append(('折回表', [at(FOLD_VA, 4)],
                   lambda d: struct.unpack('<i', d)[0] < 44))
    ok = True
    for name, datas, pred in checks:
        good = all(bool(d) and pred(d) for d in datas)
        ok = ok and good
        sample = datas[0].hex(' ') if datas and datas[0] else '(读不到)'
        print('%-12s %-5s  %s' % (name, 'OK' if good else '不符', sample))
    print('\n自检：%s' % ('通过' if ok else '有问题'))
    return ok
