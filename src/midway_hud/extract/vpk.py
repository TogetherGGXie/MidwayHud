"""VPK（Valve Pak）只读解析，纯标准库。

只解析 pak01_dir.vpk 的目录树索引，按需从分卷 pak01_NNN.vpk
读单个文件，不解压全包。格式（v1/v2）：
  header: signature u32=0x55AA1234, version u32, tree_size u32
          v2 追加 file_data_section_size / archive_md5_section_size /
          other_md5_section_size / signature_section_size（各 u32）
  tree:   ext\\0 path\\0 filename\\0 循环（空串结束每一层），
          每文件: crc u32, preload_bytes u16, archive_index u16,
          entry_offset u32, entry_length u32, terminator u16=0xFFFF,
          随后 preload 数据。archive_index=0x7FFF 表示数据在
          dir 文件自身（偏移相对 header+tree 末尾），否则在
          同名前缀的编号分卷里（偏移相对分卷文件头）。
路径统一小写、正斜杠。CRC 不校验（只读提取，损坏时由上层
解析失败计数暴露）。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

SIGNATURE = 0x55AA1234
DIR_ARCHIVE = 0x7FFF


class VPKError(ValueError):
    pass


@dataclass
class VPKEntry:
    path: str
    archive_index: int
    offset: int
    length: int
    preload: bytes = b""


class VPK:
    def __init__(self, dir_path: str | Path):
        self.dir_path = Path(dir_path)
        self.entries: dict[str, VPKEntry] = {}
        self._data_base = 0  # dir 文件内嵌数据的起始偏移
        self._parse_index()

    def __enter__(self) -> "VPK":
        return self

    def __exit__(self, *exc) -> None:
        return None

    # ---------------------------------------------------------- 索引
    def _parse_index(self) -> None:
        try:
            with open(self.dir_path, "rb") as fh:
                header = fh.read(12)
                if len(header) < 12:
                    raise VPKError(f"{self.dir_path.name}: 文件太小")
                signature, version, tree_size = struct.unpack("<III", header)
                if signature != SIGNATURE:
                    raise VPKError(
                        f"{self.dir_path.name}: 不是 VPK（signature "
                        f"0x{signature:08X}）")
                if version == 2:
                    extra = fh.read(16)
                    if len(extra) < 16:
                        raise VPKError(f"{self.dir_path.name}: v2 头截断")
                    header_size = 28
                elif version == 1:
                    header_size = 12
                else:
                    raise VPKError(
                        f"{self.dir_path.name}: 不支持的 VPK 版本 {version}")
                tree = fh.read(tree_size)
                if len(tree) < tree_size:
                    raise VPKError(f"{self.dir_path.name}: 目录树截断")
                self._data_base = header_size + tree_size
        except OSError as exc:
            raise VPKError(f"读不了 {self.dir_path}: {exc}") from exc

        pos = 0

        def read_cstr() -> str:
            nonlocal pos
            end = tree.find(b"\x00", pos)
            if end < 0:
                raise VPKError(f"{self.dir_path.name}: 目录树字符串未终止")
            raw = tree[pos:end]
            pos = end + 1
            return raw.decode("utf-8", errors="replace")

        while True:
            ext = read_cstr()
            if not ext:
                break
            while True:
                folder = read_cstr()
                if not folder:
                    break
                while True:
                    name = read_cstr()
                    if not name:
                        break
                    if pos + 18 > len(tree):
                        raise VPKError(f"{self.dir_path.name}: 条目截断")
                    _crc, preload_len, archive_index, offset, length, term = \
                        struct.unpack_from("<IHHIIH", tree, pos)
                    pos += 18
                    if term != 0xFFFF:
                        raise VPKError(
                            f"{self.dir_path.name}: 条目终止符异常 "
                            f"0x{term:04X}")
                    preload = tree[pos:pos + preload_len]
                    pos += preload_len
                    parts = []
                    if folder and folder != " ":
                        parts.append(folder)
                    filename = f"{name}.{ext}" if ext != " " else name
                    parts.append(filename)
                    path = "/".join(parts).replace("\\", "/").lower()
                    self.entries[path] = VPKEntry(
                        path=path, archive_index=archive_index,
                        offset=offset, length=length, preload=preload)

    # ---------------------------------------------------------- 读取
    def __contains__(self, path: str) -> bool:
        return path.lower() in self.entries

    def __len__(self) -> int:
        return len(self.entries)

    def paths(self) -> list[str]:
        return list(self.entries)

    def _archive_path(self, index: int) -> Path:
        stem = self.dir_path.stem  # pak01_dir
        if stem.endswith("_dir"):
            stem = stem[:-4]
        return self.dir_path.with_name(f"{stem}_{index:03d}.vpk")

    def read(self, path: str) -> bytes:
        entry = self.entries.get(path.lower())
        if entry is None:
            raise VPKError(f"VPK 里没有 {path}")
        if entry.length == 0:
            return entry.preload
        if entry.archive_index == DIR_ARCHIVE:
            archive, base = self.dir_path, self._data_base
        else:
            archive, base = self._archive_path(entry.archive_index), 0
        try:
            with open(archive, "rb") as fh:
                fh.seek(base + entry.offset)
                data = fh.read(entry.length)
        except OSError as exc:
            raise VPKError(f"读不了分卷 {archive.name}: {exc}") from exc
        if len(data) < entry.length:
            raise VPKError(f"{path}: 分卷数据截断"
                           f"（要 {entry.length}，得 {len(data)}）")
        return entry.preload + data
