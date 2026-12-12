# -*- coding: utf-8 -*-
"""语音包：扫描目录 → 复制进游戏目录 → 登记进语音表 → 绑到某个槽位。

一个「语音包」= 同一个编号下的一整套录音文件，文件名沿用游戏原版格式：

    B_OK_1001_01.g1l     战场·行军 A      编号 1001
    B_SP_1001_03.g1l     战法（第 3 组）
    S_ST_02_1001_01.g1l  内政·出征 第 2 句
    DUEL_1001_04.g1l     单挑第 4 招

解析方式：去掉扩展名，前面全是动作标识，**倒数第二段=编号，最后一段=变体号**。

三件事
------
1. `scan_dir`  只读：看看这个目录里有什么，能对上游戏哪些格
2. `Binder.bind`  把包里的文件复制进游戏目录、登记 gid、逐格写进表，
   并把武将的声型（或名字重定向）指到槽位 —— 这是「换整套语音」的主路径
3. `Binder.retag`  整套换编号：把槽位现在用到的文件按新编号改名复制一份再重绑，
   用于「这套语音想换个号、不跟别人撞」

槽位只能是 45..1023：0..44 是原版 14 种通用声线 + 31 位名将的源行，占了会覆盖原版声音。
"""
import collections
import os
import shutil

from . import config, number, sounddb

# 战场的固定列
B_COL = {'B_OP': 0, 'B_KAI': 3, 'B_BAKU': 4, 'B_DETH': 5,
         'B_NIGE': 6, 'B_SAI': 7, 'B_WIN': 8}
B_OK_COL = (1, 2)          # B_OK 按变体号 01/02 分列

# 内政 44 个事件列（从原表反查得出；S_WR_02 原版没有录音，留空）
STRAT_COL = {
    'S_OR_01': 0, 'S_OR_02': 1, 'S_OR_03': 2,
    'S_ST_01': 3, 'S_ST_02': 4, 'S_ST_03': 5,
    'S_WR_01': 6, 'S_WR_03': 8,
    'S_MV_01': 9, 'S_MV_02': 10, 'S_MV_03': 11,
    'S_HS_01': 12, 'S_HS_02': 13, 'S_HS_03': 14,
    'S_TC_01': 15, 'S_TC_02': 16, 'S_TC_03': 17,
    'S_NG_01': 18, 'S_NG_02': 19, 'S_NG_03': 20,
    'S_TK_01': 21, 'S_TK_02': 22, 'S_TK_03': 23,
    'S_SG_01': 24, 'S_SG_02': 25, 'S_SG_03': 26,
    'S_SH_01': 27, 'S_SH_02': 28, 'S_SH_03': 29,
    'S_SD_01': 30, 'S_SD_02': 31, 'S_SD_03': 32,
    'S_EM_01': 33, 'S_EM_02': 34,
    'S_DT_01': 35, 'S_DT_02': 36, 'S_DT_03': 37,
    'S_KL_01': 38, 'S_KL_02': 39, 'S_KL_03': 40,
    'S_KP_01': 41, 'S_KP_02': 42,
    'S_SY_01': 43,
}
# 内政口号在战场表里也占两列（阵前喊话），同一段录音复用
BATTLE_STRAT = {'S_KL_03': 9, 'S_TK_01': 10}

# 战法：5 条录音覆盖 10 个类型（从原版专属武将的组表反查）
SP_GROUP = {1: [0], 2: [9], 3: [2], 4: [1, 6], 5: [3, 4, 5, 7, 8]}
SP_TYPE_NAMES = ['属性增减', '武将特技', '全军强化', '弱化妨害', '连环计',
                 '火计', '大喝打击', '伏兵', '挑衅', '镇静智略']

GENERIC_NUM = frozenset(range(984, 998))     # 14 种通用声线
SLOT_MIN, SLOT_MAX = 45, 1023

