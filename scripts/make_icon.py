#!/usr/bin/env python
"""生成 JunkCleaner 图标（纯标准库，无 Pillow）。

用法： python scripts/make_icon.py [输出路径]
"""

from __future__ import annotations

import os
import struct
import sys
import zlib

BG_TOP = (79, 142, 247)
BG_BOTTOM = (26, 54, 128)
WHITE = (248, 250, 252)

BG_CX = BG_CY = 0.5
BG_HW = BG_HH = 0.47
BG_R = 0.215
LID_CX, LID_CY, LID_HW, LID_HH, LID_R = 0.5, 0.352, 0.243, 0.036, 0.030
H_CX, H_CY, H_HW, H_HH, H_R = 0.5, 0.286, 0.086, 0.070, 0.070
HI_CY, HI_HW, HI_HH, HI_R = 0.300, 0.048, 0.060, 0.048
BODY_Y0, BODY_Y1 = 0.406, 0.872
BODY_HW_TOP, BODY_HW_BOTTOM = 0.205, 0.166
SLIT_CENTERS = (0.436, 0.5, 0.564)
SLIT_HW, SLIT_Y0, SLIT_Y1 = 0.0145, 0.458, 0.822


def _in_rr(x, y, cx, cy, hw, hh, r):
    dx = abs(x - cx)
    dy = abs(y - cy)
    if dx > hw or dy > hh:
        return False
    ix, iy = hw - r, hh - r
    if dx <= ix or dy <= iy:
        return True
    return (dx - ix) ** 2 + (dy - iy) ** 2 <= r * r


def _body_hw(y):
    if y < BODY_Y0 or y > BODY_Y1:
        return -1.0
    t = (y - BODY_Y0) / (BODY_Y1 - BODY_Y0)
    return BODY_HW_TOP - (BODY_HW_TOP - BODY_HW_BOTTOM) * t


def render(high: int) -> bytearray:
    buf = bytearray(high * high * 4)
    inv = 1.0 / high
    for py in range(high):
        y = (py + 0.5) * inv
        t = (y - (BG_CY - BG_HH)) / (BG_HH * 2)
        t = 0.0 if t < 0 else (1.0 if t > 1 else t)
        br = BG_TOP[0] + (BG_BOTTOM[0] - BG_TOP[0]) * t
        bg = BG_TOP[1] + (BG_BOTTOM[1] - BG_TOP[1]) * t
        bb = BG_TOP[2] + (BG_BOTTOM[2] - BG_TOP[2]) * t
        bh = _body_hw(y)
        lid_row = abs(y - LID_CY) <= LID_HH
        handle_row = (H_CY - H_HH) <= y <= (H_CY + H_HH)
        slit_row = SLIT_Y0 <= y <= SLIT_Y1
        row = py * high * 4
        for px in range(high):
            x = (px + 0.5) * inv
            i = row + px * 4
            if not _in_rr(x, y, BG_CX, BG_CY, BG_HW, BG_HH, BG_R):
                continue
            white = False
            if lid_row and _in_rr(x, y, LID_CX, LID_CY, LID_HW, LID_HH, LID_R):
                white = True
            elif handle_row and _in_rr(x, y, H_CX, H_CY, H_HW, H_HH, H_R) \
                    and not _in_rr(x, y, H_CX, HI_CY, HI_HW, HI_HH, HI_R):
                white = True
            elif bh > 0 and abs(x - 0.5) <= bh:
                cut = slit_row and any(abs(x - c) <= SLIT_HW for c in SLIT_CENTERS)
                white = not cut
            if white:
                buf[i], buf[i + 1], buf[i + 2] = WHITE
            else:
                buf[i], buf[i + 1], buf[i + 2] = int(br), int(bg), int(bb)
            buf[i + 3] = 255
    return buf


def downsample(src, sw, sh, dw, dh):
    out = bytearray(dw * dh * 4)
    for y in range(dh):
        y0, y1 = y * sh // dh, max(y * sh // dh + 1, (y + 1) * sh // dh)
        for x in range(dw):
            x0, x1 = x * sw // dw, max(x * sw // dw + 1, (x + 1) * sw // dw)
            sr = sg = sb = sa = count = 0
            for yy in range(y0, y1):
                base = (yy * sw) * 4
                for xx in range(x0, x1):
                    p = base + xx * 4
                    a = src[p + 3]
                    if a:
                        sr += src[p] * a
                        sg += src[p + 1] * a
                        sb += src[p + 2] * a
                        sa += a
                    count += 1
            o = (y * dw + x) * 4
            if sa:
                out[o], out[o + 1], out[o + 2] = min(255, sr // sa), min(255, sg // sa), min(255, sb // sa)
            out[o + 3] = sa // count if count else 0
    return out


def png_bytes(rgba, w, h):
    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def dib_bytes(rgba, w, h):
    header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0, w * h * 4, 0, 0, 0, 0)
    pixels = bytearray()
    for y in range(h - 1, -1, -1):
        row = (y * w) * 4
        for x in range(w):
            p = row + x * 4
            a = rgba[p + 3]
            pixels += b"\x00\x00\x00\x00" if a == 0 else bytes((rgba[p + 2], rgba[p + 1], rgba[p], a))
    mask = bytes((((w + 31) // 32) * 4) * h)
    return header + bytes(pixels) + mask


def ico_bytes(images, png_from=128):
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = payload = b""
    for size, rgba, png in images:
        data = png if size >= png_from else dib_bytes(rgba, size, size)
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        payload += data
    return header + entries + payload


def main() -> int:
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(root, "assets", "junkcleaner.ico")
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)

    sizes = (256, 128, 64, 48, 32, 24, 16)
    high = max(sizes) * 4
    print(f"渲染 {high}x{high} ...", flush=True)
    cur = render(high)
    cur_size = high
    images = []
    for size in sorted(sizes, reverse=True):
        if size != cur_size:
            cur = downsample(cur, cur_size, cur_size, size, size)
            cur_size = size
        images.append((size, bytes(cur), png_bytes(cur, size, size)))
        print(f"  {size}x{size}", flush=True)

    with open(out, "wb") as fh:
        fh.write(ico_bytes(images))
    print(f"已写出 {out}（{os.path.getsize(out)/1024:.1f} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
