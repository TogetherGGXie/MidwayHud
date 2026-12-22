"""Source 2 编译资源容器 + 二进制 KV3 解析，纯标准库。

覆盖（按 ValveResourceFormat 公开实现核对的格式）：
- 资源容器（.vdata_c/.vtex_c 等）：header 16B + 12B/块的块表，
  块偏移相对块表条目中 offset 字段的位置。
- 二进制 KV3 v0（VKV3，encoding GUID 区分未压缩/BlockCompress/
  LZ4）与 v1-v5（KV3\\x01..\\x05，值按宽度分 lane 存放，
  字符串表、类型字节流；压缩 Uncompressed/LZ4/Zstd）。
  LZ4 block 自行解码；Zstd 用标准库 compression.zstd（3.14+）
  或第三方 zstandard，皆无则明确报错降级，不猜。
未知节点类型/版本抛 KV3Error，由上层计数并走字符串扫描兜底。
"""
from __future__ import annotations

import struct


class KV3Error(ValueError):
    pass


# ------------------------------------------------------------ LZ4 block

def lz4_block_decompress(data: bytes, expected_size: int) -> bytes:
    """LZ4 block 格式（无 frame 头）解码。"""
    out = bytearray()
    pos, n = 0, len(data)
    while pos < n:
        token = data[pos]
        pos += 1
        literal_len = token >> 4
        if literal_len == 15:
            while True:
                if pos >= n:
                    raise KV3Error("LZ4 literal 长度截断")
                b = data[pos]
                pos += 1
                literal_len += b
                if b != 255:
                    break
        if pos + literal_len > n:
            raise KV3Error("LZ4 literal 数据截断")
        out += data[pos:pos + literal_len]
        pos += literal_len
        if pos >= n:
            break
        if pos + 2 > n:
            raise KV3Error("LZ4 offset 截断")
        offset = data[pos] | (data[pos + 1] << 8)
        pos += 2
        if offset == 0 or offset > len(out):
            raise KV3Error(f"LZ4 offset 非法: {offset}")
        match_len = token & 0x0F
        if match_len == 15:
            while True:
                if pos >= n:
                    raise KV3Error("LZ4 match 长度截断")
                b = data[pos]
                pos += 1
                match_len += b
                if b != 255:
                    break
        match_len += 4
        start = len(out) - offset
        for i in range(match_len):
            out.append(out[start + i])
    if expected_size >= 0 and len(out) != expected_size:
        raise KV3Error(f"LZ4 解压长度不符: 期望 {expected_size}，"
                       f"得 {len(out)}")
    return bytes(out)


def zstd_decompress(data: bytes, expected_size: int) -> bytes:
    try:
        from compression import zstd as _zstd  # Python 3.14+
        return _zstd.decompress(data)
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore
        return zstandard.ZstdDecompressor().decompress(
            data, max_output_size=max(expected_size, 1))
    except ImportError:
        raise KV3Error("KV3 数据为 Zstd 压缩，当前 Python 无 zstd "
                       "解码器（需 3.14+ 标准库或 zstandard 包）") from None
    except Exception as exc:
        raise KV3Error(f"Zstd 解压失败: {exc}") from exc


def _block_decompress(data: bytes) -> bytes:
    """旧版 CBlockCompress::FastDecompress（KV3 v0 binary_bc）。"""
    if len(data) < 4:
        raise KV3Error("BlockCompress 数据太短")
    flags = data[:4]
    total = flags[0] | (flags[1] << 8) | (flags[2] << 16)
    if flags[3] & 0x80:
        return data[4:4 + total]
    out = bytearray()
    pos = 4
    while len(out) < total:
        if pos + 2 > len(data):
            raise KV3Error("BlockCompress 截断")
        mask = data[pos] | (data[pos + 1] << 8)
        pos += 2
        for i in range(16):
            if len(out) >= total:
                break
            if mask & (1 << i):
                if pos + 2 > len(data):
                    raise KV3Error("BlockCompress 截断")
                v = data[pos] | (data[pos + 1] << 8)
                pos += 2
                offset = ((v & 0xFFF0) >> 4) + 1
                size = (v & 0x000F) + 3
                if offset > len(out):
                    raise KV3Error("BlockCompress offset 非法")
                start = len(out) - offset
                for j in range(size):
                    out.append(out[start + j])
            else:
                if pos >= len(data):
                    raise KV3Error("BlockCompress 截断")
                out.append(data[pos])
                pos += 1
    return bytes(out[:total])


