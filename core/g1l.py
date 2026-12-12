# -*- coding: utf-8 -*-
"""g1l / kvs 容器：解开就是标准 Ogg Vorbis，可以直接试听。

结构（实证，2026-11-08 用 3221 个文件核对）
--------------------------------------------
    g1l  = 28 字节 _L1G 头 + KVS 容器
    kvs  = KVS 容器
    KVS  = 32 字节头 + payload

    _L1G 头
        00  "_L1G"      魔数
        04  "0000"      版本
        08  u32         文件总长
        0C  u32         0x1C（KVS 容器起点）
        10  u32         0
        14  u32         块数（=1）
        18  u32         0x1C
    KVS 头（struct '<4s7i'，32 字节）
        00  "KOVS"      魔数（也见 "KVS\\0"）
        04  int32       payload 长度
        08  int32       循环起点（采样）
        0C  int32       循环终点（采样）
        10  int32       无循环=1 / 有循环=0
        14..1C          0
    payload = Ogg Vorbis 字节流，**前 256 字节按位置异或**

加密/解密是同一个操作（XOR 对合）：
        payload[i] ^= i & 0xFF        （仅 0 <= i < 0x100）

所以文件开头看到的是 "OfeP" 而不是 "OggS"：
        'O'^0='O'  'f'^1='g'  'e'^2='g'  'P'^3='S'

之前的错误结论
--------------
曾判定「KOEI 抽走头两页（识别头+码本），所以放不了」——这是错的。
"vorbis" 魔数搜不到只是因为它落在被异或的 256 字节内。解密后页 0/1/2/3 齐全：
        #0 type=2 seq=0  "01 vorbis"      识别头
        #1 type=0 seq=1  "03 vorbis"      注释 + 码本
        #2 type=0 seq=2  音频
        #3 type=4 seq=3  结束
算法依据：Koei Tecmo 系 KVS 格式的公开实现（Harklight 等开源工具）一致。
"""
import os
import struct

XOR_LEN = 0x100
KVS_HEADER = struct.Struct('<4s7i')
KVS_HEADER_SIZE = KVS_HEADER.size      # 32
VALID_MAGIC = (b'KOVS', b'KVS\x00')


def _find_container(data):
    """返回 (KVS 容器在文件里的偏移, 容器类型)。找不到返回 (-1, None)。"""
    if data[:4] in VALID_MAGIC:
        return 0, 'kvs'
    if data[:4] == b'_L1G':
        # 头部 +0x0C 是容器起点；给的值不对时按 0x1C 兜底
        off = struct.unpack_from('<I', data, 0x0C)[0] if len(data) >= 0x10 else 0x1C
        if off <= 0 or off + KVS_HEADER_SIZE > len(data) or data[off:off + 4] not in VALID_MAGIC:
            off = 0x1C
        if data[off:off + 4] in VALID_MAGIC:
            return off, 'g1l'
    # 兜底：扫前 256 字节
    for off in range(0, min(256, max(0, len(data) - 4))):
        if data[off:off + 4] in VALID_MAGIC:
            return off, 'raw'
    return -1, None


def container(path):
    """判断容器类型：'_L1G' / 'KOVS' / '其他'"""
    with open(path, 'rb') as f:
        head = f.read(8)
    if head[:4] == b'_L1G':
        return '_L1G'
    if head[:4] in VALID_MAGIC:
        return 'KOVS'
    return '其他'


def read_ogg(path):
    """g1l / kvs -> 完整 ogg 字节。失败返回 None。

    解密只动 payload 的前 256 字节，其余原样，所以大文件也只是切片 + 一次小循环。
    """
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    if len(data) < KVS_HEADER_SIZE:
        return None
    off, _kind = _find_container(data)
    if off < 0:
        return None
    magic, size = struct.unpack_from('<4s i', data, off)
    if magic not in VALID_MAGIC or size <= 0:
        return None
    start = off + KVS_HEADER_SIZE
    end = start + size
    if end > len(data):
        size = len(data) - start
        if size <= 0:
            return None
    payload = bytearray(data[start:start + size])
    limit = min(size, XOR_LEN)
    for i in range(limit):
        payload[i] ^= i & 0xFF
    if payload[:4] != b'OggS':
        return None
    return bytes(payload)


