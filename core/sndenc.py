# -*- coding: utf-8 -*-
"""音频 -> 游戏 g1l：mp3 / wav / ogg / flac … 统一转成 Ogg Vorbis 再封容器。

为什么要带一个 DLL
------------------
游戏的 g1l = `_L1G`(28B) + `KVS`(32B) + Ogg Vorbis（前 256 字节按位置异或），
见 core/g1l.py。解码试听早就能做，但**反过来编码**需要真正的 Vorbis 编码器：
Windows 自带的 MCI / Media Foundation 都只解码不编码 Vorbis，纯 Python 写一套
Vorbis 编码器也不现实。

`libsndfile 1.2.2` 的 Windows x64 DLL（2.3 MB）正好把这事全包了：
    WAV / MP3 / OGG / FLAC / AIFF … 读 -> PCM float -> OGG Vorbis 写
用 ctypes 直接调它，不依赖 numpy / cffi / soundfile 这些包（打包脚本把 numpy
排除掉了，soundfile 又硬依赖 numpy，import 就会炸）。

DLL 放 `assets/bin/libsndfile_x64.dll`，打包时 --add-binary 进 exe，
源码运行时也从这个位置读；再兜底找 _soundfile_data / 系统 PATH。

文件名带中文时用 `sf_wchar_open`（宽字符版），`sf_open` 在 Windows 上是 ANSI，
中文路径会直接打不开。
"""
import ctypes
import os
import struct
import sys
import tempfile

from . import config, g1l

DLL_NAME = 'libsndfile_x64.dll'

# libsndfile 常量（sndfile.h）
SFM_READ, SFM_WRITE = 0x10, 0x20
SF_FORMAT_OGG = 0x200000
SF_FORMAT_VORBIS = 0x0060
SFC_SET_VBR_ENCODING_QUALITY = 0x1060
# 主要容器，只用于把源格式显示给人看
FORMAT_NAMES = {
    0x010000: 'WAV', 0x020000: 'AIFF', 0x030000: 'AU', 0x040000: 'RAW',
    0x170000: 'FLAC', 0x180000: 'CAF', 0x200000: 'OGG', 0x230000: 'MP3',
}

AUDIO_EXT = frozenset(('.mp3', '.wav', '.ogg', '.oga', '.flac', '.aiff',
                       '.aif', '.au', '.caf', '.wv', '.m4a', '.aac',
                       '.wma', '.g1l', '.kvs'))


class SF_INFO(ctypes.Structure):
    _fields_ = [('frames', ctypes.c_int64),
                ('samplerate', ctypes.c_int),
                ('channels', ctypes.c_int),
                ('format', ctypes.c_int),
                ('sections', ctypes.c_int),
                ('seekable', ctypes.c_int)]


_lib = None
_lib_path = ''


def dll_path():
    """返回能用的 DLL 路径；找不到返回 ''。"""
    cands = [
        os.path.join(config.ASSETS_DIR, 'bin', DLL_NAME),
        os.path.join(config.RES_DIR, 'assets', 'bin', DLL_NAME),
        os.path.join(getattr(config, 'HERE', ''), 'assets', 'bin', DLL_NAME),
    ]
    # 开发环境：soundfile 包自带的 DLL
    try:
        import site
        for d in site.getsitepackages():
            cands.append(os.path.join(d, '_soundfile_data', DLL_NAME))
    except Exception:
        pass
    for p in cands:
        if p and os.path.isfile(p):
            return p
    return ''