# -------------------------------------------------------- 资源容器块表

def resource_blocks(data: bytes) -> dict[str, bytes]:
    """解析 Source 2 编译资源容器，返回 {块名: 块数据}。

    像素等尾随数据不在块内（vtex 在 DATA 块之后），调用方
    需要时用 resource_block_spans 拿偏移。
    """
    return {name: data[off:off + size]
            for name, (off, size) in resource_block_spans(data).items()}


def resource_block_spans(data: bytes) -> dict[str, tuple[int, int]]:
    if len(data) < 16:
        raise KV3Error("资源文件太小")
    _file_size, header_version, _version, block_offset, block_count = \
        struct.unpack_from("<IHHII", data, 0)
    if header_version != 12:
        raise KV3Error(f"资源头版本 {header_version} != 12")
    table = 8 + block_offset
    spans: dict[str, tuple[int, int]] = {}
    for i in range(block_count):
        entry = table + i * 12
        if entry + 12 > len(data):
            raise KV3Error("资源块表截断")
        fourcc = data[entry:entry + 4].decode("ascii", errors="replace")
        rel_offset, size = struct.unpack_from("<II", data, entry + 4)
        # offset 相对 offset 字段自身的位置
        start = entry + 4 + rel_offset
        if start < 0 or start + size > len(data):
            raise KV3Error(f"资源块 {fourcc} 越界")
        spans[fourcc] = (start, size)
    return spans


# ---------------------------------------------------------- 二进制 KV3

# 节点类型（KV3BinaryNodeType）
_T_NULL, _T_BOOL, _T_INT64, _T_UINT64, _T_DOUBLE = 1, 2, 3, 4, 5
_T_STRING, _T_BLOB, _T_ARRAY, _T_OBJECT, _T_ARRAY_TYPED = 6, 7, 8, 9, 10
_T_INT32, _T_UINT32, _T_BOOL_TRUE, _T_BOOL_FALSE = 11, 12, 13, 14
_T_INT64_ZERO, _T_INT64_ONE, _T_DOUBLE_ZERO, _T_DOUBLE_ONE = 15, 16, 17, 18
_T_FLOAT, _T_INT16, _T_UINT16 = 19, 20, 21
_T_INT32_AS_BYTE = 23
_T_ARRAY_BYTE_LEN, _T_ARRAY_AUX = 24, 25
# 以下三类较新，值按 VRF 枚举顺序推定；遇未知类型整体降级报错，
# 不会静默读错（类型流错位会触发越界/未知类型异常）。
_T_INT8, _T_UINT8, _T_UINT32_ZERO, _T_UINT32_ONE = 26, 27, 28, 29

_GUID_BLOCK_COMPRESSED = bytes([
    0x46, 0x1A, 0x79, 0x95, 0xBC, 0x95, 0x6C, 0x4F,
    0xA7, 0x0B, 0x05, 0xBC, 0xA1, 0xB7, 0xDF, 0xD2])
_GUID_UNCOMPRESSED = bytes([
    0x00, 0x05, 0x86, 0x1B, 0xD8, 0xF7, 0xC1, 0x40,
    0xAD, 0x82, 0x75, 0xA4, 0x82, 0x67, 0xE7, 0x14])
_GUID_LZ4 = bytes([
    0x8A, 0x34, 0x47, 0x68, 0xA1, 0x63, 0x5C, 0x4F,
    0xA1, 0x97, 0x53, 0x80, 0x6F, 0xD9, 0xB1, 0x19])


class _Lanes:
    """按宽度分开的值 lane，顺序消费。"""

    def __init__(self, b1=b"", b2=b"", b4=b"", b8=b""):
        self.b1, self.b2, self.b4, self.b8 = b1, b2, b4, b8
        self.p1 = self.p2 = self.p4 = self.p8 = 0

    def take(self, lane: int, fmt: str):
        size = struct.calcsize(fmt)
        buf = getattr(self, f"b{lane}")
        pos = getattr(self, f"p{lane}")
        if pos + size > len(buf):
            raise KV3Error(f"KV3 {lane} 字节 lane 越界")
        value = struct.unpack_from(fmt, buf, pos)[0]
        setattr(self, f"p{lane}", pos + size)
        return value

    def take_bytes(self, lane: int, count: int) -> bytes:
        buf = getattr(self, f"b{lane}")
        pos = getattr(self, f"p{lane}")
        if pos + count > len(buf):
            raise KV3Error(f"KV3 {lane} 字节 lane 越界")
        setattr(self, f"p{lane}", pos + count)
        return buf[pos:pos + count]


