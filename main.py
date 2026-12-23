#!/usr/bin/env python3
"""Zero-G Slurp: a corgi astronaut vs. floating ramen.

Pure-stdlib deterministic renderer. Draws at 2x and box-downsamples
to a 1024x1024 PNG written with a hand-rolled PNG encoder.
"""
import math
import os
import struct
import sys
import zlib

S = 2                 # supersampling factor
W = H = 1024 * S
buf = bytearray(W * H * 3)
clip = None           # optional (cx, cy, r) circular clip, in output coords


def blend(x, y, color, alpha=1.0):
    if x < 0 or y < 0 or x >= W or y >= H:
        return
    if clip is not None:
        cx, cy, r = clip
        if (x / S - cx) ** 2 + (y / S - cy) ** 2 > r * r:
            return
    i = (y * W + x) * 3
    if alpha >= 1.0:
        buf[i], buf[i + 1], buf[i + 2] = color
    else:
        a = alpha
        buf[i] = int(buf[i] * (1 - a) + color[0] * a)
        buf[i + 1] = int(buf[i + 1] * (1 - a) + color[1] * a)
        buf[i + 2] = int(buf[i + 2] * (1 - a) + color[2] * a)


def bbox(x0, y0, x1, y1):
    return (max(0, int(x0 * S)), max(0, int(y0 * S)),
            min(W, int(x1 * S) + 1), min(H, int(y1 * S) + 1))


_tables = {}


def _blend_tables(color, alpha):
    key = (color, alpha)
    if key not in _tables:
        _tables[key] = [bytes(int(v * (1 - alpha) + color[ch] * alpha) for v in range(256))
                        for ch in range(3)]
    return _tables[key]


def _span(y, xa, xb, color, alpha):
    """Fill/blend one supersampled row span [xa, xb)."""
    xa = max(0, xa)
    xb = min(W, xb)
    if xb <= xa:
        return
    i = (y * W + xa) * 3
    j = (y * W + xb) * 3
    if alpha >= 1.0:
        buf[i:j] = bytes(color) * (xb - xa)
    else:
        tables = _blend_tables(color, alpha)
        for ch in range(3):
            buf[i + ch:j:3] = bytes(buf[i + ch:j:3]).translate(tables[ch])


def ellipse(cx, cy, rx, ry, color, alpha=1.0, angle=0.0):
    if angle == 0.0:
        y0, y1 = max(0, int((cy - ry) * S)), min(H, int((cy + ry) * S) + 1)
        for y in range(y0, y1):
            dy = (y / S - cy) / ry
            if abs(dy) >= 1.0:
                continue
            half = rx * math.sqrt(1.0 - dy * dy)
            xa, xb = int((cx - half) * S), int((cx + half) * S) + 1
            if clip is not None:
                ccx, ccy, cr = clip
                cdy = y / S - ccy
                if abs(cdy) >= cr:
                    continue
                chalf = math.sqrt(cr * cr - cdy * cdy)
                xa = max(xa, int((ccx - chalf) * S))
                xb = min(xb, int((ccx + chalf) * S) + 1)
            _span(y, xa, xb, color, alpha)
        return
    rad = max(rx, ry)
    x0, y0, x1, y1 = bbox(cx - rad, cy - rad, cx + rad, cy + rad)
    ca, sa = math.cos(angle), math.sin(angle)
    for y in range(y0, y1):
        dy = y / S - cy
        for x in range(x0, x1):
            dx = x / S - cx
            u = (dx * ca + dy * sa) / rx
            v = (-dx * sa + dy * ca) / ry
            if u * u + v * v <= 1.0:
                blend(x, y, color, alpha)


def ring(cx, cy, rx, ry, width, color, alpha=1.0, angle=0.0):
    # stamp discs along the ellipse perimeter
    circ = math.pi * (rx + ry)
    steps = max(24, int(circ / max(2.0, width / 3.0)))
    ca, sa = math.cos(angle), math.sin(angle)
    for i in range(steps + 1):
        t = 2 * math.pi * i / steps
        ex, ey = rx * math.cos(t), ry * math.sin(t)
        px = cx + ex * ca - ey * sa
        py = cy + ex * sa + ey * ca
        ellipse(px, py, width / 2, width / 2, color, alpha)


def rect(x, y, w, h, color, alpha=1.0, r=0):
    x0, y0, x1, y1 = bbox(x, y, x + w, y + h)
    for yy in range(y0, y1):
        py = yy / S
        for xx in range(x0, x1):
            px = xx / S
            if r:
                qx = max(x + r - px, 0, px - (x + w - r))
                qy = max(y + r - py, 0, py - (y + h - r))
                if qx * qx + qy * qy > r * r:
                    continue
            blend(xx, yy, color, alpha)


