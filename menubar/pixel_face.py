#!/usr/bin/env python3
"""8-bit pixel-art face (hair + beard), the Backroom logo. Writes menubar/face.png (transparent) and, with --icon,
renders it on a dark rounded square into AppIcon.iconset for iconutil. Stdlib only (PNG written by hand)."""
import struct
import sys
import zlib
from pathlib import Path

# 16x16. . transparent, H hair, S skin, E eye, B beard, M mouth
FACE = [
    "................",
    "...HHHHHHHHHH...",
    "..HHHHHHHHHHHH..",
    "..HHHHHHHHHHHH..",
    "..HHSSSSSSSSHH..",
    "..HSSSSSSSSSSH..",
    "..HSESSSSSESSH..",
    "..HSSSSSSSSSSH..",
    "..HSSSSSSSSSSH..",
    "..BBSSSSSSSSBB..",
    "..BBBBBBBBBBBB..",
    "..BBBBBMMBBBBB..",
    "..BBBBBBBBBBBB..",
    "..BBBBBBBBBBBB..",
    "...BBBBBBBBBB...",
    "................",
]
COLORS = {
    "H": (18, 18, 22, 255),
    "S": (236, 190, 150, 255),
    "E": (28, 28, 40, 255),
    "B": (24, 24, 28, 255),
    "M": (150, 70, 70, 255),
}


def png(width, height, pixels):
    raw = b"".join(b"\x00" + b"".join(struct.pack("4B", *pixels[y * width + x]) for x in range(width)) for y in range(height))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def face_pixels(scale):
    n = 16 * scale
    out = []
    for y in range(n):
        for x in range(n):
            c = FACE[y // scale][x // scale]
            out.append(COLORS.get(c, (0, 0, 0, 0)))
    return n, out


def rounded_bg(size, px, py, color_top, color_bottom, radius, inset):
    """Background gradient inside a rounded rect."""
    img = []
    for y in range(size):
        t = y / max(1, size - 1)
        col = tuple(int(color_top[i] + (color_bottom[i] - color_top[i]) * t) for i in range(3)) + (255,)
        for x in range(size):
            inside = inset <= x < size - inset and inset <= y < size - inset
            if inside:
                # corner rounding
                cx = min(max(x, inset + radius), size - inset - radius)
                cy = min(max(y, inset + radius), size - inset - radius)
                if (x - cx) ** 2 + (y - cy) ** 2 > radius ** 2:
                    inside = False
            img.append(col if inside else (0, 0, 0, 0))
    return img


def icon(size):
    scale = max(1, int(size * 0.62) // 16)
    n, face = face_pixels(scale)
    img = rounded_bg(size, 0, 0, (214, 220, 236), (150, 160, 196), int(size * 0.18), int(size * 0.08))
    ox = (size - n) // 2
    oy = (size - n) // 2
    for y in range(n):
        for x in range(n):
            p = face[y * n + x]
            if p[3]:
                img[(y + oy) * size + x + ox] = p
    return png(size, size, img)


def main():
    here = Path(__file__).parent
    n, px = face_pixels(16)
    (here / "face.png").write_bytes(png(n, n, px))
    if "--icon" in sys.argv:
        out = here / "AppIcon.iconset"
        out.mkdir(exist_ok=True)
        for s in (16, 32, 128, 256, 512):
            (out / f"icon_{s}x{s}.png").write_bytes(icon(s))
            (out / f"icon_{s}x{s}@2x.png").write_bytes(icon(s * 2))
        print(out)


if __name__ == "__main__":
    main()