def _align(offset: int, alignment: int) -> int:
    return (offset + alignment - 1) // alignment * alignment


def _split_lanes(buffer: bytes, c1: int, c2: int, c4: int, c8: int,
                 align_empty_to_8: bool = False):
    """把一段 buffer 按 1/2/4/8 字节 lane 切开，返回 (_Lanes, 末偏移)。"""
    offset = 0
    lanes = {}
    for width, count in ((1, c1), (2, c2), (4, c4), (8, c8)):
        if count > 0:
            offset = _align(offset, width)
            end = offset + count * width
            if end > len(buffer):
                raise KV3Error("KV3 lane 超出 buffer")
            lanes[width] = buffer[offset:end]
            offset = end
        else:
            lanes[width] = b""
    if c8 == 0 and align_empty_to_8:
        offset = _align(offset, 8)
    return _Lanes(lanes[1], lanes[2], lanes[4], lanes[8]), offset


class _KV3Reader:
    def __init__(self, version: int, strings: list[str], types: bytes,
                 buffer: _Lanes, aux: _Lanes,
                 object_lengths: list[int] | None = None,
                 blobs: list[bytes] | None = None):
        self.version = version
        self.strings = strings
        self.types = types
        self.tpos = 0
        self.buffer = buffer
        self.aux = aux
        self.object_lengths = object_lengths or []
        self.olpos = 0
        self.blobs = blobs or []
        self.blobpos = 0

    def _type(self) -> int:
        if self.tpos >= len(self.types):
            raise KV3Error("KV3 类型流越界")
        byte = self.types[self.tpos]
        self.tpos += 1
        if self.version >= 3:
            if byte & 0x80:  # flag 字节
                self.tpos += 1
            if byte & 0x40:  # 未知附加字节，读者跳过
                self.tpos += 1
            return byte & 0x3F
        if byte & 0x80:
            self.tpos += 1
        return byte & 0x7F

    def _string(self, index: int) -> str:
        return self.strings[index] if 0 <= index < len(self.strings) else ""

    def read_root(self):
        return self._value(self._type(), self.buffer)

    def _member(self, obj: dict):
        datatype = self._type()
        name = self._string(self.buffer.take(4, "<i"))
        obj[name] = self._value(datatype, self.buffer)

    def _value(self, datatype: int, lane: _Lanes):
        buf = self.buffer
        if datatype == _T_NULL:
            return None
        if datatype == _T_BOOL_TRUE:
            return True
        if datatype == _T_BOOL_FALSE:
            return False
        if datatype == _T_INT64_ZERO or datatype == _T_UINT32_ZERO:
            return 0
        if datatype == _T_INT64_ONE or datatype == _T_UINT32_ONE:
            return 1
        if datatype == _T_DOUBLE_ZERO:
            return 0.0
        if datatype == _T_DOUBLE_ONE:
            return 1.0
        if datatype == _T_BOOL:
            return lane.take(1, "<B") != 0
        if datatype == _T_INT8:
            return lane.take(1, "<b")
        if datatype == _T_UINT8 or datatype == _T_INT32_AS_BYTE:
            return lane.take(1, "<B")
        if datatype == _T_INT16:
            return lane.take(2, "<h")
        if datatype == _T_UINT16:
            return lane.take(2, "<H")
        if datatype == _T_INT32:
            return lane.take(4, "<i")
        if datatype == _T_UINT32:
            return lane.take(4, "<I")
        if datatype == _T_FLOAT:
            return lane.take(4, "<f")
        if datatype == _T_INT64:
            return lane.take(8, "<q")
        if datatype == _T_UINT64:
            return lane.take(8, "<Q")
        if datatype == _T_DOUBLE:
            return lane.take(8, "<d")
        if datatype == _T_STRING:
            return self._string(buf.take(4, "<i"))
        if datatype == _T_BLOB:
            if self.version < 2:
                length = buf.take(4, "<i")
                return buf.take_bytes(1, max(0, length))
            if self.blobpos >= len(self.blobs):
                raise KV3Error("KV3 binary blob 越界")
            blob = self.blobs[self.blobpos]
            self.blobpos += 1
            return blob
        if datatype == _T_ARRAY:
            count = buf.take(4, "<i")
            if count < 0 or count > 10_000_000:
                raise KV3Error(f"KV3 数组长度异常 {count}")
            return [self._value(self._type(), buf) for _ in range(count)]
        if datatype in (_T_ARRAY_TYPED, _T_ARRAY_BYTE_LEN, _T_ARRAY_AUX):
            if datatype == _T_ARRAY_TYPED:
                count = buf.take(4, "<i")
            else:
                count = buf.take(1, "<B")
            if count < 0 or count > 10_000_000:
                raise KV3Error(f"KV3 数组长度异常 {count}")
            subtype = self._type()
            elem_lane = self.aux if datatype == _T_ARRAY_AUX else buf
            return [self._value(subtype, elem_lane) for _ in range(count)]
        if datatype == _T_OBJECT:
            if self.version >= 5:
                if self.olpos >= len(self.object_lengths):
                    raise KV3Error("KV3 对象长度表越界")
                count = self.object_lengths[self.olpos]
                self.olpos += 1
            else:
                count = buf.take(4, "<i")
            if count < 0 or count > 10_000_000:
                raise KV3Error(f"KV3 对象长度异常 {count}")
            obj: dict = {}
            for _ in range(count):
                self._member(obj)
            return obj
        raise KV3Error(f"未知 KV3 节点类型 {datatype}")


