# -*- coding: utf-8 -*-
"""编号下的语音文件：列出应有/已有、替换、备份、恢复、批量导入。

两种模式在这里合流
------------------
1. 玩家自己把转好的 g1l 丢进游戏 `SND\\VOICE`（"扫出来"）——
   `slot_template()` 与 `slots_for()` 都是扫磁盘得到现状，随时「重新扫描」即可看到；
2. 玩家给一个 mp3 / wav / ogg，工具转成游戏 g1l 放进去（`apply_one`）——
   同名覆盖前自动备份原文件，纯新增按游戏命名规律生成文件名。

命名规律从哪来
--------------
游戏自己就是最好的模板：扫描语音目录，把出现的 `(动作标识, 变体号)` 组合
汇总起来，再只保留 `pack.classify()` 认得的（也就是真能落进四张语音表的）。
比如 `B_SP_016_01..05`、`S_OR_01_099_01`、`DUEL_016_12` —— 换掉中间那段编号，
就是同编号下「按游戏规律应该有」的文件名。这样自定义编号（游戏原本一个文件
都没有）也能列出完整的候选格，而不是只能改已有文件。

静态兜底表是 2026-12-12 对 3221 个原版/新增文件统计出的 145 个组合，
游戏目录读不到时（比如对方还没装游戏）仍能列出候选。

改动登记
--------
`data/voice_edit.json` 记每条被本工具动过的文件：
    kind=replace  原文件先备份到 `data/voice_backup/<子目录>/<文件名>`，可一键还原
    kind=add      原本没有这个文件，恢复 = 删掉它
界面靠它打「已改 / 新增」标记，不靠猜文件内容。
"""
import collections
import datetime
import json
import os
import shutil

from . import config, g1l, number, pack, sndenc, sounddb

# 145 个 (prefix, var)：从游戏语音目录实证统计，作为扫盘失败时的兜底
# 顺序无意义，界面会重新按格排序。
FALLBACK_COMBOS = [
    ('B_BAKU', '01'), ('B_BAKU', '02'), ('B_BAKU', '03'),
    ('B_DETH', '01'), ('B_DETH', '02'), ('B_DETH', '03'),
    ('B_KAI', '01'), ('B_NIGE', '01'), ('B_NIGE', '02'), ('B_NIGE', '03'),
    ('B_OK', '01'), ('B_OK', '02'), ('B_OP', '01'), ('B_SAI', '01'),
    ('B_SP', '01'), ('B_SP', '02'), ('B_SP', '03'), ('B_SP', '04'),
    ('B_SP', '05'), ('B_SP', '06'), ('B_SP', '07'), ('B_SP', '08'),
    ('B_SP', '09'), ('B_SP', '10'),
    ('B_WIN', '01'), ('B_WIN', '02'), ('B_WIN', '03'),
    ('DUEL', '01'), ('DUEL', '02'), ('DUEL', '03'), ('DUEL', '04'),
    ('DUEL', '05'), ('DUEL', '06'), ('DUEL', '07'), ('DUEL', '08'),
    ('DUEL', '09'), ('DUEL', '10'), ('DUEL', '11'), ('DUEL', '12'),
    ('S_DT_01', '01'), ('S_DT_01', '02'),
    ('S_DT_02', '01'), ('S_DT_02', '02'), ('S_DT_02', '03'), ('S_DT_02', '04'),
    ('S_DT_03', '01'), ('S_DT_03', '02'),
    ('S_EM_01', '01'), ('S_EM_01', '02'),
    ('S_EM_02', '01'), ('S_EM_02', '02'), ('S_EM_02', '03'), ('S_EM_02', '04'),
    ('S_HS_01', '01'), ('S_HS_01', '02'),
    ('S_HS_02', '01'), ('S_HS_02', '02'), ('S_HS_02', '03'),
    ('S_HS_03', '01'), ('S_HS_03', '02'),
    ('S_KL_01', '01'), ('S_KL_01', '02'),
    ('S_KL_02', '01'), ('S_KL_02', '02'), ('S_KL_02', '03'), ('S_KL_02', '04'),
    ('S_KL_03', '01'), ('S_KL_03', '02'), ('S_KL_03', '03'),
    ('S_KP_01', '01'), ('S_KP_01', '02'), ('S_KP_02', '01'), ('S_KP_02', '02'),
    ('S_MV_01', '01'), ('S_MV_01', '02'),
    ('S_MV_02', '01'), ('S_MV_02', '02'), ('S_MV_02', '03'),
    ('S_MV_03', '01'), ('S_MV_03', '02'),
    ('S_NG_01', '01'), ('S_NG_01', '02'),
    ('S_NG_02', '01'), ('S_NG_02', '02'), ('S_NG_02', '03'),
    ('S_NG_03', '01'), ('S_NG_03', '02'),
    ('S_OR_01', '01'), ('S_OR_01', '02'),
    ('S_OR_02', '01'), ('S_OR_02', '02'), ('S_OR_02', '03'), ('S_OR_02', '04'),
    ('S_OR_03', '01'), ('S_OR_03', '02'),
    ('S_SD_01', '01'), ('S_SD_01', '02'),
    ('S_SD_02', '01'), ('S_SD_02', '02'), ('S_SD_02', '03'),
    ('S_SD_03', '01'), ('S_SD_03', '02'),
    ('S_SG_01', '01'), ('S_SG_01', '02'),
    ('S_SG_02', '01'), ('S_SG_02', '02'), ('S_SG_02', '03'),
    ('S_SG_03', '01'), ('S_SG_03', '02'),
    ('S_SH_01', '01'), ('S_SH_01', '02'),
    ('S_SH_02', '01'), ('S_SH_02', '02'), ('S_SH_02', '03'),
    ('S_SH_03', '01'), ('S_SH_03', '02'),
    ('S_ST_01', '01'), ('S_ST_01', '02'),
    ('S_ST_02', '01'), ('S_ST_02', '02'), ('S_ST_02', '03'),
    ('S_ST_03', '01'), ('S_ST_03', '02'),
    ('S_SY_01', '01'), ('S_SY_01', '02'), ('S_SY_01', '03'), ('S_SY_01', '04'),
    ('S_TC_01', '01'), ('S_TC_01', '02'),
    ('S_TC_02', '01'), ('S_TC_02', '02'), ('S_TC_02', '03'),
    ('S_TC_03', '01'), ('S_TC_03', '02'),
    ('S_TK_01', '01'), ('S_TK_01', '02'),
    ('S_TK_02', '01'), ('S_TK_02', '02'), ('S_TK_02', '03'),
    ('S_TK_03', '01'), ('S_TK_03', '02'),
    ('S_WR_01', '01'), ('S_WR_01', '02'),
    ('S_WR_03', '01'), ('S_WR_03', '02'),
]