def lib():
    """加载 DLL 并绑好函数签名。失败抛 RuntimeError。"""
    global _lib, _lib_path
    if _lib is not None:
        return _lib
    p = dll_path()
    if not p:
        raise RuntimeError('找不到 %s（应随程序一起打包在 assets/bin 里）' % DLL_NAME)
    try:
        l = ctypes.CDLL(p)
    except OSError as e:
        raise RuntimeError('加载音频编码库失败：%s' % e)
    f = ctypes.c_void_p
    n = ctypes.c_int64
    l.sf_wchar_open.argtypes = [ctypes.c_wchar_p, ctypes.c_int,
                                ctypes.POINTER(SF_INFO)]
    l.sf_wchar_open.restype = f
    l.sf_open.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.POINTER(SF_INFO)]
    l.sf_open.restype = f
    l.sf_close.argtypes = [f]
    l.sf_close.restype = ctypes.c_int
    l.sf_readf_float.argtypes = [f, ctypes.POINTER(ctypes.c_float), n]
    l.sf_readf_float.restype = n
    l.sf_writef_float.argtypes = [f, ctypes.POINTER(ctypes.c_float), n]
    l.sf_writef_float.restype = n
    l.sf_strerror.argtypes = [f]
    l.sf_strerror.restype = ctypes.c_char_p
    l.sf_command.argtypes = [f, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    l.sf_command.restype = ctypes.c_int
    l.sf_version_string.restype = ctypes.c_char_p
    _lib, _lib_path = l, p
    return l


def available():
    """给界面用：能不能编码（不能的话批量导入按钮要禁掉并说明）。"""
    try:
        return bool(lib())
    except Exception:
        return False


def _err(l):
    try:
        return l.sf_strerror(None).decode('utf-8', 'replace')
    except Exception:
        return '未知错误'


def _open_read(l, path):
    info = SF_INFO()
    h = l.sf_wchar_open(os.path.abspath(path), SFM_READ, ctypes.byref(info))
    if not h:
        raise RuntimeError('读不了这个音频文件：%s' % _err(l))
    return h, info


def read_pcm(path):
    """任意音频 -> (float 数组, 帧数, 采样率, 声道, 源格式名)。

    一次性读进内存：游戏语音都是几秒的短句，最长也就几 MB float，
    比写流式编码器简单得多，也不容易出错。
    """
    l = lib()
    h, info = _open_read(l, path)
    try:
        if info.frames <= 0 or info.samplerate <= 0 or info.channels <= 0:
            raise RuntimeError('音频信息不完整（帧/采样率/声道）')
        # 防止异常文件把内存吃光：上限约 10 分钟立体声
        if info.frames * info.channels > 44100 * 600 * 2:
            raise RuntimeError('音频太长（超过 10 分钟），不像一条游戏语音')
        cnt = info.frames * info.channels
        buf = (ctypes.c_float * cnt)()
        got = l.sf_readf_float(h, buf, info.frames)
        if got <= 0:
            raise RuntimeError('音频里没有可读取的数据：%s' % _err(l))
        fmt = FORMAT_NAMES.get(info.format & 0xFFFF0000, '音频')
        return buf, got, info.samplerate, info.channels, fmt
    finally:
        l.sf_close(h)


def encode_ogg(path, buf, frames, rate, channels, quality=0.6):
    """PCM -> Ogg Vorbis 文件，返回路径。

    这里**不能**调 `SFC_SET_VBR_ENCODING_QUALITY`（quality 参数只为兼容旧调用
    保留，不再生效）。实测 libsndfile 1.2.2 在 SFM_WRITE 下接到这个命令会
    重新初始化 Vorbis 编码器、再写一套识别头 + 码本头，产出「两个逻辑流
    串联」的 ogg（页 0/1 一套头、页 2/3 又一套头，音频挂在第二个 serial 上）：

        Windows MCI `type mpegvideo` 打开 -> rc=277「初始化 MCI 时发生问题」
        libsndfile 自己读            -> Unspecified internal error

    游戏解码器同样可能只认单流。所以固定用 libsndfile 的默认 VBR 质量，
    保证写出来的是一套头、一个 serial 的标准 Ogg Vorbis。
    """
    l = lib()
    info = SF_INFO()
    info.samplerate, info.channels = rate, channels
    info.format = SF_FORMAT_OGG | SF_FORMAT_VORBIS
    h = l.sf_wchar_open(os.path.abspath(path), SFM_WRITE, ctypes.byref(info))
    if not h:
        raise RuntimeError('创建 Ogg 文件失败：%s' % _err(l))
    try:
        wrote = l.sf_writef_float(h, buf, frames)
        if wrote != frames:
            raise RuntimeError('编码中断（写了 %d / %d 帧）' % (wrote, frames))
    finally:
        l.sf_close(h)
    return path


def write_g1l(ogg_bytes, dst):
    """Ogg Vorbis 字节 -> 游戏 g1l 文件。

    容器字段全部照原版：_L1G 28 字节头、KVS 32 字节头（无循环）、
    payload 前 256 字节按位置异或。用 g1l.read_ogg() 能原样解回来。
    """
    p = bytearray(ogg_bytes)
    for i in range(min(len(p), g1l.XOR_LEN)):
        p[i] ^= i & 0xFF
    kvs = g1l.KVS_HEADER.pack(b'KOVS', len(p), 0, 0, 1, 0, 0, 0) + bytes(p)
    head = struct.pack('<4s4s5I', b'_L1G', b'0000', 28 + len(kvs),
                       0x1C, 0, 1, 0x1C)
    tmp = dst + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(head + kvs)
    os.replace(tmp, dst)
    return dst


def _is_vorbis_ogg(blob):
    """Ogg 里第一页的识别头是不是 Vorbis（是就直接封，别二次编码掉质量）。"""
    return blob[:4] == b'OggS' and b'\x01vorbis' in blob[:256]


def convert(src, dst, quality=0.6):
    """把一个音频文件转成游戏 g1l 写到 dst。返回说明 dict。

    三条路：
      .g1l/.kvs -> 解出 ogg 直接重封（本身就是游戏格式，不重编码）
      .ogg      -> Vorbis 直接封；Opus 等走重编码
      其它      -> libsndfile 解码成 PCM，再编码成 Ogg Vorbis
    """
    if not os.path.isfile(src):
        raise RuntimeError('文件不存在：%s' % src)
    ext = os.path.splitext(src)[1].lower()
    blob = None
    info = {'src': src, 'dst': dst, 'codec': '', 'rate': 0,
            'channels': 0, 'duration': 0.0, 'size': 0}

    if ext in ('.g1l', '.kvs'):
        blob = g1l.read_ogg(src)
        if blob:
            info['codec'] = '游戏 g1l 直接沿用'
        else:
            raise RuntimeError('这个 g1l 里解不出 Ogg 数据')
    elif ext in ('.ogg', '.oga'):
        with open(src, 'rb') as f:
            d = f.read()
        if _is_vorbis_ogg(d):
            blob, info['codec'] = d, 'Ogg Vorbis 直接封包'
    if blob is None:
        buf, frames, rate, channels, fmt = read_pcm(src)
        tmp = os.path.join(tempfile.gettempdir(),
                           's12vs_%d.ogg' % os.getpid())
        try:
            encode_ogg(tmp, buf, frames, rate, channels, quality)
            with open(tmp, 'rb') as f:
                blob = f.read()
            info['codec'] = '%s -> Ogg Vorbis' % fmt
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    if not _is_vorbis_ogg(blob):
        raise RuntimeError('编码结果不是 Ogg Vorbis（%s）' % info['codec'])
    i = g1l.ogg_info(blob)
    info.update(rate=i['rate'], channels=i['channels'],
                duration=i['duration'], size=len(blob))
    write_g1l(blob, dst)
    return info