def _read_strings(buffer: bytes, offset: int, count: int):
    strings = []
    pos = offset
    for _ in range(count):
        end = buffer.find(b"\x00", pos)
        if end < 0:
            raise KV3Error("KV3 字符串表截断")
        strings.append(buffer[pos:end].decode("utf-8", errors="replace"))
        pos = end + 1
    return strings, pos


def _decompress(method: int, data: bytes, expected: int) -> bytes:
    if method == 0:
        if len(data) < expected:
            raise KV3Error("KV3 未压缩 buffer 截断")
        return data[:expected]
    if method == 1:
        return lz4_block_decompress(data, expected)
    if method == 2:
        out = zstd_decompress(data, expected)
        if len(out) != expected:
            raise KV3Error(f"Zstd 解压长度不符: 期望 {expected}，"
                           f"得 {len(out)}")
        return out
    raise KV3Error(f"不支持的 KV3 压缩方法 {method}")


def _parse_v0(data: bytes):
    """VKV3 旧版：encoding GUID + format GUID + 数据。"""
    if len(data) < 4 + 32:
        raise KV3Error("KV3 v0 数据太短")
    encoding, payload = data[4:20], data[36:]
    if encoding == _GUID_UNCOMPRESSED:
        buffer = payload
    elif encoding == _GUID_BLOCK_COMPRESSED:
        buffer = _block_decompress(payload)
    elif encoding == _GUID_LZ4:
        if len(payload) < 4:
            raise KV3Error("KV3 v0 LZ4 数据太短")
        size = struct.unpack_from("<I", payload, 0)[0]
        buffer = lz4_block_decompress(payload[4:], size)
    else:
        raise KV3Error(f"未知 KV3 v0 encoding GUID {encoding.hex()}")
    if len(buffer) < 4:
        raise KV3Error("KV3 v0 buffer 太短")
    count = struct.unpack_from("<I", buffer, 0)[0]
    strings, pos = _read_strings(buffer, 4, count)
    # v0 类型与值交错在同一流里：用顺序读取器单独处理
    return _parse_v0_stream(buffer, pos, strings)