EDIT_FILE = 'voice_edit.json'
BACKUP_DIR = 'voice_backup'

_cache = None
_combo_cache = None


# ---------------- 改动登记 ----------------
def edit_path():
    return os.path.join(config.DATA_DIR, EDIT_FILE)


def backup_dir(sub=''):
    return os.path.join(config.DATA_DIR, BACKUP_DIR, sub) if sub \
        else os.path.join(config.DATA_DIR, BACKUP_DIR)


def items():
    """{文件名: {kind, num, sub, backup, src, time}}。只读视图。"""
    global _cache
    if _cache is None:
        try:
            data = json.load(open(edit_path(), encoding='utf-8')).get('items') or {}
            _cache = {str(k): dict(v) for k, v in data.items()
                      if isinstance(v, dict)}
        except Exception:
            _cache = {}
    return _cache


def _save(cur):
    global _cache
    data = {'note': '本工具替换/新增的语音文件登记（文件名 -> 改动信息）。'
                    '原文件备份在 data/voice_backup/。',
            'items': cur}
    tmp = edit_path() + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, edit_path())
    _cache = cur


def forget(filename):
    cur = dict(items())
    cur.pop(filename, None)
    _save(cur)


def reload():
    """磁盘被别的进程改过之后重新读登记。"""
    global _cache, _combo_cache
    _cache = None
    _combo_cache = None


# ---------------- 命名规律 ----------------
def slot_template():
    """[(prefix, var)]：游戏认可的语音格全集。

    优先扫游戏语音目录汇总实证组合（能包含玩家自己新增的变体号），
    再并入静态兜底表；过滤掉事件语音、战报朗读等不属于武将语音的。
    """
    global _combo_cache
    if _combo_cache is not None:
        return _combo_cache
    combos = set(FALLBACK_COMBOS)
    root = config.voice_dir()
    if os.path.isdir(root):
        for sub in ('Battle', 'Strategy'):
            d = os.path.join(root, sub)
            if not os.path.isdir(d):
                continue
            for fn in os.listdir(d):
                if not fn.lower().endswith('.g1l'):
                    continue
                prefix, _num, var = sounddb.split_name_text(fn)
                if not prefix or pack.skip_reason(prefix):
                    continue
                try:
                    if pack.classify(prefix, var) is None:
                        continue
                except Exception:
                    continue
                combos.add((prefix, var))
    _combo_cache = sorted(combos, key=lambda t: (t[0], number.sort_key(t[1])))
    return _combo_cache


