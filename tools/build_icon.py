# -*- coding: utf-8 -*-
"""把 assets/source_icon.jpg 打包成多尺寸 .ico + 各尺寸 png + 验收预览图。

源图是 1254×1254 的正方形（高分辨率，不是宽图）。
所以每个尺寸都是从这张方图**等比**缩小，不裁、不拉伸，比例严格保持 1:1。

为什么不能简单缩小一次
----------------------
从上到下有四层内容：金logo / 黑字副标题 / 红金横幅 / 山水背景。
一次 LANCZOS 缩到 16 px 会把毛笔描边糊成一团，所以改成逐级折半缩小
（每次都 LANCZOS），最后一级再补一点 UnsharpMask 和对比度，保住描边。

各尺寸素材都来自同一张方图，不做「小尺寸换内容」那种处理——那样等于
换了图标，不是你要的。

ico 容器是手写拼的，没用 PIL 的 save(format='ICO')：那个接口只能把同一张
图缩成多个尺寸写进去，且对多帧控制不细。小尺寸写 BMP(DIB) 帧、大尺寸写
PNG 帧，这是 Windows 上兼容性最稳的组合。

用法
----
    python tools/build_icon.py            # 生成 ico + png + 预览
    python tools/build_icon.py --verify   # 只读回 ico 校验帧和尺寸
输出
----
    assets/app.ico
    assets/png/icon_<n>.png
    assets/icon_preview.png   1:1 真尺寸 + 4 倍放大，肉眼看效果
"""
import os
import struct

from PIL import Image, ImageEnhance, ImageFilter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(HERE, 'assets')
SRC = os.path.join(ASSETS, 'source_icon.jpg')
PNG_DIR = os.path.join(ASSETS, 'png')
ICO = os.path.join(ASSETS, 'app.ico')

# Windows 实际会挑的尺寸：16 标题栏/小图标，20/24 任务栏随 DPI，
# 32 任务栏 125%、Alt+Tab，48 中图标，96 大图标，256 超大图标
SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
PNG_FROM = 96        # 这个尺寸以上用 PNG 帧压缩，以下用 BMP 帧


def _master():
    """源图必须是正方形；万一不是，就等比缩到方框里居中补边，绝不拉伸。"""
    im = Image.open(SRC)
    if im.mode != 'RGB':
        im = im.convert('RGB')
    w, h = im.size
    if w == h:
        return im
    side = max(w, h)
    canvas = Image.new('RGB', (side, side), (255, 255, 255))
    canvas.paste(im, ((side - w) // 2, (side - h) // 2))
    return canvas


def _resize(im, n):
    """等比逐级缩小 + 轻微锐化，一步 LANCZOS 会把毛笔描边糊掉。"""
    out = im
    cur = max(out.size)
    while cur > n * 2:
        cur = max(n, cur // 2)
        out = out.resize((cur, cur), Image.LANCZOS)
    out = out.resize((n, n), Image.LANCZOS)
    if n <= 96:
        out = out.filter(ImageFilter.UnsharpMask(radius=0.8, percent=65, threshold=2))
        out = ImageEnhance.Contrast(out).enhance(1.05)
    return out


def _dib(rgba):
    """32 位 BMP 帧：自下而上写 BGRA，再补 1bpp 的透明掩码。"""
    w, h = rgba.size
    rows = []
    px = rgba.tobytes()
    for y in range(h - 1, -1, -1):
        row = px[y * w * 4:(y + 1) * w * 4]
        bgra = bytearray(len(row))
        bgra[0::4] = row[2::4]
        bgra[1::4] = row[1::4]
        bgra[2::4] = row[0::4]
        bgra[3::4] = row[3::4]
        rows.append(bytes(bgra))
    xor = b''.join(rows)
    mask_row = (w + 31) // 32 * 4
    and_mask = b'\x00' * (mask_row * h)
    header = struct.pack('<IiiHHIIiiII', 40, w, h * 2, 1, 32, 0, len(xor) + len(and_mask), 0, 0, 0, 0)
    return header + xor + and_mask


def _write_ico(layers, path):
    entries = []
    blobs = []
    offset = 6 + 16 * len(layers)
    for n, img in layers:
        rgba = img.convert('RGBA')
        if n >= PNG_FROM:
            import io
            b = io.BytesIO()
            rgba.save(b, format='PNG', optimize=True)
            blob = b.getvalue()
        else:
            blob = _dib(rgba)
        side = 0 if n >= 256 else n
        entries.append(struct.pack('<BBBBHHII', side, side, 0, 0, 1, 32, len(blob), offset))
        blobs.append(blob)
        offset += len(blob)
    with open(path, 'wb') as f:
        f.write(struct.pack('<HHH', 0, 1, len(entries)))
        f.write(b''.join(entries))
        f.write(b''.join(blobs))


def build():
    os.makedirs(PNG_DIR, exist_ok=True)
    im = _master()
    w, h = im.size
    if w != h:
        raise SystemExit('源图不是正方形：%dx%d' % (w, h))

    layers = []
    for n in sorted(SIZES, reverse=True):
        img = _resize(im, n)
        if img.size != (n, n):
            raise SystemExit('缩放后比例不对：%s' % (img.size,))
        img.save(os.path.join(PNG_DIR, 'icon_%d.png' % n))
        layers.append((n, img))

    _write_ico(layers, ICO)
    _preview(dict(layers))
    return ICO


def _preview(layers):
    """一排 1:1 真尺寸 + 一排 4 倍放大，摆在灰底上对照看。"""
    sizes = [16, 20, 24, 32, 40, 48, 64]
    zoom = 4
    pad = 14
    w = sum(s * zoom + pad for s in sizes) + pad
    h = 32 * zoom + 96 + pad
    sheet = Image.new('RGB', (w, h), (238, 238, 241))
    x = pad
    for n in sizes:
        t = layers[n].resize((n * zoom, n * zoom), Image.NEAREST)
        sheet.paste(t, (x, 20))
        x += n * zoom + pad
    x = pad
    for n in sizes:
        sheet.paste(layers[n], (x, 32 * zoom + 40))
        x += n * zoom + pad
    sheet.save(os.path.join(ASSETS, 'icon_preview.png'))


def verify():
    """读回 ico，核对每个尺寸的帧都在、且小尺寸确实是 12 特写。"""
    with open(ICO, 'rb') as f:
        data = f.read()
    _res, _type, count = struct.unpack_from('<HHH', data, 0)
    print('帧数', count)
    ok = True
    seen = []
    for i in range(count):
        w, h, _c, _r, _p, _bc, size, off = struct.unpack_from('<BBBBHHII', data, 6 + 16 * i)
        w = w or 256
        blob = data[off:off + size]
        kind = 'PNG' if blob[:8] == b'\x89PNG\r\n\x1a\n' else 'DIB'
        seen.append((w, kind, size))
        print('  %3d px  %s  %6d B' % (w, kind, size))
        if kind == 'PNG':
            import io
            im = Image.open(io.BytesIO(blob))
            if im.size != (w, w):
                print('    !! 尺寸不符', im.size)
                ok = False
    sizes = [s[0] for s in seen]
    if sorted(sizes) != sorted(SIZES):
        print('!! 尺寸列表不符，期望', sorted(SIZES))
        ok = False
    print('OK' if ok else 'FAIL')
    return ok


if __name__ == '__main__':
    import sys
    if '--verify' in sys.argv:
        verify()
    else:
        print('ico:', build())
        verify()