def _parse_v0_stream(buffer: bytes, pos: int, strings: list[str]):
    """v0 交错流：成员 = name_id i32 + type 字节(+flag) + 值。"""
    state = {"pos": pos}

    def take(fmt):
        size = struct.calcsize(fmt)
        if state["pos"] + size > len(buffer):
            raise KV3Error("KV3 v0 流越界")
        value = struct.unpack_from(fmt, buffer, state["pos"])[0]
        state["pos"] += size
        return value

    def read_type() -> int:
        byte = take("<B")
        if byte & 0x80:
            take("<B")  # flag
        return byte & 0x7F

    def read_value(datatype: int):
        if datatype == _T_NULL:
            return None
        if datatype == _T_BOOL_TRUE:
            return True
        if datatype == _T_BOOL_FALSE:
            return False
        if datatype in (_T_INT64_ZERO, _T_UINT32_ZERO):
            return 0
        if datatype in (_T_INT64_ONE, _T_UINT32_ONE):
            return 1
        if datatype == _T_DOUBLE_ZERO:
            return 0.0
        if datatype == _T_DOUBLE_ONE:
            return 1.0
        if datatype == _T_BOOL:
            return take("<B") != 0
        if datatype == _T_INT32:
            return take("<i")
        if datatype == _T_UINT32:
            return take("<I")
        if datatype == _T_FLOAT:
            return take("<f")
        if datatype == _T_INT64:
            return take("<q")
        if datatype == _T_UINT64:
            return take("<Q")
        if datatype == _T_DOUBLE:
            return take("<d")
        if datatype == _T_STRING:
            index = take("<i")
            return strings[index] if 0 <= index < len(strings) else ""
        if datatype == _T_BLOB:
            length = take("<i")
            start = state["pos"]
            state["pos"] += max(0, length)
            if state["pos"] > len(buffer):
                raise KV3Error("KV3 v0 blob 越界")
            return buffer[start:start + length]
        if datatype == _T_ARRAY:
            count = take("<i")
            return [read_value(read_type()) for _ in range(count)]
        if datatype == _T_ARRAY_TYPED:
            count = take("<i")
            subtype = read_type()
            return [read_value(subtype) for _ in range(count)]
        if datatype == _T_OBJECT:
            count = take("<i")
            obj = {}
            for _ in range(count):
                name_id = take("<i")
                name = strings[name_id] if 0 <= name_id < len(strings) else ""
                obj[name] = read_value(read_type())
            return obj
        raise KV3Error(f"未知 KV3 v0 节点类型 {datatype}")

    return read_value(read_type())


