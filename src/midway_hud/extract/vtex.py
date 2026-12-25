"""Source 2 编译纹理 .vtex_c 解码，纯标准库。

结构（按 ValveResourceFormat 公开实现核对）：资源容器 DATA 块
是纹理头（version/flags/reflectivity/宽高深/format/mip 数/
extra data 表），像素数据紧跟 DATA 块之后，mip 从小到大存放，
最大 mip 在最后。extra data 含非 2 次幂实际尺寸（METADATA）
与压缩 mip 尺寸表（COMPRESSED_MIP_SIZE，LZ4）。

支持格式：内嵌 PNG（嗅探 magic，不依赖 format 字节）、
RGBA8888/BGRA8888、I8/IA88、DXT1(BC1)、DXT5(BC3)。
BC7/BC6H/ETC2/JPEG/WebP 等暂不支持——抛 VTexError 并带
format 名，上层计数报告，绝不产出错误图标。
"""
from __future__ import annotations

import struct

from ..vision.frame import Frame, ImageError, decode_image
from .kv3 import (KV3Error, lz4_block_decompress, parse_binary_kv3,
                  resource_block_spans)

FORMAT_NAMES = {
    0: "UNKNOWN", 1: "DXT1", 2: "DXT5", 3: "I8", 4: "RGBA8888",
    5: "R16", 6: "RG1616", 7: "RGBA16161616", 8: "R16F",
    9: "RG1616F", 10: "RGBA16161616F", 11: "R32F", 12: "RG3232F",
    13: "RGB323232F", 14: "RGBA32323232F", 15: "JPEG_RGBA8888",
    16: "PNG_RGBA8888", 17: "JPEG_DXT5", 18: "PNG_DXT5",
    19: "BC6H", 20: "BC7", 21: "ATI2N", 22: "IA88", 23: "ETC2",
    24: "ETC2_EAC", 25: "R11_EAC", 26: "RG11_EAC", 27: "ATI1N",
    28: "BGRA8888", 29: "WEBP_RGBA8888", 30: "WEBP_DXT5",
    31: "R32_UINT", 32: "A8", 33: "R8_UNORM",
}
_BLOCK_BYTES = {1: 8, 2: 16, 19: 16, 20: 16, 21: 16, 23: 8, 24: 16,
                27: 8}
_PIXEL_BYTES = {3: 1, 4: 4, 22: 2, 28: 4, 32: 1, 33: 1}
_EXTRA_METADATA = 3
_EXTRA_COMPRESSED_MIP_SIZE = 4


class VTexError(ValueError):
    def __init__(self, message: str, format_name: str = ""):
        super().__init__(message)
        self.format_name = format_name


