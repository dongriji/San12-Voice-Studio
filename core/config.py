# -*- coding: utf-8 -*-
"""全局常量 / 配置 / 版本指纹。

所有硬编码地址都是针对「Steam 繁中 PK 版 San12WPK.exe」，
用 exe 的 md5 做闸门：指纹不符直接拒绝工作，绝不硬改。
"""
import hashlib
import json
import os
import shutil
import sys

# ---------------- 目录：源码运行 vs 打包成 exe ----------------
# 打包（PyInstaller onefile）后有个致命区别：
#   sys._MEIPASS 是每次启动都会重新解包的临时目录，写进去的东西下次就没了。
# 所以「可写数据」必须落在 exe 旁边，「只读种子」才从包里取。
FROZEN = getattr(sys, 'frozen', False)

if FROZEN:
    HERE = os.path.dirname(os.path.abspath(sys.executable))   # exe 所在目录
    RES_DIR = getattr(sys, '_MEIPASS', HERE)                  # 包内只读资源
else:
    HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    RES_DIR = HERE

DATA_DIR = os.path.join(HERE, 'data')
os.makedirs(DATA_DIR, exist_ok=True)
CONFIG_FILE = os.path.join(DATA_DIR, 'config.json')

# 首次运行要铺到 exe 旁边的只读种子文件。
# 不含 user_mods.json：那是用户自己的改动，绝不能被包里的空版本覆盖。
SEED_FILES = ('number_names.json', 'orig_tables.json', 'gen_base.json', 'custom_rows.json')


def seed_data():
    """把包内的种子数据复制到可写的 data/ 目录，已存在的绝不覆盖。"""
    if not FROZEN:
        return
    src_dir = os.path.join(RES_DIR, 'data')
    if not os.path.isdir(src_dir):
        return
    for name in SEED_FILES:
        dst = os.path.join(DATA_DIR, name)
        src = os.path.join(src_dir, name)
        if os.path.exists(dst) or not os.path.exists(src):
            continue
        try:
            shutil.copyfile(src, dst)
        except OSError:
            pass


seed_data()

# ---------------- 图标 ----------------
# 打包后 assets 在包里；源码运行时就在项目目录。
ASSETS_DIR = os.path.join(HERE, 'assets')
if not os.path.isdir(ASSETS_DIR):
    ASSETS_DIR = os.path.join(RES_DIR, 'assets')
ICON_ICO = os.path.join(ASSETS_DIR, 'app.ico')
ICON_PNG_DIR = os.path.join(ASSETS_DIR, 'png')

# 任务栏归组用的 AppUserModelID。
# 不设置的话，用 pythonw.exe 启动的窗口在任务栏上会顶着 Python 的图标，
# 设了之后 Windows 才认这个程序自己的图标。
APP_ID = 'San12.VoiceStudio.1'

# ---------------- 目标游戏 ----------------
EXE_NAME = 'San12WPK.exe'
DEFAULT_GAME = r'C:\Program Files (x86)\Steam\steamapps\common\San12WPK'

# 唯一支持的版本（繁中 PK / Steam）
KNOWN_SIZE = 28603864
KNOWN_MD5 = '9685fbfe6dc6c73c0fc5bf0f907876fe'
KNOWN_PE_TAG = 'Steam 繁中 PK 版（San12WPK.exe 2012）'

# ---------------- 代码里的补丁点（读实时地址用） ----------------
# 每项：(地址, 说明, 取什么)
# 下面这些位置都是「取 disp32 → 得到当前表基址」，即使 mod 换过表也能读对。
SITE_A_DISP = 0x549A43     # mov esi,[eax*4 + A]
SITE_A_COLS = 0x549A3D     # imul eax,eax, cols   (imm8)
SITE_B_DISP = 0x549F9F     # mov ecx,[edx*4 + B]
SITE_C_DISP = 0x54A0CF     # mov ecx,[edx*4 + C]
SITE_SND_DISP = 0x54B9CA   # mov esi,[ecx + soundtab]
SP_PTR_TABLE = 0x1E85934   # 10 个 dword，战法组表指针
# 原版战法组表的 10 个指针（.data 段 BSS，地址固定，不随进程变化）。
# 扩展补丁只改 0x1E85934 那张指针表，这 10 张原表原地不动，可随时读。
SP_ORIG_PTRS = [0x1EAE260, 0x1EAE5E8, 0x1EAE970, 0x1EAECF8, 0x1EAF080,
                0x1EAF790, 0x1EAF408, 0x1EAFB18, 0x1EAFEA0, 0x1EB0228]