def last_stream(blob):
    """链式 Ogg（文件里有两套以上识别头）时，截出最后一个完整逻辑流。

    正常游戏语音是单流，返回 None。有些编码器会把「只有头的空流」和
    「带音频的流」串在一起，MCI / libsndfile 都读不了；从最后一个
    `\\x01vorbis` 页起点到文件尾正好是完整的一段（识别头 + 码本 + 音频 + EOS）。
    """
    if not blob:
        return None
    starts = []
    i, n = 0, len(blob)
    while i + 27 <= n:
        j = blob.find(b'OggS', i)
        if j < 0 or j + 27 > n:
            break
        nseg = blob[j + 26]
        seg = blob[j + 27:j + 27 + nseg]
        if len(seg) < nseg:
            break
        body_off = j + 27 + nseg
        body_len = sum(seg)
        if blob[body_off:body_off + 7] == b'\x01vorbis':
            starts.append(j)
        i = body_off + body_len
    return blob[starts[-1]:] if len(starts) > 1 else None


def extract_ogg(src, dst):
    """把 ogg 写到 dst。返回 dst 或 None。"""
    ogg = read_ogg(src)
    if not ogg:
        return None
    with open(dst, 'wb') as f:
        f.write(ogg)
    return dst


def ogg_info(blob):
    """粗略解析 ogg：页数、采样率、声道、时长（秒）。"""
    info = {'pages': 0, 'rate': 0, 'channels': 0, 'duration': 0.0,
            'serial': 0, 'granule': 0}
    if not blob:
        return info
    i = 0
    n = len(blob)
    while i + 27 <= n:
        j = blob.find(b'OggS', i)
        if j < 0 or j + 27 > n:
            break
        nseg = blob[j + 26]
        seg = blob[j + 27:j + 27 + nseg]
        if len(seg) < nseg:
            break
        body_len = sum(seg)
        body_off = j + 27 + nseg
        gran = struct.unpack_from('<q', blob, j + 6)[0]
        if info['pages'] == 0:
            info['serial'] = struct.unpack_from('<I', blob, j + 14)[0]
        info['pages'] += 1
        if gran > info['granule']:
            info['granule'] = gran
        # 页 0 的 body 是识别头：01 'vorbis' + ver(4) + 声道(1) + 采样率(4)
        if info['pages'] == 1 and body_len >= 16:
            body = blob[body_off:body_off + body_len]
            if body[:7] == b'\x01vorbis':
                info['channels'] = body[11]
                info['rate'] = struct.unpack_from('<I', body, 12)[0]
        i = body_off + body_len
    if info['rate']:
        info['duration'] = round(info['granule'] / float(info['rate']), 2)
    return info


def probe(path):
    """给界面用的一行判断（现在解开就能播，不再需要外部转换器）。"""
    if not os.path.exists(path):
        return {'ok': False, 'reason': '文件不存在'}
    kind = container(path)
    ogg = read_ogg(path)
    if not ogg:
        return {'ok': False, 'container': kind,
                'reason': '%s 容器里没有可解开的 ogg 数据' % kind}
    info = ogg_info(ogg)
    return {'ok': True, 'container': kind, 'pages': info['pages'],
            'rate': info['rate'], 'channels': info['channels'],
            'duration': info['duration'], 'size': len(ogg),
            'reason': '可试听（%.2f 秒 / %d Hz / %d 声道）'
                      % (info['duration'], info['rate'], info['channels'])}


def extract_payload(src, dst):
    """兼容旧接口：现在直接给出可播放的 ogg。"""
    return extract_ogg(src, dst)