def parse_binary_kv3(data: bytes):
    """解析二进制 KV3（v0-v5），返回 Python 对象（dict/list/标量）。"""
    if len(data) < 4:
        raise KV3Error("KV3 数据太短")
    magic = struct.unpack_from("<I", data, 0)[0]
    if magic == 0x03564B56:  # VKV3
        return _parse_v0(data)
    if magic & 0xFFFFFF00 != 0x4B563300:
        raise KV3Error(f"不是二进制 KV3（magic 0x{magic:08X}）")
    version = magic & 0xFF
    if not 1 <= version <= 5:
        raise KV3Error(f"不支持的 KV3 版本 {version}")
    pos = 4 + 16  # magic + format GUID
    if len(data) < pos + 4:
        raise KV3Error("KV3 头截断")
    method = struct.unpack_from("<I", data, pos)[0]
    pos += 4

    def read_i32() -> int:
        nonlocal pos
        if pos + 4 > len(data):
            raise KV3Error("KV3 头截断")
        value = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        return value

    count_blocks = 0
    blob_bytes = 0
    count_types = 0
    if version == 1:
        c1, c4, c8 = read_i32(), read_i32(), read_i32()
        c2 = 0
        size_total = read_i32()
        size_compressed = len(data) - pos
        buf1_size, buf1_compressed = size_total, size_compressed
    else:
        if pos + 4 > len(data):
            raise KV3Error("KV3 头截断")
        pos += 4  # compression dictionary id u16 + frame size u16
        c1, c4, c8 = read_i32(), read_i32(), read_i32()
        count_types = read_i32()
        pos += 4  # countObjects u16 + countArrays u16
        size_total = read_i32()
        size_compressed = read_i32()
        count_blocks = read_i32()
        blob_bytes = read_i32()
        c2 = 0
        buf1_size, buf1_compressed = size_total, size_compressed
    block_sizes_bytes = 0
    if version >= 4:
        c2 = read_i32()
        block_sizes_bytes = read_i32()
    buf2 = None
    if version >= 5:
        buf1_size, buf1_compressed = read_i32(), read_i32()
        buf2_size, buf2_compressed = read_i32(), read_i32()
        b2_c1, b2_c2, b2_c4, b2_c8 = (read_i32(), read_i32(),
                                      read_i32(), read_i32())
        read_i32()  # countNodes（分配提示）
        count_objects2 = read_i32()
        read_i32()  # countArrays
        read_i32()  # countArrayElements
        buf2 = (buf2_size, buf2_compressed, b2_c1, b2_c2, b2_c4, b2_c8,
                count_objects2)

    # ---- buffer1
    # v<5 且 Zstd：buffer 与 binary blobs 是两个连续 frame 一起解
    decompressed1_size = buf1_size
    if version < 5 and method == 2:
        decompressed1_size += blob_bytes
    raw1 = data[pos:pos + buf1_compressed]
    if len(raw1) < buf1_compressed:
        raise KV3Error("KV3 buffer1 截断")
    pos += buf1_compressed
    buffer1 = _decompress(method, raw1, decompressed1_size)
    lanes1, offset = _split_lanes(buffer1, c1, c2, c4, c8,
                                  align_empty_to_8=version < 5)
    if c4 <= 0:
        raise KV3Error("KV3 缺少字符串计数 lane")
    count_strings = lanes1.take(4, "<i")
    if count_strings < 0 or count_strings > 10_000_000:
        raise KV3Error(f"KV3 字符串数异常 {count_strings}")

    blobs: list[bytes] = []
    blob_sizes_region = b""
    if version >= 5:
        # 字符串在 buffer1 的 1 字节 lane 里
        strings = []
        for _ in range(count_strings):
            end = lanes1.b1.find(b"\x00", lanes1.p1)
            if end < 0:
                raise KV3Error("KV3 字符串表截断")
            strings.append(lanes1.b1[lanes1.p1:end].decode(
                "utf-8", errors="replace"))
            lanes1.p1 = end + 1
        aux = lanes1
        (buf2_size, buf2_compressed, b2_c1, b2_c2, b2_c4, b2_c8,
         count_objects2) = buf2
        raw2 = data[pos:pos + buf2_compressed]
        if len(raw2) < buf2_compressed:
            raise KV3Error("KV3 buffer2 截断")
        pos += buf2_compressed
        buffer2 = _decompress(method, raw2, buf2_size)
        if count_objects2 < 0 or count_objects2 * 4 > len(buffer2):
            raise KV3Error("KV3 对象长度表越界")
        object_lengths = list(struct.unpack_from(
            f"<{count_objects2}i", buffer2, 0)) if count_objects2 else []
        lanes2, offset2 = _split_lanes(
            buffer2[count_objects2 * 4:], b2_c1, b2_c2, b2_c4, b2_c8)
        types_start = count_objects2 * 4 + offset2
        types = buffer2[types_start:types_start + count_types]
        if len(types) < count_types:
            raise KV3Error("KV3 类型流截断")
        rest = buffer2[types_start + count_types:]
        if count_blocks == 0:
            buffer, object_lens = lanes2, object_lengths
            reader = _KV3Reader(version, strings, types, buffer, aux,
                                object_lens, blobs)
            return reader.read_root()
        blob_sizes_region = rest
        buffer, object_lens = lanes2, object_lengths
    else:
        strings_start = offset
        strings, offset = _read_strings(buffer1, offset, count_strings)
        if version == 1:
            types_length = size_total - offset - 4
        else:
            # v2-v4 的 CountTypes 含字符串表字节数（VRF 同式）
            types_length = count_types - (offset - strings_start)
        types = buffer1[offset:offset + types_length]
        if len(types) < types_length:
            raise KV3Error("KV3 类型流截断")
        offset += types_length
        aux = lanes1
        buffer, object_lens = lanes1, []
        if count_blocks == 0:
            reader = _KV3Reader(version, strings, types, buffer, aux,
                                object_lens, blobs)
            return reader.read_root()
        blob_sizes_region = buffer1[offset:]

    # ---- binary blobs（v>=2）
    if len(blob_sizes_region) < count_blocks * 4 + 4:
        raise KV3Error("KV3 blob 长度表截断")
    blob_lengths = list(struct.unpack_from(
        f"<{count_blocks}i", blob_sizes_region, 0))
    trailer = struct.unpack_from(
        "<I", blob_sizes_region, count_blocks * 4)[0]
    if trailer != 0xFFEEDD00:
        raise KV3Error("KV3 blob trailer 异常")
    sizes_table = blob_sizes_region[count_blocks * 4 + 4:]
    if sum(blob_lengths) != blob_bytes or min(blob_lengths, default=0) < 0:
        raise KV3Error("KV3 blob 长度与头部不一致")
    if method == 0:
        for length in blob_lengths:
            blob = data[pos:pos + length]
            if len(blob) < length:
                raise KV3Error("KV3 blob 数据截断")
            pos += length
            blobs.append(blob)
    elif method == 1:
        # 每 blob 按 frame 切分、链式 LZ4（后帧可引用前 blob）。
        # 纯 Python 实现链式窗口：维护已解压历史作字典。
        history = bytearray()
        table_pos = 0
        for length in blob_lengths:
            blob = bytearray()
            while len(blob) < length:
                if table_pos + 2 > len(sizes_table):
                    raise KV3Error("KV3 blob 压缩尺寸表截断")
                frame_size = struct.unpack_from(
                    "<H", sizes_table, table_pos)[0]
                table_pos += 2
                frame = data[pos:pos + frame_size]
                if len(frame) < frame_size:
                    raise KV3Error("KV3 blob frame 截断")
                pos += frame_size
                chunk = _lz4_with_history(frame, history)
                blob += chunk
                history += chunk
            blobs.append(bytes(blob[:length]))
    elif method == 2:
        if version >= 5:
            compressed_blobs = size_compressed - buf1_compressed \
                - buf2[1]
            raw = data[pos:pos + compressed_blobs]
            if len(raw) < compressed_blobs:
                raise KV3Error("KV3 blob 数据截断")
            pos += compressed_blobs
            # 多 frame 拼接：逐 frame 解（zstd frame 自带长度时
            # 标准库可整段解；不行则按 blob 长度逐个试）
            whole = _zstd_frames(raw, blob_bytes)
            cursor = 0
            for length in blob_lengths:
                blobs.append(whole[cursor:cursor + length])
                cursor += length
        else:
            cursor = buf1_size
            for length in blob_lengths:
                blobs.append(buffer1[cursor:cursor + length])
                cursor += length
    reader = _KV3Reader(version, strings, types, buffer, aux,
                        object_lens, blobs)
    return reader.read_root()