def _mip_size(fmt: int, width: int, height: int, level: int) -> int:
    w = max(1, width >> level)
    h = max(1, height >> level)
    if fmt in _BLOCK_BYTES:
        blocks = max(1, (w + 3) // 4) * max(1, (h + 3) // 4)
        return blocks * _BLOCK_BYTES[fmt]
    return w * h * _PIXEL_BYTES.get(fmt, 4)


def _rgb565(value: int) -> tuple[int, int, int]:
    r = (value >> 11) & 0x1F
    g = (value >> 5) & 0x3F
    b = value & 0x1F
    return (r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)


def _decode_bc1_block(block: bytes, out: bytearray, width: int,
                      bx: int, by: int, height: int,
                      alpha_block: bytes | None = None, ycocg: bool = False) -> None:
    c0, c1, bits = struct.unpack_from("<HHI", block, 0)
    col0, col1 = _rgb565(c0), _rgb565(c1)
    if c0 > c1 or alpha_block is not None:
        palette = [col0, col1,
                   tuple((2 * a + b) // 3 for a, b in zip(col0, col1)),
                   tuple((a + 2 * b) // 3 for a, b in zip(col0, col1))]
    else:
        palette = [col0, col1,
                   tuple((a + b) // 2 for a, b in zip(col0, col1)),
                   (0, 0, 0)]
    for i in range(16):
        x, y = bx + i % 4, by + i // 4
        if x >= width or y >= height:
            continue
        r, g, b = palette[(bits >> (2 * i)) & 3]
        if alpha_block is not None:
            a = alpha_block[i]
            if ycocg:
                # 这种 BC3 纹理用 A 存亮度、B 存色度缩放，不能按透明度预乘。
                scale = (b >> 3) + 1
                co, cg = (r - 128) // scale, (g - 128) // scale
                r, g, b = (max(0, min(255, v)) for v in
                           (a + co - cg, a + cg, a - co - cg))
            else:
                r, g, b = r * a // 255, g * a // 255, b * a // 255
        pos = (y * width + x) * 3
        out[pos:pos + 3] = bytes((r, g, b))


def _decode_dxt1(data: bytes, width: int, height: int) -> Frame:
    out = bytearray(width * height * 3)
    blocks_x = max(1, (width + 3) // 4)
    for by in range(0, height, 4):
        for bx in range(0, width, 4):
            index = (by // 4 * blocks_x + bx // 4) * 8
            block = data[index:index + 8]
            if len(block) < 8:
                raise VTexError("DXT1 数据截断", "DXT1")
            _decode_bc1_block(block, out, width, bx, by, height)
    return Frame(width, height, bytes(out))


def _uses_ycocg(data: bytes, spans: dict) -> bool:
    if "RED2" not in spans:
        return False
    start, size = spans["RED2"]
    try:
        metadata = parse_binary_kv3(data[start:start + size])
    except KV3Error:
        return False
    deps = metadata.get("m_SpecialDependencies") if isinstance(metadata, dict) else None
    return isinstance(deps, list) and any(
        isinstance(dep, dict) and dep.get("m_String") ==
        "Texture Compiler Version Image YCoCg Conversion" for dep in deps)


def _decode_dxt5(data: bytes, width: int, height: int, ycocg: bool) -> Frame:
    out = bytearray(width * height * 3)
    blocks_x = max(1, (width + 3) // 4)
    for by in range(0, height, 4):
        for bx in range(0, width, 4):
            index = (by // 4 * blocks_x + bx // 4) * 16
            block = data[index:index + 16]
            if len(block) < 16:
                raise VTexError("DXT5 数据截断", "DXT5")
            a0, a1 = block[0], block[1]
            if a0 > a1:
                alphas = [a0, a1] + [(a0 * (7 - i) + a1 * i) // 7
                                      for i in range(1, 7)]
            else:
                alphas = [a0, a1] + [(a0 * (5 - i) + a1 * i) // 5
                                      for i in range(1, 5)] + [0, 255]
            bits = int.from_bytes(block[2:8], "little")
            alpha_block = bytes(alphas[(bits >> (3 * i)) & 7]
                                for i in range(16))
            _decode_bc1_block(block[8:16], out, width, bx, by, height,
                              alpha_block, ycocg)
    return Frame(width, height, bytes(out))


def decode_vtex(data: bytes) -> tuple[Frame, str]:
    """解码 .vtex_c，返回 (Frame, format 名)。失败抛 VTexError。"""
    try:
        spans = resource_block_spans(data)
    except KV3Error as exc:
        raise VTexError(str(exc)) from exc
    if "DATA" not in spans:
        raise VTexError(f"vtex 无 DATA 块（有 {sorted(spans)}）")
    start, size = spans["DATA"]
    header = data[start:start + size]
    if len(header) < 40:
        raise VTexError("vtex 头太短")
    version, _flags = struct.unpack_from("<HH", header, 0)
    if version != 1:
        raise VTexError(f"vtex 版本 {version} != 1")
    width, height, _depth = struct.unpack_from("<HHH", header, 20)
    fmt = header[26]
    num_mips = max(1, header[27])
    format_name = FORMAT_NAMES.get(fmt, f"FORMAT_{fmt}")
    extra_offset, extra_count = struct.unpack_from("<II", header, 32)

    non_pow2_w = non_pow2_h = 0
    compressed_mips: list[int] | None = None
    mips_actually_compressed = False
    if extra_count and extra_offset:
        # extra_offset 相对其自身字段位置（header 内偏移 32）
        table = 32 + extra_offset
        for i in range(extra_count):
            entry = table + i * 12
            if entry + 12 > len(header):
                break
            etype, eoffset, esize = struct.unpack_from("<III", header, entry)
            # eoffset 相对 offset 字段位置（entry+4）
            estart = entry + 4 + eoffset
            blob = header[estart:estart + esize]
            if etype == _EXTRA_METADATA and len(blob) >= 6:
                _unk, nw, nh = struct.unpack_from("<HHH", blob, 0)
                if 0 < nw <= width and 0 < nh <= height:
                    non_pow2_w, non_pow2_h = nw, nh
            elif etype == _EXTRA_COMPRESSED_MIP_SIZE and len(blob) >= 12:
                int1, int2, mips = struct.unpack_from("<III", blob, 0)
                if int2 == 8 and 12 + mips * 4 <= len(blob):
                    mips_actually_compressed = int1 == 1
                    compressed_mips = list(struct.unpack_from(
                        f"<{mips}i", blob, 12))

    pixel_start = start + size
    pixel_data = data[pixel_start:]

    # 内嵌 PNG：嗅探 magic（format 字节不可靠时也认）。
    # 多个 mip 各内嵌一张 PNG 时取最大的一张，不取第一张小图。
    png_magic = b"\x89PNG\r\n\x1a\n"
    png_at = pixel_data.find(png_magic)
    if fmt in (16, 18) or (0 <= png_at <= 64):
        if png_at < 0:
            raise VTexError("声明 PNG 格式但找不到 PNG 数据", format_name)
        best: Frame | None = None
        last_error: ImageError | None = None
        at = png_at
        while at >= 0:
            try:
                frame = decode_image(pixel_data[at:])
            except ImageError as exc:
                last_error = exc
            else:
                if best is None or frame.width * frame.height \
                        > best.width * best.height:
                    best = frame
            at = pixel_data.find(png_magic, at + len(png_magic))
        if best is None:
            raise VTexError(f"内嵌 PNG 解码失败: {last_error}",
                            format_name) from last_error
        return best, format_name
    if fmt in (15, 17, 29, 30):
        raise VTexError(f"内嵌 {format_name} 无解码器", format_name)
    if fmt not in _BLOCK_BYTES and fmt not in _PIXEL_BYTES:
        raise VTexError(f"不支持的纹理格式 {format_name}", format_name)
    if fmt in (19, 20, 21, 23, 24, 27):
        raise VTexError(f"暂不支持 {format_name} 解码", format_name)
    if width <= 0 or height <= 0 or width > 8192 or height > 8192:
        raise VTexError(f"纹理尺寸异常 {width}x{height}", format_name)

    # mip 从小到大存放：跳过小 mip，取最大一级
    offset = 0
    for level in range(num_mips - 1, 0, -1):
        if compressed_mips and level < len(compressed_mips):
            offset += compressed_mips[level]
        else:
            offset += _mip_size(fmt, width, height, level)
    expected = _mip_size(fmt, width, height, 0)
    chunk = pixel_data[offset:]
    if mips_actually_compressed and compressed_mips:
        compressed_size = compressed_mips[0] if compressed_mips else 0
        if 0 < compressed_size < expected:
            try:
                chunk = lz4_block_decompress(chunk[:compressed_size],
                                             expected)
            except KV3Error as exc:
                raise VTexError(f"mip LZ4 解压失败: {exc}",
                                format_name) from exc
    if len(chunk) < expected:
        raise VTexError(f"像素数据截断: 要 {expected}，得 {len(chunk)}",
                        format_name)
    chunk = chunk[:expected]

    if fmt == 1:
        frame = _decode_dxt1(chunk, width, height)
    elif fmt == 2:
        frame = _decode_dxt5(chunk, width, height, _uses_ycocg(data, spans))
    elif fmt in (4, 28):  # RGBA8888 / BGRA8888
        out = bytearray(width * height * 3)
        for i in range(width * height):
            px = chunk[i * 4:i * 4 + 4]
            r, g, b, a = (px[0], px[1], px[2], px[3]) if fmt == 4 \
                else (px[2], px[1], px[0], px[3])
            out[i * 3:i * 3 + 3] = bytes(
                (r * a // 255, g * a // 255, b * a // 255))
        frame = Frame(width, height, bytes(out))
    elif fmt in (3, 32, 33):  # I8/A8/R8 灰度
        out = bytearray(width * height * 3)
        for i, v in enumerate(chunk[:width * height]):
            out[i * 3:i * 3 + 3] = bytes((v, v, v))
        frame = Frame(width, height, bytes(out))
    elif fmt == 22:  # IA88
        out = bytearray(width * height * 3)
        for i in range(width * height):
            v, a = chunk[i * 2], chunk[i * 2 + 1]
            v = v * a // 255
            out[i * 3:i * 3 + 3] = bytes((v, v, v))
        frame = Frame(width, height, bytes(out))
    else:  # pragma: no cover - 上面已过滤
        raise VTexError(f"不支持的纹理格式 {format_name}", format_name)

    if non_pow2_w and non_pow2_h and \
            (non_pow2_w < width or non_pow2_h < height):
        frame = frame.crop(0, 0, non_pow2_w, non_pow2_h)
    return frame, format_name