# 原版（未打补丁时）地址，用于对照
ORIG_A, ORIG_A_ROWS, ORIG_A_COLS = 0x1EAC100, 24, 44
ORIG_B, ORIG_B_ROWS = 0x1EAD180, 45
ORIG_C = 0x1EAD9F0
ORIG_SP_ROWS, ORIG_SP_COLS = 45, 5

B_COLS = 12
C_COLS = 12
SP_TYPES = 10
SP_COLS = 5
MAX_ROW = 1024            # 声型上界（扩容后 1024 行）

# ---------------- soundID 表 ----------------
SND_TAB0 = 0x1E9F200      # gid 0 的条目
SND_GID0 = 204            # 代码里引用的起点 gid
SND_SLOT = 16
SND_NGID = 3308           # 原版条目数（gid 0..3307）

# ---------------- 武将表 ----------------
WJ_COUNT = 1300
WJ_STRIDE = 292
WJ_MING = 0x00
WJ_XING = 0x05
WJ_ZI = 0x23
WJ_SND = 0xDC             # 声型字段：bit6..15（10 位）
WJ_ANCHOR_IDX = 67
WJ_ANCHOR_NAME = '關羽'
WJ_ANCHOR_ZI = '雲長'

# ---------------- 语音目录 ----------------
VOICE_SUB = {'Battle': 'Battle', 'Strategy': 'Strategy'}


_CFG = None      # 进程内缓存：主线程一屏要算 4.7 万格，每次去读一遍 json 太贵


def _cfg():
    """取配置（内部用，返回的是缓存本体，**别改**）。"""
    global _CFG
    if _CFG is None:
        c = {'game': DEFAULT_GAME, 'last_voice_dir': None}
        if os.path.exists(CONFIG_FILE):
            try:
                c.update(json.load(open(CONFIG_FILE, encoding='utf-8')))
            except Exception:
                pass
        _CFG = c
    return _CFG


def load_config():
    """配置副本。想改配置就改副本，再 save_config 写回去。"""
    return dict(_cfg())


def save_config(cfg):
    global _CFG
    json.dump(cfg, open(CONFIG_FILE, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    _CFG = None                      # 下次读盘，保证跨进程改动能被看到


def game_dir():
    return _cfg().get('game') or DEFAULT_GAME


def exe_path():
    return os.path.join(game_dir(), EXE_NAME)


def voice_dir(which=''):
    """which: '' 或 'Battle' / 'Strategy'"""
    return os.path.join(game_dir(), 'SND', 'VOICE', which) if which \
        else os.path.join(game_dir(), 'SND', 'VOICE')


def fingerprint(path=None):
    """返回 (size, md5)。28MB 全量哈希约 100ms，只在启动时算一次。"""
    p = path or exe_path()
    h = hashlib.md5()
    size = 0
    with open(p, 'rb') as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            size += len(b)
            h.update(b)
    return size, h.hexdigest()


def check_version(path=None):
    """返回 (ok, 说明)。指纹不符时 ok=False。"""
    p = path or exe_path()
    if not os.path.exists(p):
        return False, '找不到游戏主程序：%s' % p
    size, md5 = fingerprint(p)
    if size == KNOWN_SIZE and md5 == KNOWN_MD5:
        return True, '版本匹配（%s）' % KNOWN_PE_TAG
    return False, ('此版本未适配。\n\n'
                   '  期望：%d 字节，md5 %s\n  实际：%d 字节，md5 %s\n'
                   '本工具只支持 Steam 繁中 PK 版，地址偏移与内存结构与其绑定；\n'
                   '换成其它版本继续改会直接让游戏崩溃。'
                   % (KNOWN_SIZE, KNOWN_MD5, size, md5))