# 扫描时给「认不出来」的文件一个能看懂的理由，不要只丢一串路径
SKIP_REASON = {
    'B_RPT': '战报朗读，不属于武将语音',
    'B_TUT': '教程语音',
    'S_WR_02': '原版就没有这一格（S_WR_02 在内政表里是空的）',
    'S_DN_02': '原版没有这一格',
    'S_DN_03': '原版没有这一格',
}


def skip_reason(prefix):
    """动作标识 -> 跳过原因；能用的返回 None。"""
    if prefix in SKIP_REASON:
        return SKIP_REASON[prefix]
    if prefix and prefix.startswith('EV'):
        return '事件语音，走事件表，不在四张语音表里'
    return None


class Item(object):
    """语音包里的一个文件。"""
    __slots__ = ('path', 'fn', 'prefix', 'num', 'var', 'tag', 'col', 'sp_types')

    def __init__(self, path, prefix, num, var, tag, col, sp_types=None):
        self.path = path
        self.fn = os.path.basename(path)
        self.prefix = prefix
        self.num = num
        self.var = var
        self.tag = tag
        self.col = col
        self.sp_types = sp_types or []

    @property
    def where(self):
        if self.tag == 'SP':
            return '技能·%s' % '/'.join(SP_TYPE_NAMES[t] for t in self.sp_types)
        label = {'A': '内政', 'B': '战场', 'C': '单挑'}[self.tag]
        return '%s·第%d格' % (label, self.col + 1)

    def __repr__(self):
        return '<%s %s>' % (self.fn, self.where)


def classify(prefix, var_text):
    """动作标识 + 变体号 -> (表, 列) 或 ('SP', None, [类型])；不认识返回 None。"""
    var = number.to_int(var_text, 1)
    if prefix == 'B_SP':
        types = SP_GROUP.get(var)
        if types is None and 1 <= var <= 10:
            types = [var - 1]
        return ('SP', None, types) if types else None
    if prefix == 'B_OK':
        col = B_OK_COL[0] if var <= 1 else B_OK_COL[1]
        return ('B', col, None)
    if prefix in B_COL:
        return ('B', B_COL[prefix], None)
    if prefix == 'DUEL':
        return ('C', max(1, min(12, var)) - 1, None)
    if prefix in STRAT_COL:
        return ('A', STRAT_COL[prefix], None)
    return None


def scan_dir(root, only_num=None):
    """扫描一个目录（含子目录）。

    返回 (packs, unknown)：
        packs   {编号原文: [Item]}
        unknown [(路径, 原因)]
    """
    packs = collections.defaultdict(list)
    unknown = []
    if not os.path.isdir(root):
        return {}, [(root, '目录不存在')]
    for cur, _dirs, files in os.walk(root):
        for fn in sorted(files):
            if not fn.lower().endswith('.g1l'):
                continue
            p = os.path.join(cur, fn)
            prefix, num, var = sounddb.split_name_text(fn)
            if not prefix:
                unknown.append((p, '文件名不符合「前缀_编号_序号.g1l」'))
                continue
            if only_num is not None and not number.equal(num, only_num):
                continue
            got = classify(prefix, var)
            if not got:
                unknown.append((p, skip_reason(prefix) or '动作标识 %s 不认识' % prefix))
                continue
            tag, col, types = got
            packs[num].append(Item(p, prefix, num, var, tag, col, types))
    return dict(packs), unknown


class Pack(object):
    def __init__(self, num, items):
        self.num = num
        self.items = sorted(items, key=lambda it: (it.tag, it.col, it.var))

    def __len__(self):
        return len(self.items)

    @property
    def covers(self):
        """覆盖了哪些格：(表, 列) 的集合 + 技能类型集合。"""
        cells = set()
        types = set()
        for it in self.items:
            if it.tag == 'SP':
                types.update(it.sp_types)
            else:
                cells.add((it.tag, it.col))
        return cells, types

    def missing(self):
        """列出还缺哪些格（相对原版 118 格 + 10 类技能）。"""
        cells, types = self.covers
        miss = []
        for tag, n in (('A', config.ORIG_A_COLS), ('B', config.B_COLS), ('C', config.C_COLS)):
            for c in range(n):
                if (tag, c) not in cells:
                    miss.append((tag, c))
        for k in range(10):
            if k not in types:
                miss.append(('SP', k))
        return miss


