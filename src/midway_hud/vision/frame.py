"""帧抽象与图片编解码（纯标准库）。

Frame 内部统一为 RGB888 像素（bytes，行优先）。
支持加载 BMP（24/32 位未压缩）、PPM（P6/P3）、PNG（8 位
RGB/RGBA/灰度/调色板、非交错，zlib 自行解码）；保存 BMP 与 PNG
（校准截图与模板）。
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path


class ImageError(ValueError):
    pass


class Frame:
    __slots__ = ("width", "height", "pixels")

    def __init__(self, width: int, height: int, pixels: bytes | bytearray):
        if width <= 0 or height <= 0:
            raise ImageError(f"帧尺寸非法: {width}x{height}")
        if len(pixels) != width * height * 3:
            raise ImageError("像素数据长度与尺寸不符")
        self.width = width
        self.height = height
        self.pixels = bytes(pixels)

    @classmethod
    def blank(cls, width: int, height: int,
              color: tuple[int, int, int] = (0, 0, 0)) -> "Frame":
        return cls(width, height, bytes(color) * (width * height))

    def get(self, x: int, y: int) -> tuple[int, int, int]:
        i = (y * self.width + x) * 3
        return self.pixels[i], self.pixels[i + 1], self.pixels[i + 2]

    def crop(self, x: int, y: int, w: int, h: int) -> "Frame":
        x = max(0, min(x, self.width - 1))
        y = max(0, min(y, self.height - 1))
        w = max(1, min(w, self.width - x))
        h = max(1, min(h, self.height - y))
        rows = []
        stride = self.width * 3
        for row in range(y, y + h):
            start = row * stride + x * 3
            rows.append(self.pixels[start:start + w * 3])
        return Frame(w, h, b"".join(rows))

    def center_crop(self, fraction: float = 2 / 3) -> "Frame":
        """取中心 fraction 区域，避开圆形图标的黑边与卡片底纹。"""
        w = max(1, int(self.width * fraction))
        h = max(1, int(self.height * fraction))
        return self.crop((self.width - w) // 2, (self.height - h) // 2, w, h)

    def resize(self, width: int, height: int) -> "Frame":
        """缩放：缩小时面积平均（抗锯齿，模板匹配更稳），放大时最近邻。"""
        if (width, height) == (self.width, self.height):
            return Frame(width, height, self.pixels)
        out = bytearray(width * height * 3)
        src = self.pixels
        for y in range(height):
            y0 = y * self.height // height
            y1 = max(y0 + 1, (y + 1) * self.height // height)
            for x in range(width):
                x0 = x * self.width // width
                x1 = max(x0 + 1, (x + 1) * self.width // width)
                r = g = b = n = 0
                for sy in range(y0, min(y1, self.height)):
                    base = sy * self.width * 3
                    for sx in range(x0, min(x1, self.width)):
                        i = base + sx * 3
                        r += src[i]
                        g += src[i + 1]
                        b += src[i + 2]
                        n += 1
                di = (y * width + x) * 3
                out[di] = r // n
                out[di + 1] = g // n
                out[di + 2] = b // n
        return Frame(width, height, out)

    def paste(self, other: "Frame", x: int, y: int) -> "Frame":
        """返回把 other 贴到 (x, y) 的新帧（合成测试/校准标注用）。"""
        buf = bytearray(self.pixels)
        for row in range(other.height):
            ty = y + row
            if ty < 0 or ty >= self.height:
                continue
            tx0 = max(0, x)
            sx0 = tx0 - x
            w = min(other.width - sx0, self.width - tx0)
            if w <= 0:
                continue
            di = (ty * self.width + tx0) * 3
            si = (row * other.width + sx0) * 3
            buf[di:di + w * 3] = other.pixels[si:si + w * 3]
        return Frame(self.width, self.height, buf)

    def fill_rect(self, x: int, y: int, w: int, h: int,
                  color: tuple[int, int, int]) -> "Frame":
        return self.paste(Frame.blank(max(1, w), max(1, h), color), x, y)

    def gray(self) -> list[float]:
        p = self.pixels
        return [0.299 * p[i] + 0.587 * p[i + 1] + 0.114 * p[i + 2]
                for i in range(0, len(p), 3)]

    def stats(self) -> tuple[float, float]:
        """(灰度均值, 灰度标准差)，空槽/面板特征判定用。"""
        g = self.gray()
        mean = sum(g) / len(g)
        var = sum((v - mean) ** 2 for v in g) / len(g)
        return mean, var ** 0.5

    def save_bmp(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        row_bytes = (self.width * 3 + 3) & ~3
        data_size = row_bytes * self.height
        header = struct.pack("<2sIHHI", b"BM", 54 + data_size, 0, 0, 54)
        dib = struct.pack("<IiiHHIIiiII", 40, self.width, self.height,
                          1, 24, 0, data_size, 2835, 2835, 0, 0)
        pad = b"\x00" * (row_bytes - self.width * 3)
        rows = []
        for y in range(self.height - 1, -1, -1):  # BMP 自下而上、BGR
            row = bytearray()
            base = y * self.width * 3
            for x in range(self.width):
                i = base + x * 3
                row += bytes((self.pixels[i + 2], self.pixels[i + 1],
                              self.pixels[i]))
            rows.append(bytes(row) + pad)
        path.write_bytes(header + dib + b"".join(rows))
        return path

    def save_png(self, path: str | Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        def chunk(tag: bytes, data: bytes) -> bytes:
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

        raw = b"".join(
            b"\x00" + self.pixels[y * self.width * 3:(y + 1) * self.width * 3]
            for y in range(self.height))
        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", self.width,
                                            self.height, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress(raw))
               + chunk(b"IEND", b""))
        path.write_bytes(png)
        return path


def load_image(path: str | Path) -> Frame:
    data = Path(path).read_bytes()
    return decode_image(data)


def decode_image(data: bytes) -> Frame:
    if data[:2] == b"BM":
        return _decode_bmp(data)
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return _decode_png(data)
    if data[:2] in (b"P6", b"P3"):
        return _decode_ppm(data)
    raise ImageError("不支持的图片格式（需要 BMP/PPM/PNG）")


def _decode_bmp(data: bytes) -> Frame:
    if len(data) < 54:
        raise ImageError("BMP 文件过短")
    offset = struct.unpack_from("<I", data, 10)[0]
    dib_size = struct.unpack_from("<I", data, 14)[0]
    if dib_size < 40:
        raise ImageError("不支持的 BMP DIB 头")
    width, height = struct.unpack_from("<ii", data, 18)
    planes, bpp = struct.unpack_from("<HH", data, 26)
    compression = struct.unpack_from("<I", data, 30)[0]
    if planes != 1 or bpp not in (24, 32) or compression != 0:
        raise ImageError(f"不支持的 BMP: bpp={bpp} compression={compression}")
    top_down = height < 0
    height = abs(height)
    bytes_pp = bpp // 8
    row_bytes = (width * bytes_pp + 3) & ~3
    out = bytearray(width * height * 3)
    for row in range(height):
        src_y = row if top_down else height - 1 - row
        base = offset + src_y * row_bytes
        for x in range(width):
            si = base + x * bytes_pp
            if si + 2 >= len(data):
                raise ImageError("BMP 数据截断")
            di = (row * width + x) * 3
            out[di] = data[si + 2]
            out[di + 1] = data[si + 1]
            out[di + 2] = data[si]
    return Frame(width, height, out)


def _decode_ppm(data: bytes) -> Frame:
    tokens: list[bytes] = []
    idx, n = 0, len(data)
    while len(tokens) < 4:
        while idx < n and data[idx:idx + 1].isspace():
            idx += 1
        if idx < n and data[idx:idx + 1] == b"#":
            while idx < n and data[idx:idx + 1] not in b"\n\r":
                idx += 1
            continue
        start = idx
        while idx < n and not data[idx:idx + 1].isspace():
            idx += 1
        tokens.append(data[start:idx])
    magic = tokens[0]
    width, height, maxval = int(tokens[1]), int(tokens[2]), int(tokens[3])
    if maxval != 255:
        raise ImageError("PPM 只支持 maxval=255")
    idx += 1  # 单个空白分隔符
    if magic == b"P6":
        pixels = data[idx:idx + width * height * 3]
        if len(pixels) < width * height * 3:
            raise ImageError("PPM 数据截断")
        return Frame(width, height, pixels)
    values = data[idx:].split()
    if len(values) < width * height * 3:
        raise ImageError("PPM 数据截断")
    return Frame(width, height, bytes(int(v) for v in values[:width * height * 3]))


def _decode_png(data: bytes) -> Frame:
    pos = 8
    width = height = bit_depth = color_type = interlace = None
    palette: bytes = b""
    idat = bytearray()
    while pos + 8 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        if len(chunk) < length:
            raise ImageError("PNG 数据截断")
        if tag == b"IHDR":
            (width, height, bit_depth, color_type,
             _comp, _filt, interlace) = struct.unpack(">IIBBBBB", chunk[:13])
        elif tag == b"PLTE":
            palette = chunk
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
        pos += 12 + length
    if width is None:
        raise ImageError("PNG 缺少 IHDR")
    if bit_depth != 8 or interlace != 0:
        raise ImageError(f"PNG 只支持 8 位非交错（bit_depth={bit_depth}, "
                         f"interlace={interlace}）")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ImageError(f"不支持的 PNG color_type={color_type}")
    try:
        raw = zlib.decompress(bytes(idat))
    except zlib.error as exc:
        raise ImageError(f"PNG 解压失败: {exc}") from exc
    stride = width * channels
    if len(raw) < height * (stride + 1):
        raise ImageError("PNG 像素数据不足")
    rows: list[bytearray] = []
    prev = bytearray(stride)
    pos = 0
    for _y in range(height):
        ftype = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 0xFF
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ftype == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + (left + prev[i]) // 2) & 0xFF
        elif ftype == 4:
            for i in range(stride):
                a = line[i - channels] if i >= channels else 0
                b = prev[i]
                c = prev[i - channels] if i >= channels else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pred) & 0xFF
        else:
            raise ImageError(f"未知 PNG 过滤器 {ftype}")
        rows.append(line)
        prev = line
    out = bytearray(width * height * 3)
    for y, line in enumerate(rows):
        for x in range(width):
            si = x * channels
            di = (y * width + x) * 3
            if color_type == 2:
                out[di:di + 3] = line[si:si + 3]
            elif color_type == 6:
                out[di:di + 3] = line[si:si + 3]  # 忽略 alpha
            elif color_type == 0:
                out[di] = out[di + 1] = out[di + 2] = line[si]
            elif color_type == 4:
                out[di] = out[di + 1] = out[di + 2] = line[si]
            elif color_type == 3:
                pi = line[si] * 3
                if pi + 2 >= len(palette):
                    raise ImageError("PNG 调色板索引越界")
                out[di:di + 3] = palette[pi:pi + 3]
    return Frame(width, height, out)