def polygon(points, color, alpha=1.0):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x0, y0, x1, y1 = bbox(min(xs), min(ys), max(xs), max(ys))
    n = len(points)
    for y in range(y0, y1):
        py = y / S
        for x in range(x0, x1):
            px = x / S
            inside = False
            j = n - 1
            for i in range(n):
                xi, yi = points[i]
                xj, yj = points[j]
                if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
                    inside = not inside
                j = i
            if inside:
                blend(x, y, color, alpha)


def line(p, q, width, color, alpha=1.0):
    dist = math.hypot(q[0] - p[0], q[1] - p[1])
    steps = max(1, int(dist / max(2.0, width / 3.0)))
    for i in range(steps + 1):
        t = i / steps
        ellipse(p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t,
                width / 2, width / 2, color, alpha)


def polyline(points, width, color, alpha=1.0):
    for a, b in zip(points, points[1:]):
        line(a, b, width, color, alpha)


def bezier(p0, p1, p2, p3, width, color, alpha=1.0, steps=60):
    pts = []
    for i in range(steps + 1):
        t = i / steps
        u = 1 - t
        pts.append((u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
                    u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1]))
    polyline(pts, width, color, alpha)


def arc(cx, cy, r, a0, a1, width, color, alpha=1.0):
    pts = [(cx + r * math.cos(a0 + (a1 - a0) * i / 40),
            cy + r * math.sin(a0 + (a1 - a0) * i / 40)) for i in range(41)]
    polyline(pts, width, color, alpha)


def sparkle(cx, cy, r, color):
    polygon([(cx, cy - r), (cx + r * 0.22, cy - r * 0.22), (cx + r, cy),
             (cx + r * 0.22, cy + r * 0.22), (cx, cy + r),
             (cx - r * 0.22, cy + r * 0.22), (cx - r, cy),
             (cx - r * 0.22, cy - r * 0.22)], color)


FONT = {
    'S': ["01110", "10001", "10000", "01110", "00001", "10001", "01110"],
    'L': ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    'U': ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    'R': ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    'P': ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    '!': ["00100", "00100", "00100", "00100", "00100", "00000", "00100"],
    'Z': ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    'E': ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    'O': ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    '-': ["00000", "00000", "00000", "01110", "00000", "00000", "00000"],
    'G': ["01110", "10001", "10000", "10111", "10001", "10001", "01111"],
    'A': ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    'M': ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    'N': ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    ' ': ["00000"] * 7,
}


def text(x, y, s, scale, color):
    cx = x
    for ch in s:
        glyph = FONT[ch]
        for row_i, row in enumerate(glyph):
            for col_i, bit in enumerate(row):
                if bit == '1':
                    rect(cx + col_i * scale, y + row_i * scale, scale, scale, color)
        cx += 6 * scale


# palette
NAVY = (16, 24, 54)
TEAL = (24, 74, 96)
WALL = (38, 92, 110)
METAL = (148, 178, 190)
DARKMETAL = (70, 96, 110)
WHITE = (250, 250, 246)
SUIT = (240, 242, 240)
SUITSHADE = (196, 208, 214)
ORANGE = (232, 138, 52)
ORANGED = (196, 102, 34)
CREAM = (255, 238, 205)
PINK = (250, 160, 160)
RED = (214, 52, 48)
YELLOW = (250, 196, 60)
NOODLE = (252, 214, 110)
NOODLED = (232, 172, 66)
BROWN = (92, 52, 28)
INK = (38, 30, 34)
BLUE = (52, 132, 216)
GREEN = (74, 178, 110)
CYAN = (140, 220, 235)