class Binder(object):
    """把语音包落到游戏里。studio 提供表与 db，patch 提供语音表登记。"""

    def __init__(self, studio, patcher):
        self.st = studio
        self.pt = patcher

    # ---------- 文件 ----------
    def _sub_of(self, prefix):
        return 'Strategy' if prefix in STRAT_COL else 'Battle'

    def place(self, path, prefix):
        """把文件放到游戏目录里（已在里面就原地用），返回相对路径。"""
        game = config.game_dir()
        src = os.path.abspath(path)
        ap = os.path.abspath(game)
        if os.path.normcase(src).startswith(os.path.normcase(ap) + os.sep):
            rel = os.path.relpath(src, ap)
            return rel.replace('/', '\\')
        sub = self._sub_of(prefix)
        dst_dir = config.voice_dir(sub)
        os.makedirs(dst_dir, exist_ok=True)
        dst = os.path.join(dst_dir, os.path.basename(src))
        if not os.path.exists(dst):
            shutil.copy2(src, dst)
        return 'SND\\VOICE\\%s\\%s' % (sub, os.path.basename(src))

    # ---------- 绑定 ----------
    def bind(self, pack, slot, fill=True, log=print):
        """把整个包写到 slot 行。返回统计 dict。"""
        if not (SLOT_MIN <= slot <= SLOT_MAX):
            raise ValueError('槽位必须在 %d..%d（0..44 是原版占用）' % (SLOT_MIN, SLOT_MAX))
        tabs = self.st.tables
        if slot >= tabs.a_rows or slot >= tabs.b_rows:
            raise RuntimeError('表只扩到 %d 行，槽位 %d 放不下。请先装补丁。'
                               % (tabs.a_rows, slot))
        stat = dict(reg=0, a=0, b=0, c=0, sp=0, dup=[], missing=[])
        sp_row = [-1] * 10
        seen = set()
        for it in pack.items:
            rel = self.place(it.path, it.prefix)
            gid = self.pt.ensure_gid(rel)
            stat['reg'] += 1
            if it.tag == 'SP':
                for t in it.sp_types:
                    sp_row[t] = gid
                stat['sp'] += 1
                continue
            key = (it.tag, it.col)
            if key in seen:
                stat['dup'].append('%s_%s_%s' % (it.prefix, it.num, it.var))
                continue
            seen.add(key)
            if it.tag == 'A':
                tabs.set_cell('A', slot, it.col, gid)
                stat['a'] += 1
                cross = BATTLE_STRAT.get(it.prefix)
                if cross is not None:
                    tabs.set_cell('B', slot, cross, gid)
                    stat['b'] += 1
            elif it.tag == 'B':
                tabs.set_cell('B', slot, it.col, gid)
                stat['b'] += 1
            elif it.tag == 'C':
                tabs.set_cell('C', slot, it.col, gid)
                stat['c'] += 1
        if any(v > 0 for v in sp_row):
            for k in range(10):
                tabs.set_sp_cell(k, slot, 0, sp_row[k] if sp_row[k] > 0 else -1)
                for j in range(1, config.SP_COLS):
                    tabs.set_sp_cell(k, slot, j, -1)
            self._save_sp_explicit(slot, sp_row)
        if fill:
            stat.update(self.fill_slot(slot, pack, log=log))
        self._save_slot_row(slot)
        self._drop_mods(slot, log=log)
        return stat

    def _drop_mods(self, slot, log=print):
        """整行被新语音包重写后，清掉该槽位上记的「逐格微调」。

        apply_user 的最后一步会把 user_mods.json 盖回表上。要是这里不清，
        换了语音包之后那些格子又会变回上一套的声音 —— 用户会以为没装上。
        """
        try:
            from . import mods as MOD
            m = MOD.Mods()
            n = 0
            for k in list(m.cells):
                p = MOD._parse(k)
                if p and p[1] == slot:
                    n += 1
            if n:
                m.clear_general(slot)
                log('  清掉槽位 %d 上原有的 %d 处逐格微调（整行已被本包重写）'
                    % (slot, n))
            return n
        except Exception as e:
            log('  清理逐格微调失败（不影响本次绑定）：%s' % e)
            return 0

    def _save_slot_row(self, slot):
        """把刚绑好的 A/B/C 行记进 slotrows.json —— 重启游戏后
        apply_user 会重放它，不然语音包装了就只活到关游戏为止。"""
        try:
            rows = {}
            for tag in ('A', 'B', 'C'):
                r = self.st.tables.row(tag, slot)
                if r:
                    rows[tag] = list(r)
            self.pt.slotrows_save({slot: rows})
        except Exception as e:
            print('记槽位行失败（不影响本次绑定，但重启游戏会丢）：%s' % e)

    def _save_sp_explicit(self, slot, sp_row):
        cur = self.pt.sptab_save() or {}
        ex = {int(k): list(v) for k, v in (cur.get('explicit') or {}).items()}
        ex[slot] = list(sp_row)
        self.pt.sptab_save(explicit=ex)

    # ---------- 补齐 ----------
    def fill_slot(self, slot, pack, log=print):
        """把仍指向通用声线的格子，换成同族的本包录音。

        只动「当前是 984..997 通用音」或「文件不存在」的格，
        别人专属的语音（如名将原版行）一律不碰。
        """
        tabs = self.st.tables
        by_prefix = collections.defaultdict(list)
        by_family = collections.defaultdict(list)
        for it in pack.items:
            if it.tag == 'SP':
                continue
            by_prefix[it.prefix].append(it)
            by_family[it.prefix.rsplit('_', 1)[0]].append(it)
        for lst in by_prefix.values():
            lst.sort(key=lambda x: number.sort_key(x.var))
        n = 0
        for tag, cols in (('A', config.ORIG_A_COLS), ('B', config.B_COLS),
                          ('C', config.C_COLS)):
            row = tabs.row(tag, slot)
            if row is None:
                continue
            for col in range(min(cols, len(row))):
                gid = row[col]
                fn = self.st.db.file_of(gid) if gid and gid > 0 else ''
                prefix, num, _var = sounddb.split_name_text(fn)
                if not prefix:
                    continue
                if number.equal(num, pack.num):
                    continue                    # 已经是本包的
                if num and number.to_int(num) not in GENERIC_NUM and self.st.db.exists(gid):
                    continue                    # 别人专属的，不动
                cand = by_prefix.get(prefix) or by_family.get(prefix.rsplit('_', 1)[0])
                if not cand:
                    continue
                it = cand[col % len(cand)]
                rel = self.place(it.path, it.prefix)
                new = self.pt.ensure_gid(rel)
                if tabs.set_cell(tag, slot, col, new):
                    n += 1
        # 技能：按类型补
        types = {}
        for it in pack.items:
            if it.tag == 'SP':
                for t in it.sp_types:
                    types.setdefault(t, it)
        for k in range(10):
            row = tabs.sp_row(k, slot)
            if row is None or not types.get(k):
                continue
            cur = row[0] if row else -1
            fn = self.st.db.file_of(cur) if cur and cur > 0 else ''
            _p, num, _v = sounddb.split_name_text(fn)
            if number.equal(num, pack.num) or (cur and cur > 0 and
                                               number.to_int(num) not in GENERIC_NUM):
                continue
            it = types[k]
            rel = self.place(it.path, it.prefix)
            new = self.pt.ensure_gid(rel)
            if tabs.set_sp_cell(k, slot, 0, new):
                n += 1
        if n:
            log('  同族补齐 %d 格' % n)
        return dict(filled=n)

    # ---------- 指派 ----------
    def assign(self, name, slot, log=print):
        """把武将的声型指到该槽位，并写进名字重定向（读档也不丢）。"""
        self.pt.byid_add(name, slot)
        n = self.pt.assign_voices()
        log('  %s -> 槽位 %d（声型改写 %d 条）' % (name, slot, n))
        try:
            here = any(g.name == name and getattr(g, 'loaded', True)
                       for g in self.st.generals)
        except Exception:
            here = True
        if not here:
            # 本局没加载（主菜单 / 没进剧本）：声型字段无处可写，
            # 但名字块已经记进 byid，进剧本时守护会照名字接上。
            log('  %s 本局未加载：已按名字登记，进入剧本 / 读档时自动接上' % name)
        return n

    # ---------- 整套换编号 ----------
    def retag(self, slot, new_num, log=print):
        """把该槽位现在用到的整套语音，按新编号改名复制一份再重新绑定。

        原文件保留不动（不删不改），只是多出一套新编号的副本。
        """
        tabs = self.st.tables
        new_num = str(new_num).strip()
        if not number.is_number(new_num):
            raise ValueError('新编号只能是数字')
        plans = {}          # 新文件名 -> (旧路径, prefix, var, [(tag, col) / (sp, k)])
        for tag, cols in (('A', config.ORIG_A_COLS), ('B', config.B_COLS),
                          ('C', config.C_COLS)):
            row = tabs.row(tag, slot)
            if row is None:
                continue
            for col in range(min(cols, len(row))):
                gid = row[col]
                fn = self.st.db.file_of(gid) if gid and gid > 0 else ''
                prefix, num, var = sounddb.split_name_text(fn)
                if not prefix or number.equal(num, new_num):
                    continue
                newname = '%s_%s_%s.g1l' % (prefix, new_num, var)
                plans.setdefault(newname, {'src': self.st.db.abs_path(gid),
                                           'prefix': prefix, 'var': var,
                                           'cells': []})
                plans[newname]['cells'].append((tag, col))
        for k in range(10):
            row = tabs.sp_row(k, slot)
            if not row:
                continue
            gid = row[0]
            fn = self.st.db.file_of(gid) if gid and gid > 0 else ''
            prefix, num, var = sounddb.split_name_text(fn)
            if not prefix or number.equal(num, new_num):
                continue
            newname = '%s_%s_%s.g1l' % (prefix, new_num, var)
            plans.setdefault(newname, {'src': self.st.db.abs_path(gid),
                                       'prefix': prefix, 'var': var,
                                       'cells': []})
            plans[newname]['cells'].append(('SP', k))

        copied = 0
        rebound = 0
        sp_row = [-1] * 10
        for newname, info in sorted(plans.items()):
            src = info['src']
            if not src or not os.path.exists(src):
                log('  跳过（源文件不存在）：%s' % newname)
                continue
            sub = self._sub_of(info['prefix'])
            dst = os.path.join(config.voice_dir(sub), newname)
            if not os.path.exists(dst):
                shutil.copy2(src, dst)
                copied += 1
            rel = 'SND\\VOICE\\%s\\%s' % (sub, newname)
            gid = self.pt.ensure_gid(rel)
            for tag, col in info['cells']:
                if tag == 'SP':
                    sp_row[col] = gid
                elif tabs.set_cell(tag, slot, col, gid):
                    rebound += 1
        if any(v > 0 for v in sp_row):
            for k in range(10):
                tabs.set_sp_cell(k, slot, 0, sp_row[k] if sp_row[k] > 0 else -1)
                for j in range(1, config.SP_COLS):
                    tabs.set_sp_cell(k, slot, j, -1)
            self._save_sp_explicit(slot, sp_row)
        self.st.db.refresh_disk()
        # 换号后整行内容变了，槽位快照与逐格微调都要跟着换，
        # 否则重启游戏时 apply_user 又把旧编号的行和微调重放回来。
        self._save_slot_row(slot)
        self._drop_mods(slot, log=log)
        log('  复制 %d 个文件、重绑 %d 格 -> 编号 %s' % (copied, rebound, new_num))
        return dict(copied=copied, rebound=rebound)