def sub_of(prefix):
    return 'Strategy' if prefix in pack.STRAT_COL else 'Battle'


def filename_of(prefix, num, var):
    return '%s_%s_%s.g1l' % (prefix, num, var)


class Slot(object):
    """一条「编号下应有的语音」。"""
    __slots__ = ('prefix', 'var', 'num', 'filename', 'sub', 'path',
                 'exists', 'state', 'where', 'edit', 'duration', 'size')

    def __init__(self, prefix, var, num):
        self.prefix = prefix
        self.var = var
        self.num = num
        self.filename = filename_of(prefix, num, var)
        self.sub = sub_of(prefix)
        self.path = os.path.join(config.voice_dir(self.sub), self.filename)
        self.exists = os.path.isfile(self.path)
        self.edit = items().get(self.filename)
        if not self.exists:
            self.state = '缺失'
        elif self.edit and self.edit.get('kind') == 'add':
            self.state = '新增'
        elif self.edit and self.edit.get('kind') == 'replace':
            self.state = '已改'
        else:
            self.state = '原版'
        got = pack.classify(prefix, var)
        tag, col, types = got if got else ('', -1, [])
        if tag == 'SP':
            self.where = '技能·%s' % '/'.join(pack.SP_TYPE_NAMES[t]
                                              for t in types)
        elif tag:
            self.where = '%s·第%d格' % ({'A': '内政', 'B': '战场',
                                        'C': '单挑'}[tag], col + 1)
        else:
            self.where = ''
        self.duration, self.size = 0.0, 0
        if self.exists:
            try:
                info = g1l.probe(self.path)
                self.duration = info.get('duration') or 0.0
                self.size = os.path.getsize(self.path)
            except Exception:
                pass

    @property
    def can_restore(self):
        return bool(self.exists and self.edit)

    def __repr__(self):
        return '<Slot %s %s>' % (self.filename, self.state)


def _slot_order(s):
    if s.prefix == 'B_SP':
        return 3
    if s.prefix.startswith('B_'):
        return 0
    if s.prefix.startswith('S_'):
        return 1
    return 2


def slots_for(num):
    """某编号的全部候选语音格（存在的 + 按规律可新增的），按游戏格排序。"""
    num = str(num)
    out = [Slot(p, v, num) for p, v in slot_template()]
    out.sort(key=lambda s: (0 if s.exists else 1, _slot_order(s),
                            s.prefix, number.sort_key(s.var)))
    return out


def edit_count(num):
    """该编号被本工具动过的文件数（给编号管理主列表显示）。"""
    n = number.to_int(num)
    return sum(1 for v in items().values()
               if n >= 0 and number.equal(str(v.get('num', '')), str(n)))