def draw():
    global clip
    # --- cabin background gradient ---
    for y in range(H):
        t = y / H
        c = tuple(int(NAVY[i] * (1 - t) + TEAL[i] * t) for i in range(3))
        row = y * W * 3
        buf[row:row + W * 3] = bytes(c) * W
    # wall panels + rivets
    for px in (60, 300, 940):
        line((px, 0), (px, 1024), 4, (20, 52, 72), 0.6)
    line((0, 880), (1024, 880), 5, (20, 52, 72), 0.6)
    for rx in range(40, 1024, 120):
        ellipse(rx, 905, 7, 7, METAL, 0.7)
        ellipse(rx, 38, 7, 7, METAL, 0.5)
    # warm glow behind corgi (stepped for a soft edge)
    for gr, ga in [(400, 0.05), (360, 0.06), (320, 0.07), (280, 0.08), (240, 0.09)]:
        ellipse(420, 540, gr, gr, (255, 196, 120), ga)

    # --- porthole window with Earth (upper right) ---
    wx, wy, wr = 748, 272, 238
    ellipse(wx, wy, wr + 16, wr + 16, DARKMETAL)
    ellipse(wx, wy, wr, wr, METAL)
    clip = (wx, wy, wr - 26)
    ellipse(wx, wy, wr, wr, (8, 14, 40))
    # stars (deterministic pseudo-random)
    seed = 12345
    for _ in range(90):
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        sx = wx - wr + (seed % (2 * wr))
        seed = (seed * 1103515245 + 12345) % (2 ** 31)
        sy = wy - wr + (seed % (2 * wr))
        r = 2 + (seed % 3)
        ellipse(sx, sy, r, r, WHITE, 0.9)
    # Earth
    ex, ey, er = 800, 470, 205
    ellipse(ex, ey, er, er, BLUE)
    ellipse(ex - 70, ey - 120, 95, 62, GREEN, 1.0, -0.5)
    ellipse(ex + 95, ey - 60, 78, 52, GREEN, 1.0, 0.4)
    ellipse(ex - 20, ey + 30, 70, 48, (96, 196, 120), 1.0, 0.3)
    ellipse(ex + 130, ey + 90, 60, 40, GREEN, 1.0, -0.3)
    for cx, cy, rx in [(720, 380, 80, ), (860, 420, 95), (760, 500, 85), (900, 540, 70), (690, 470, 55)]:
        ellipse(cx, cy, rx, 20, WHITE, 0.75)
    ring(ex, ey, er - 4, er - 4, 10, CYAN, 0.55)
    ellipse(wx - 90, wy - 110, 110, 46, WHITE, 0.14, -0.6)  # glass shine
    clip = None
    ring(wx, wy, wr - 13, wr - 13, 26, METAL)
    ring(wx, wy, wr - 28, wr - 28, 6, DARKMETAL)
    for i in range(12):
        a = i * math.pi / 6
        ellipse(wx + (wr - 13) * math.cos(a), wy + (wr - 13) * math.sin(a), 9, 9, DARKMETAL)
        ellipse(wx + (wr - 13) * math.cos(a) - 3, wy + (wr - 13) * math.sin(a) - 3, 3, 3, WHITE, 0.8)

    # --- floating props: flag patch sign, sparkles ---
    sparkle(120, 640, 22, YELLOW)
    sparkle(905, 660, 18, YELLOW)
    sparkle(160, 820, 16, CYAN)
    sparkle(620, 120, 15, WHITE)

    # --- backpack + hose (behind body) ---
    rect(168, 500, 110, 230, RED, 1.0, 34)
    rect(188, 530, 70, 70, (240, 110, 90), 1.0, 16)
    ellipse(223, 660, 24, 24, YELLOW)
    bezier((270, 560), (180, 470), (300, 420), (345, 500), 20, SUITSHADE)
    bezier((270, 560), (180, 470), (300, 420), (345, 500), 9, METAL)

    # --- legs / boots (kicking in zero-g) ---
    ellipse(330, 790, 62, 96, SUIT, 1.0, 0.5)
    ellipse(520, 800, 62, 96, SUIT, 1.0, -0.45)
    ellipse(278, 872, 58, 40, RED, 1.0, 0.5)
    ellipse(578, 880, 58, 40, RED, 1.0, -0.45)
    ellipse(262, 858, 34, 16, (240, 120, 100), 1.0, 0.5)
    ellipse(592, 866, 34, 16, (240, 120, 100), 1.0, -0.45)

    # --- body suit ---
    ellipse(425, 645, 198, 172, SUIT)
    ellipse(425, 700, 150, 118, (226, 233, 236))
    ellipse(425, 665, 112, 96, CREAM, 0.85)          # belly
    ring(425, 645, 198, 172, 7, SUITSHADE)
    # chest control pack
    rect(352, 585, 146, 104, DARKMETAL, 1.0, 20)
    rect(366, 599, 118, 76, (30, 48, 64), 1.0, 14)
    ellipse(392, 625, 15, 15, RED)
    ellipse(432, 625, 15, 15, YELLOW)
    ellipse(472, 625, 15, 15, GREEN)
    rect(380, 652, 90, 12, CYAN, 1.0, 6)
    # mission patch
    ellipse(535, 575, 34, 34, BLUE)
    ring(535, 575, 34, 34, 6, YELLOW)
    sparkle(535, 575, 18, WHITE)
    # suit stripes
    arc(425, 645, 178, 0.25, 1.15, 16, RED, 0.9)
    arc(425, 645, 178, 2.0, 2.9, 16, RED, 0.9)

    # --- left arm waving ---
    bezier((270, 600), (180, 560), (150, 470), (168, 410), 74, SUIT)
    bezier((270, 600), (180, 560), (150, 470), (168, 410), 74, SUIT)
    ellipse(170, 398, 46, 46, ORANGE)                 # paw
    for dx, dy in [(-30, -28), (0, -40), (30, -28)]:
        ellipse(170 + dx, 398 + dy, 17, 17, ORANGE)
    ellipse(170, 405, 20, 15, PINK)                   # paw pad
    ring(205, 500, 42, 42, 14, RED, 0.9)

    # --- ears (inside helmet) ---
    polygon([(318, 330), (292, 168), (398, 252)], ORANGED)
    polygon([(326, 306), (312, 205), (372, 258)], PINK)
    polygon([(532, 330), (558, 168), (452, 252)], ORANGED)
    polygon([(524, 306), (538, 205), (478, 258)], PINK)

    # --- head ---
    ellipse(425, 402, 152, 132, ORANGE)
    ellipse(425, 330, 96, 62, (244, 164, 84))         # forehead light
    ellipse(425, 470, 102, 72, CREAM)                 # muzzle / cheeks
    ellipse(425, 352, 34, 78, CREAM, 0.9)             # blaze
    # eyes: big, shiny, delighted
    for exx in (362, 488):
        ellipse(exx, 392, 27, 34, INK)
        ellipse(exx - 9, 378, 10, 13, WHITE)
        ellipse(exx + 9, 402, 5, 6, WHITE, 0.9)
    arc(362, 348, 30, math.pi * 1.15, math.pi * 1.85, 9, ORANGED)
    arc(488, 348, 30, math.pi * 1.15, math.pi * 1.85, 9, ORANGED)
    # blush
    ellipse(318, 452, 30, 17, PINK, 0.75)
    ellipse(532, 452, 30, 17, PINK, 0.75)
    # nose + slurping mouth (little O around the noodle)
    ellipse(425, 448, 30, 21, INK)
    ellipse(414, 441, 10, 6, WHITE, 0.85)
    ellipse(425, 500, 27, 31, (120, 44, 44))
    ellipse(425, 500, 27, 31, (150, 58, 52))
    ellipse(425, 516, 17, 13, PINK)                   # tongue tip
    arc(388, 492, 26, 0.2, 1.5, 8, BROWN)             # smile creases
    arc(462, 492, 26, 1.65, 2.95, 8, BROWN)

    # --- helmet bubble ---
    ellipse(425, 388, 196, 196, CYAN, 0.13)
    ring(425, 388, 196, 196, 15, (220, 240, 246), 0.95)
    ring(425, 388, 196, 196, 5, CYAN, 0.8)
    arc(425, 388, 168, math.pi * 1.08, math.pi * 1.52, 17, WHITE, 0.75)  # shine
    ellipse(560, 268, 13, 13, WHITE, 0.8)
    # helmet collar
    rect(318, 548, 214, 42, METAL, 1.0, 20)
    rect(318, 548, 214, 16, (200, 220, 228), 1.0, 8)
    ellipse(425, 569, 12, 12, RED)

    # --- ramen cup (front right, floating, tilted) ---
    cup = [(668, 648), (884, 648), (846, 838), (706, 838)]
    polygon(cup, RED)
    polygon([(668, 648), (884, 648), (872, 716), (680, 716)], (240, 84, 70))
    polygon([(690, 752), (862, 752), (846, 838), (706, 838)], (188, 40, 40))
    ellipse(776, 648, 112, 34, WHITE)                 # rim
    ellipse(776, 648, 98, 27, (246, 176, 92))         # broth
    # noodle mound
    for cx, cy, rx in [(724, 640, 42), (778, 630, 48), (830, 642, 40), (752, 652, 44), (806, 654, 42)]:
        ellipse(cx, cy, rx, 20, NOODLE)
        ring(cx, cy, rx * 0.62, 12, 6, NOODLED)
    # egg + narutomaki on top
    ellipse(706, 626, 30, 22, WHITE)
    ellipse(706, 626, 15, 13, YELLOW)
    ellipse(852, 630, 24, 20, WHITE)
    arc(852, 630, 11, 0, math.pi * 1.7, 6, PINK)
    # cup label: little paw + stripe
    ellipse(776, 772, 30, 24, WHITE)
    for dx, dy in [(-34, -26), (-12, -36), (12, -36), (34, -26)]:
        ellipse(776 + dx, 772 + dy, 11, 13, WHITE)
    text(724, 700, "RAMEN", 4, WHITE)
    # short steam wisps hugging the cup rim
    for sx in (700, 862):
        pts = [(sx + 13 * math.sin(i / 5.0), 612 - i * 3.0) for i in range(13)]
        polyline(pts, 8, WHITE, 0.4)

    # --- right arm + paw gripping chopsticks ---
    bezier((580, 620), (650, 600), (672, 570), (690, 548), 72, SUIT)
    ring(648, 582, 40, 40, 14, RED, 0.9)
    # chopsticks (behind paw, tips in the cup)
    line((628, 492), (806, 636), 15, BROWN)
    line((664, 468), (848, 620), 15, (128, 78, 40))
    ellipse(682, 542, 44, 44, ORANGE)                 # paw over sticks
    for dx, dy in [(-26, 26), (2, 36), (28, 24)]:
        ellipse(682 + dx, 542 + dy, 16, 16, ORANGE)
    ellipse(682, 536, 18, 14, PINK)

    # --- zero-g noodle strands: cup -> loops -> mouth ---
    bezier((800, 630), (760, 500), (640, 470), (560, 520), 13, NOODLE)
    bezier((800, 630), (760, 500), (640, 470), (560, 520), 5, NOODLED)
    bezier((560, 520), (500, 560), (470, 540), (432, 506), 13, NOODLE)
    bezier((764, 622), (700, 540), (600, 560), (520, 505), 11, NOODLE)
    bezier((520, 505), (478, 478), (452, 492), (430, 500), 11, NOODLE)
    # floating noodle loop (the comedy beat)
    ring(612, 428, 52, 44, 13, NOODLE)
    ring(612, 428, 52, 44, 5, NOODLED)
    bezier((640, 462), (700, 540), (760, 580), (792, 626), 11, NOODLE)
    bezier((578, 400), (520, 430), (480, 470), (438, 494), 11, NOODLE)
    # stray floating bits: droplets, onion rings, a runaway egg
    for cx, cy, r in [(540, 640, 13), (620, 700, 10), (905, 560, 12), (650, 330, 9), (300, 880, 11)]:
        ellipse(cx, cy, r, r, (246, 176, 92))
        ellipse(cx - r // 3, cy - r // 3, max(3, r // 3), max(3, r // 3), WHITE, 0.9)
    for cx, cy in [(575, 350), (688, 742), (918, 760), (240, 300)]:
        ring(cx, cy, 15, 15, 8, GREEN)
    ellipse(930, 430, 34, 27, WHITE)
    ellipse(930, 430, 17, 15, YELLOW)
    arc(930, 430, 44, 0.4, 2.4, 6, CYAN, 0.7)         # motion swoosh

    # --- speech bubble ---
    ellipse(168, 168, 138, 82, WHITE)
    polygon([(238, 222), (300, 292), (196, 238)], WHITE)
    ring(168, 168, 138, 82, 7, INK, 0.85)
    text(66, 138, "SLURP!", 9, RED)
    # caption plate bottom-left
    rect(48, 936, 330, 56, (14, 34, 52), 0.85, 16)
    text(72, 950, "ZERO-G RAMEN", 4, CYAN)


def downsample():
    out = bytearray(1024 * 1024 * 3)
    for y in range(1024):
        for x in range(1024):
            i = (y * 1024 + x) * 3
            base = ((y * S) * W + x * S) * 3
            for ch in range(3):
                total = (buf[base + ch] + buf[base + 3 + ch] +
                         buf[base + W * 3 + ch] + buf[base + W * 3 + 3 + ch])
                out[i + ch] = total // 4
    return out


def write_png(path, pixels):
    raw = bytearray()
    stride = 1024 * 3
    for y in range(1024):
        raw.append(0)
        raw += pixels[y * stride:(y + 1) * stride]

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    png = (b"\x89PNG\r\n\x1a\n" +
           chunk(b"IHDR", struct.pack(">IIBBBBB", 1024, 1024, 8, 2, 0, 0, 0)) +
           chunk(b"IDAT", zlib.compress(bytes(raw), 9)) +
           chunk(b"IEND", b""))
    with open(path, "wb") as fh:
        fh.write(png)


def main():
    dest = sys.argv[1] if len(sys.argv) > 1 else "/output/entry.png"
    draw()
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    write_png(dest, downsample())


if __name__ == "__main__":
    main()
