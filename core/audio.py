# -*- coding: utf-8 -*-
"""试听：g1l/kvs -> 解密成 ogg -> 用系统 MCI 播放。

为什么用 MCI
------------
Windows 自带的 `mciSendStringW` 配合 `type mpegvideo` 能直接播放 Ogg Vorbis
（实测 length=1220ms，与解析出的时长一致），不需要装任何第三方库或播放器。

流程
----
    g1l/kvs  --(core.g1l.read_ogg)-->  ogg  --(缓存到磁盘)-->  MCI 播放

缓存按「源文件路径 + 修改时间 + 大小」算键，源文件一变就自动重新解，
避免换了录音还在播旧声音。

MCI 的 Vorbis 解码器不是什么 ogg 都认（低采样率、非常规码本、链式流都可能
初始化失败，报 277）。所以 open 失败时还有一条兜底：用随程序打包的
libsndfile 把 ogg 解成 PCM16 WAV，改走 `type waveaudio`，那个是 Windows
自带的，一定能播。链式流 libsndfile 也读不了，先用 g1l.last_stream()
裁出最后一个逻辑流。
"""
import ctypes
import hashlib
import os
import tempfile

from core import config, g1l

_mci = None


def _api():
    global _mci
    if _mci is None:
        _mci = ctypes.windll.winmm.mciSendStringW
    return _mci


class Player(object):
    """一次只播一条；播新的会自动停掉旧的。"""

    ALIAS = 's12studio'

    def __init__(self, cache_dir=None):
        self.cache_dir = cache_dir or os.path.join(config.DATA_DIR, 'cache', 'ogg')
        os.makedirs(self.cache_dir, exist_ok=True)
        self.current = ''
        self._last_src = ''

    # ---------- 底层 ----------
    def _cmd(self, command):
        buf = ctypes.create_unicode_buffer(512)
        rc = _api()(command, buf, 512, 0)
        return rc, buf.value

    def _close(self):
        self._cmd('close %s' % self.ALIAS)
        self.current = ''

    # ---------- 缓存 ----------
    def ogg_path(self, src):
        """把 g1l/kvs 解成 ogg 放进缓存，返回 ogg 路径（失败返回 ''）。"""
        try:
            st = os.stat(src)
        except OSError:
            return ''
        key = hashlib.md5(('%s|%d|%d' % (os.path.abspath(src), st.st_mtime_ns,
                                         st.st_size)).encode('utf-8')).hexdigest()
        dst = os.path.join(self.cache_dir, key + '.ogg')
        if os.path.exists(dst) and os.path.getsize(dst) > 0:
            return dst
        return g1l.extract_ogg(src, dst) or ''

    # ---------- 兜底：解成 PCM16 WAV ----------
    def _pcm_wav(self, ogg):
        """MCI 不认这个 ogg 时，用 libsndfile 解成 WAV，返回路径（失败 ''）。"""
        try:
            import array
            import wave
            from core import sndenc
            if not sndenc.available():
                return ''
            key = os.path.splitext(os.path.basename(ogg))[0]
            dst = os.path.join(self.cache_dir, key + '.wav')
            if os.path.isfile(dst) and os.path.getsize(dst) > 44:
                return dst
            src = ogg
            try:
                buf, frames, rate, ch, _fmt = sndenc.read_pcm(src)
            except Exception:
                with open(ogg, 'rb') as f:
                    tail = g1l.last_stream(f.read())
                if not tail:
                    return ''
                src = os.path.join(self.cache_dir, key + '_last.ogg')
                with open(src, 'wb') as f:
                    f.write(tail)
                buf, frames, rate, ch, _fmt = sndenc.read_pcm(src)
            if frames <= 0 or rate <= 0 or ch <= 0:
                return ''
            arr = array.array('h', (int(max(-1.0, min(1.0, v)) * 32767)
                                    for v in buf))
            tmp = dst + '.tmp'
            with wave.open(tmp, 'wb') as w:
                w.setnchannels(ch)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(arr.tobytes())
            os.replace(tmp, dst)
            return dst
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except (OSError, UnboundLocalError):
                pass
            return ''

    # ---------- 播放 ----------
    def play(self, src):
        """播放一个 g1l/kvs 文件。返回 (ok, 说明)。"""
        if not src or not os.path.exists(src):
            return False, '文件不存在'
        if src == self._last_src and self.current:
            # 同一条再点一次 = 重播
            self.stop()
        ogg = self.ogg_path(src)
        if not ogg:
            return False, '这个文件解不出音频数据'
        self.stop()
        rc, msg = self._cmd('open "%s" type mpegvideo alias %s' % (ogg, self.ALIAS))
        if rc != 0:
            first_rc = rc
            self._close()
            wav = self._pcm_wav(ogg)
            if wav:
                rc, msg = self._cmd('open "%s" type waveaudio alias %s'
                                    % (wav, self.ALIAS))
            if rc != 0 or not wav:
                self._close()
                return False, '系统播放器打不开（错误码 %d）' % first_rc
        rc, msg = self._cmd('play %s from 0' % self.ALIAS)
        if rc != 0:
            self._close()
            return False, '播放失败（错误码 %d）' % rc
        self.current = src
        self._last_src = src
        return True, '正在播放'

    def stop(self):
        self._close()

    def playing(self):
        """当前是否还在响。"""
        if not self.current:
            return False
        rc, mode = self._cmd('status %s mode' % self.ALIAS)
        return rc == 0 and mode == 'playing'

    def duration_ms(self, src):
        """时长（毫秒），用来显示「1.2 秒」。不依赖播放。"""
        info = g1l.probe(src) if src and os.path.exists(src) else {}
        return int(round((info.get('duration') or 0) * 1000))

    def clear_cache(self):
        n = 0
        for fn in os.listdir(self.cache_dir):
            if fn.lower().endswith('.ogg'):
                try:
                    os.remove(os.path.join(self.cache_dir, fn))
                    n += 1
                except OSError:
                    pass
        return n