# ---------------- 替换 / 新增 ----------------
def apply_one(num, prefix, var, src, quality=0.6):
    """把一个音频文件转成该编号的这条语音，写进游戏目录。

    已有原文件且**从未改过**时先备份，之后再改只覆盖、不重复备份
    （备份永远是最初的原版，恢复一次就能回到出厂状态）。
    """
    num = str(num)
    if not number.is_number(num):
        raise ValueError('编号只能是数字：%r' % num)
    got = pack.classify(prefix, var)
    if not got:
        raise ValueError('动作标识/序号不合游戏规律：%s_%s' % (prefix, var))
    dst_dir = config.voice_dir(sub_of(prefix))
    if not os.path.isdir(config.voice_dir()):
        raise RuntimeError('找不到游戏语音目录：%s' % config.voice_dir())
    os.makedirs(dst_dir, exist_ok=True)
    fn = filename_of(prefix, num, var)
    dst = os.path.join(dst_dir, fn)
    existed = os.path.isfile(dst)
    rec = items().get(fn)

    # 先转到一个同目录临时文件：转换失败不会动到游戏里的原件，
    # 同盘 os.replace 也不会碰到跨盘移动的问题。
    tmp = os.path.join(dst_dir, fn + '.s12tmp')
    try:
        info = sndenc.convert(src, tmp, quality)
        if existed and not rec:
            bdir = backup_dir(sub_of(prefix))
            os.makedirs(bdir, exist_ok=True)
            shutil.copy2(dst, os.path.join(bdir, fn))
        os.replace(tmp, dst)
    finally:
        for q in (tmp, tmp + '.tmp'):
            try:
                if os.path.exists(q):
                    os.remove(q)
            except OSError:
                pass

    # 已经改过的文件，kind 与备份沿用旧记录：初次是「新增」的，后来再改几次
    # 依然算新增（恢复 = 删掉它），别因为现在文件存在就变成「替换」去找备份。
    kind = (rec.get('kind') if rec else None) or ('replace' if existed else 'add')
    bak = rec.get('backup', '') if rec else ''
    if kind == 'replace' and not bak:
        bak = '%s/%s' % (sub_of(prefix), fn)
    cur = dict(items())
    cur[fn] = {'kind': kind, 'num': num, 'sub': sub_of(prefix),
               'backup': bak,
               'src': os.path.abspath(src),
               'time': datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
    _save(cur)
    info.update(filename=fn, kind=kind, num=num)
    return info


def restore(fn):
    """恢复一条：替换过的还原备份，新增的删掉文件，并清登记。"""
    rec = items().get(fn)
    if not rec:
        raise ValueError('%s 不是本工具改过的文件' % fn)
    sub = rec.get('sub') or sub_of(sounddb.split_name_text(fn)[0] or '')
    dst = os.path.join(config.voice_dir(sub), fn)
    if rec.get('kind') == 'replace':
        bk = rec.get('backup')
        src = os.path.join(backup_dir(), bk.replace('/', os.sep)) if bk else ''
        if not src or not os.path.isfile(src):
            raise RuntimeError('备份文件不见了：%s' % (src or '(无)'))
        shutil.copy2(src, dst)
        try:
            os.remove(src)
        except OSError:
            pass
    else:
        if os.path.isfile(dst):
            os.remove(dst)
    forget(fn)
    return rec


def restore_all(num):
    ok, bad = 0, []
    n = number.to_int(num)
    for fn, rec in list(items().items()):
        if number.equal(str(rec.get('num', '')), str(n)):
            try:
                restore(fn)
                ok += 1
            except Exception as e:
                bad.append((fn, str(e)))
    return ok, bad


# ---------------- 批量：按文件名自动配对 ----------------
def match_source(path, num):
    """一个音频文件 -> (prefix, var) 或 None。

    认两种命名（都不看扩展名）：
        B_SP_403_01.mp3   完整目标名，编号必须等于当前编号
        B_SP_01.mp3        省掉编号，按当前编号补
    """
    base = os.path.splitext(os.path.basename(path))[0].strip()
    if os.path.splitext(base)[1].lower() in sndenc.AUDIO_EXT:
        base = os.path.splitext(base)[0]
    parts = base.split('_')
    if len(parts) >= 3 and number.is_number(parts[-2]) and number.is_number(parts[-1]):
        if not number.equal(parts[-2], str(num)):
            return None
        prefix, var = '_'.join(parts[:-2]), parts[-1]
    elif len(parts) >= 2 and number.is_number(parts[-1]):
        prefix, var = '_'.join(parts[:-1]), parts[-1]
    else:
        return None
    prefix = prefix.upper()
    if pack.skip_reason(prefix) or pack.classify(prefix, var) is None:
        return None
    return prefix, var


def collect_sources(paths):
    """给文件/目录列表，展开成音频文件列表（目录只取一层）。"""
    out = []
    for p in paths or []:
        if os.path.isdir(p):
            for fn in sorted(os.listdir(p)):
                q = os.path.join(p, fn)
                if os.path.isfile(q) and os.path.splitext(fn)[1].lower() in sndenc.AUDIO_EXT:
                    out.append(q)
        elif os.path.isfile(p) and os.path.splitext(p)[1].lower() in sndenc.AUDIO_EXT:
            out.append(p)
    return out


def plan_batch(num, paths):
    """批量预演：-> (可处理 [(slot, 源文件)], 未匹配 [路径], 重复 [文件名])"""
    srcs = collect_sources(paths)
    hit, miss = [], []
    seen = set()
    dup = []
    for s in srcs:
        m = match_source(s, num)
        if not m:
            miss.append(s)
            continue
        prefix, var = m
        fn = filename_of(prefix, num, var)
        if fn in seen:
            dup.append(fn)
            continue
        seen.add(fn)
        hit.append((Slot(prefix, var, str(num)), s))
    return hit, miss, dup


def apply_batch(pairs, quality=0.6, progress=None):
    """逐条落地；单条失败不影响其它条。返回 (成功列表, 失败列表)。"""
    ok, bad = [], []
    for slot, src in pairs:
        try:
            info = apply_one(slot.num, slot.prefix, slot.var, src, quality)
            ok.append((slot.filename, info))
        except Exception as e:
            bad.append((slot.filename, '%s: %s' % (type(e).__name__, e)))
        if progress:
            progress(len(ok) + len(bad), len(pairs), slot.filename)
    return ok, bad