def _lz4_with_history(data: bytes, history: bytearray) -> bytes:
    """链式 LZ4 frame：offset 可引用 history 尾部。"""
    out = bytearray()
    pos, n = 0, len(data)
    while pos < n:
        token = data[pos]
        pos += 1
        literal_len = token >> 4
        if literal_len == 15:
            while True:
                b = data[pos]
                pos += 1
                literal_len += b
                if b != 255:
                    break
        out += data[pos:pos + literal_len]
        pos += literal_len
        if pos >= n:
            break
        offset = data[pos] | (data[pos + 1] << 8)
        pos += 2
        match_len = token & 0x0F
        if match_len == 15:
            while True:
                b = data[pos]
                pos += 1
                match_len += b
                if b != 255:
                    break
        match_len += 4
        combined = history + out
        if offset == 0 or offset > len(combined):
            raise KV3Error("LZ4 链式 offset 非法")
        start = len(combined) - offset
        for i in range(match_len):
            out.append(combined[start + i] if start + i < len(combined)
                       else out[start + i - len(history)])
    return bytes(out)


def _zstd_frames(data: bytes, expected: int) -> bytes:
    try:
        out = zstd_decompress(data, expected)
        if len(out) == expected:
            return out
    except KV3Error:
        pass
    # 逐 frame：zstd frame magic 28 B5 2F FD
    out = bytearray()
    pos = 0
    while pos < len(data) and len(out) < expected:
        nxt = data.find(b"\x28\xb5\x2f\xfd", pos + 4)
        chunk = data[pos:] if nxt < 0 else data[pos:nxt]
        out += zstd_decompress(chunk, expected - len(out))
        pos = len(data) if nxt < 0 else nxt
    if len(out) != expected:
        raise KV3Error("Zstd blob 解压长度不符")
    return bytes(out)


def parse_compiled_kv3(data: bytes):
    """解析 .vdata_c 类编译资源：取 DATA 块的二进制/文本 KV3；
    若本身就是裸 KV3 也可。"""
    if len(data) >= 4:
        magic = struct.unpack_from("<I", data, 0)[0]
        if magic == 0x03564B56 or magic & 0xFFFFFF00 == 0x4B563300:
            return parse_binary_kv3(data)
    if data.lstrip()[:4] == b"<!--":
        from .kv import parse_kv3_text, decode_text
        return parse_kv3_text(decode_text(data))
    blocks = resource_blocks(data)
    block = blocks.get("DATA")
    if block is None:
        raise KV3Error(f"编译资源无 DATA 块（有 {sorted(blocks)}）")
    if block.lstrip()[:4] == b"<!--":
        from .kv import parse_kv3_text, decode_text
        return parse_kv3_text(decode_text(block))
    return parse_binary_kv3(block)
