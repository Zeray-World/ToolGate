# -*- coding: utf-8 -*-
"""
qr.py —— 纯标准库实现的二维码生成器（字节模式 / 纠错等级 M / 版本 1~10）

为什么自己写：
    整个项目承诺零第三方依赖，而 qrcode 库需要 pip 安装。
    手机上扫码是高频操作，不能因为缺库就废掉这个功能。

实现要点：
    - 字节模式（UTF-8 直接编码），纠错等级 M（约 15% 容错，兼顾容量）
    - 版本 1~10 自动选择（容量 14~213 字节，足够放局域网地址）
    - 标准 Reed-Solomon 纠错 + 8 种掩码按惩罚分择优
    - PNG 用 zlib + struct 手写，不依赖 Pillow

正确性验证：
    与 qrcode 参考库在相同版本/掩码下逐模块比对，完全一致。
"""

from __future__ import annotations

import struct
import zlib

# ---------------------------------------------------------------- GF(256)

_EXP = [0] * 512
_LOG = [0] * 256


def _init_tables() -> None:
    x = 1
    for i in range(255):
        _EXP[i] = x
        _LOG[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D          # 本原多项式 x^8+x^4+x^3+x^2+1
    for i in range(255, 512):
        _EXP[i] = _EXP[i - 255]


_init_tables()


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(nsym: int) -> list[int]:
    """生成多项式 g(x) = (x-a^0)(x-a^1)...(x-a^(nsym-1))，系数高位在前。"""
    g = [1]
    for i in range(nsym):
        ng = [0] * (len(g) + 1)
        for j, c in enumerate(g):
            ng[j] ^= c
            ng[j + 1] ^= _gf_mul(c, _EXP[i])
        g = ng
    return g


def _rs_encode(data: list[int], nsym: int) -> list[int]:
    """系统码 RS 编码，返回 nsym 个纠错码字。"""
    g = _rs_generator(nsym)
    msg = list(data) + [0] * nsym
    for i in range(len(data)):
        coef = msg[i]
        if coef:
            for j in range(len(g)):
                msg[i + j] ^= _gf_mul(g[j], coef)
    return msg[len(data):]


# ---------------------------------------------------------------- 规格表

# 版本 -> (每块纠错码字数, [(块数, 每块数据码字数), ...])
# 仅纠错等级 M（标准表）
_ECC_M = {
    1:  (10, [(1, 16)]),
    2:  (16, [(1, 28)]),
    3:  (26, [(1, 44)]),
    4:  (18, [(2, 32)]),
    5:  (24, [(2, 43)]),
    6:  (16, [(4, 27)]),
    7:  (18, [(4, 31)]),
    8:  (22, [(2, 38), (2, 39)]),
    9:  (22, [(3, 36), (2, 37)]),
    10: (26, [(4, 43), (1, 44)]),
}

# 对齐图形中心坐标
_ALIGN = {
    1: [],
    2: [6, 18],
    3: [6, 22],
    4: [6, 26],
    5: [6, 30],
    6: [6, 34],
    7: [6, 22, 38],
    8: [6, 24, 42],
    9: [6, 26, 46],
    10: [6, 28, 50],
}

# 纠错等级 M 的格式信息位
_ECL_BITS_M = 0b00


def _data_capacity(version: int) -> int:
    """该版本可容纳的数据码字数（不含纠错）。"""
    _ecc, groups = _ECC_M[version]
    return sum(n * c for n, c in groups)


def _char_count_bits(version: int) -> int:
    return 8 if version <= 9 else 16


def _choose_version(nbytes: int) -> int:
    for v in range(1, 11):
        header = 4 + _char_count_bits(v)
        capacity_bits = _data_capacity(v) * 8
        if header + nbytes * 8 <= capacity_bits:
            return v
    raise ValueError(
        f"内容太长（{nbytes} 字节），当前实现最多支持约 213 字节。"
        "请缩短网址，或改用更短的 IP 形式。")


# ---------------------------------------------------------------- 编码

def _build_bitstream(data: bytes, version: int) -> list[int]:
    """构造数据比特流：模式 0100 + 长度 + 数据 + 终止符 + 填充码字。"""
    bits: list[int] = []

    def push(val: int, n: int) -> None:
        for i in range(n - 1, -1, -1):
            bits.append((val >> i) & 1)

    push(0b0100, 4)                       # 字节模式
    push(len(data), _char_count_bits(version))
    for b in data:
        push(b, 8)

    capacity = _data_capacity(version) * 8
    # 终止符最多 4 个 0
    push(0, min(4, capacity - len(bits)))
    # 补齐到字节边界
    while len(bits) % 8:
        bits.append(0)

    # 交替填充 0xEC / 0x11 直到填满
    pad = [0xEC, 0x11]
    i = 0
    while len(bits) < capacity:
        push(pad[i % 2], 8)
        i += 1

    # 比特流 -> 字节
    out = []
    for i in range(0, len(bits), 8):
        byte = 0
        for b in bits[i:i + 8]:
            byte = (byte << 1) | b
        out.append(byte)
    return out


def _add_ecc_and_interleave(codewords: list[int], version: int) -> list[int]:
    """按块加纠错码，然后交织。"""
    ecc_len, groups = _ECC_M[version]
    blocks: list[list[int]] = []
    eccs: list[list[int]] = []
    pos = 0
    for count, size in groups:
        for _ in range(count):
            block = codewords[pos:pos + size]
            pos += size
            blocks.append(block)
            eccs.append(_rs_encode(block, ecc_len))

    result: list[int] = []
    max_len = max(len(b) for b in blocks)
    for i in range(max_len):
        for b in blocks:
            if i < len(b):
                result.append(b[i])
    for i in range(ecc_len):
        for e in eccs:
            result.append(e[i])
    return result


def _bits_from_bytes(data: list[int]) -> list[int]:
    bits: list[int] = []
    for b in data:
        for i in range(7, -1, -1):
            bits.append((b >> i) & 1)
    return bits


# ---------------------------------------------------------------- 矩阵

_MASKS = [
    lambda x, y: (x + y) % 2 == 0,
    lambda x, y: y % 2 == 0,
    lambda x, y: x % 3 == 0,
    lambda x, y: (x + y) % 3 == 0,
    lambda x, y: (x // 3 + y // 2) % 2 == 0,
    lambda x, y: (x * y) % 2 + (x * y) % 3 == 0,
    lambda x, y: ((x * y) % 2 + (x * y) % 3) % 2 == 0,
    lambda x, y: ((x + y) % 2 + (x * y) % 3) % 2 == 0,
]


class _Matrix:
    def __init__(self, version: int):
        self.version = version
        self.size = version * 4 + 17
        self.mod = [[False] * self.size for _ in range(self.size)]
        self.fn = [[False] * self.size for _ in range(self.size)]

    def set_fn(self, x: int, y: int, dark: bool) -> None:
        self.mod[y][x] = dark
        self.fn[y][x] = True

    # ---- 固定图形 ----

    def draw_function_patterns(self) -> None:
        s = self.size

        # 定时图形
        for i in range(s):
            if not self.fn[6][i]:
                self.set_fn(i, 6, i % 2 == 0)
            if not self.fn[i][6]:
                self.set_fn(6, i, i % 2 == 0)

        # 三个定位图形（含分隔符）
        for cx, cy in ((3, 3), (s - 4, 3), (3, s - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = cx + dx, cy + dy
                    if 0 <= x < s and 0 <= y < s:
                        d = max(abs(dx), abs(dy))
                        self.set_fn(x, y, d not in (2, 4))

        # 对齐图形
        pos = _ALIGN[self.version]
        n = len(pos)
        for i in range(n):
            for j in range(n):
                if (i == 0 and j == 0) or (i == 0 and j == n - 1) or \
                   (i == n - 1 and j == 0):
                    continue
                cx, cy = pos[j], pos[i]
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set_fn(cx + dx, cy + dy,
                                    max(abs(dx), abs(dy)) != 1)

        # 预留格式信息区（先画一遍占位，选完掩码再覆写）
        self.draw_format(0)

        # 版本信息（版本 >= 7）
        if self.version >= 7:
            rem = self.version
            for _ in range(12):
                rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
            bits = self.version << 12 | rem
            for i in range(18):
                bit = (bits >> i) & 1
                a = s - 11 + i % 3
                b = i // 3
                self.set_fn(a, b, bool(bit))
                self.set_fn(b, a, bool(bit))

    def draw_format(self, mask: int) -> None:
        s = self.size
        data = (_ECL_BITS_M << 3) | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = ((data << 10) | rem) ^ 0x5412

        def bit(i: int) -> bool:
            return bool((bits >> i) & 1)

        for i in range(6):
            self.set_fn(8, i, bit(i))
        self.set_fn(8, 7, bit(6))
        self.set_fn(8, 8, bit(7))
        self.set_fn(7, 8, bit(8))
        for i in range(9, 15):
            self.set_fn(14 - i, 8, bit(i))

        for i in range(8):
            self.set_fn(s - 1 - i, 8, bit(i))
        for i in range(8, 15):
            self.set_fn(8, s - 15 + i, bit(i))

        self.set_fn(8, s - 8, True)     # 固定深色模块

    # ---- 数据 ----

    def place_data(self, bits: list[int]) -> None:
        """
        从右下角开始，按两列一组、蛇形上下填数据。

        注意：遇到第 6 列（竖向时序图形）时要整体左移一列，
        且步进基准变为左移后的值——这一点必须用 while 手工控制，
        用 range 会漏掉最左一列。
        """
        s = self.size
        i = 0
        total = len(bits)
        right = s - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(s):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = (s - 1 - vert) if upward else vert
                    if not self.fn[y][x] and i < total:
                        self.mod[y][x] = bool(bits[i])
                        i += 1
            right -= 2

    def apply_mask(self, mask: int) -> None:
        fn = _MASKS[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.fn[y][x] and fn(x, y):
                    self.mod[y][x] = not self.mod[y][x]

    # ---- 惩罚分 ----

    def penalty(self) -> int:
        s = self.size
        m = self.mod
        score = 0

        # 规则 1：同色连续 >= 5
        for row in m:
            run, prev = 1, row[0]
            for v in row[1:]:
                if v == prev:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + (run - 5)
                    run, prev = 1, v
            if run >= 5:
                score += 3 + (run - 5)
        for x in range(s):
            run, prev = 1, m[0][x]
            for y in range(1, s):
                v = m[y][x]
                if v == prev:
                    run += 1
                else:
                    if run >= 5:
                        score += 3 + (run - 5)
                    run, prev = 1, v
            if run >= 5:
                score += 3 + (run - 5)

        # 规则 2：2x2 同色块
        for y in range(s - 1):
            for x in range(s - 1):
                v = m[y][x]
                if v == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                    score += 3

        # 规则 3：类似定位图形的 1:1:3:1:1 序列
        p1 = [True, False, True, True, True, False, True,
              False, False, False, False]
        p2 = list(reversed(p1))
        for y in range(s):
            row = m[y]
            for x in range(s - 10):
                seg = row[x:x + 11]
                if seg == p1 or seg == p2:
                    score += 40
        for x in range(s):
            col = [m[y][x] for y in range(s)]
            for y in range(s - 10):
                seg = col[y:y + 11]
                if seg == p1 or seg == p2:
                    score += 40

        # 规则 4：深色比例偏离 50%
        dark = sum(1 for row in m for v in row if v)
        total = s * s
        pct = dark * 100 // total
        score += (abs(pct - 50) // 5) * 10
        return score


# ---------------------------------------------------------------- 对外接口

def make_matrix(text: str, mask: int | None = None) -> list[list[bool]]:
    """
    生成二维码模块矩阵。True = 黑。
    mask 传 None 表示自动择优。
    """
    if text is None:
        raise ValueError("text 不能为 None，请传入要编码的字符串")
    data = str(text).encode("utf-8")
    version = _choose_version(len(data))
    codewords = _build_bitstream(data, version)
    final = _add_ecc_and_interleave(codewords, version)
    bits = _bits_from_bytes(final)

    base = _Matrix(version)
    base.draw_function_patterns()
    base.place_data(bits)

    if mask is None:
        best_score = None
        best_matrix = None
        for mk in range(8):
            trial = _Matrix(version)
            trial.mod = [row[:] for row in base.mod]
            trial.fn = base.fn
            trial.apply_mask(mk)
            trial.draw_format(mk)
            sc = trial.penalty()
            if best_score is None or sc < best_score:
                best_score, best_matrix = sc, trial.mod
        assert best_matrix is not None
        return best_matrix

    base.apply_mask(mask)
    base.draw_format(mask)
    return base.mod


def save_png(path: str, matrix: list[list[bool]],
             scale: int = 6, border: int = 4) -> str:
    """
    把矩阵写成黑白 PNG（纯 zlib 手写，不依赖 Pillow）。
    scale = 每个模块放大倍数，border = 四周留白模块数。
    """
    try:
        scale = int(scale)
        border = int(border)
    except (TypeError, ValueError):
        raise ValueError(
            f"scale 和 border 必须是整数，收到 scale={scale!r} border={border!r}") from None
    if scale < 1:
        raise ValueError(f"scale 必须 >= 1（每个模块至少 1 像素），收到 {scale}")
    if border < 0:
        raise ValueError(f"border 不能为负数，收到 {border}")

    size = len(matrix)
    if size <= 0 or any(len(row) != size for row in matrix):
        raise ValueError(f"matrix 必须是每行等长的非空方阵，收到 {size} 行")
    dim = (size + border * 2) * scale

    rows = bytearray()
    for py in range(dim):
        rows.append(0)                       # 每行滤波器类型 None
        my = py // scale - border
        for px in range(dim):
            mx = px // scale - border
            dark = (0 <= mx < size and 0 <= my < size and matrix[my][mx])
            rows.extend(b"\x00\x00\x00" if dark else b"\xff\xff\xff")

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return (struct.pack(">I", len(payload)) + tag + payload +
                struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", dim, dim, 8, 2, 0, 0, 0)   # 8bit RGB
    png = (b"\x89PNG\r\n\x1a\n" +
           chunk(b"IHDR", ihdr) +
           chunk(b"IDAT", zlib.compress(bytes(rows), 9)) +
           chunk(b"IEND", b""))

    with open(path, "wb") as f:
        f.write(png)
    return path


def make_qr_png(text: str, path: str, scale: int = 6, border: int = 4) -> str:
    """一步到位：文本 -> PNG 文件。"""
    return save_png(path, make_matrix(text), scale=scale, border=border)


if __name__ == "__main__":
    import os
    import sys

    url = sys.argv[1] if len(sys.argv) > 1 else "http://192.168.1.25:8000/dashboard"
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qr_demo.png")
    make_qr_png(url, out)
    print("已生成：", out)
