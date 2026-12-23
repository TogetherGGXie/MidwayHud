"""Valve KeyValues 文本解析（KV1 + KV3 text），纯标准库。

KV1：npc_items*.txt、本地化 addon_english.txt、libraryfolders.vdf、
appmanifest_*.acf 都是这个格式。容错要点：
- // 注释、#base/#include 指令行跳过；
- 条件标记 [$WIN32] / [!$X360] 跳过（不做平台求值，取全部）；
- 重复键：后值覆盖前值，但若两者都是 dict 则浅合并（本地化
  Tokens 分段出现时不丢）；
- 无引号裸字符串、转义序列。
KV3 text：<!-- kv3 ... --> 头 + key = value，数组 []、对象 {}、
多行字符串、resource:"..." 等带 flag 前缀的值。
解析失败抛 KVError，调用方降级并计数，不猜。
"""
from __future__ import annotations

import re


class KVError(ValueError):
    pass


# ---------------------------------------------------------------- KV1

_TOKEN_RE = re.compile(r"""
    \s*(?:
        (?P<comment>//[^\n]*)
      | (?P<brace>[{}])
      | (?P<cond>\[[^\]]*\])
      | "(?P<quoted>(?:\\.|[^"\\])*)"
      | (?P<bare>[^\s{}"\[\]]+)
    )""", re.VERBOSE)


def _unescape(text: str) -> str:
    if "\\" not in text:
        return text
    # Steam libraryfolders.vdf stores Windows paths. Keep separators in
    # drive-qualified paths even when a fixture or pasted path uses one
    # backslash instead of the escaped form written by Steam.
    if re.match(r"^[A-Za-z]:\\", text):
        return text.replace("\\\\", "\\")
    out = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            out.append({"n": "\n", "t": "\t", "r": "\r", "\\": "\\"}
                       .get(nxt, "\\" + nxt))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _kv1_tokens(text: str):
    pos, n = 0, len(text)
    while pos < n:
        m = _TOKEN_RE.match(text, pos)
        if not m:
            if text[pos:].strip():
                raise KVError(f"KV1 无法解析的字符 @{pos}: {text[pos:pos+20]!r}")
            break
        pos = m.end()
        if m.group("comment") is not None or m.group("cond") is not None:
            continue
        if m.group("brace"):
            yield m.group("brace")
        elif m.group("quoted") is not None:
            yield _unescape(m.group("quoted"))
        else:
            yield m.group("bare")


def parse_kv1(text: str) -> dict:
    """解析 KV1 文本为嵌套 dict（叶子为 str）。"""
    tokens = list(_kv1_tokens(text))
    pos = 0

    def parse_block() -> dict:
        nonlocal pos
        result: dict = {}
        while pos < len(tokens):
            tok = tokens[pos]
            if tok == "}":
                pos += 1
                return result
            if tok == "{":
                raise KVError("KV1 出现无键的 {")
            key = tok
            pos += 1
            if key.startswith("#"):  # #base / #include 指令：跳过其参数
                if pos < len(tokens) and tokens[pos] not in ("{", "}"):
                    pos += 1
                continue
            if pos >= len(tokens):
                raise KVError(f"KV1 键 {key!r} 缺少值")
            nxt = tokens[pos]
            if nxt == "{":
                pos += 1
                value = parse_block()
            elif nxt == "}":
                raise KVError(f"KV1 键 {key!r} 缺少值")
            else:
                value = nxt
                pos += 1
            old = result.get(key)
            if isinstance(old, dict) and isinstance(value, dict):
                old.update(value)
            else:
                result[key] = value
        return result

    return parse_block()


def decode_text(data: bytes) -> str:
    """游戏文本文件编码容错：UTF-8 BOM / UTF-16 / GBK 兜底。"""
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("gbk", errors="replace")


def localization_tokens(data: bytes) -> dict[str, str]:
    """从本地化文件提取 Tokens 表（大小写不敏感键另存小写副本）。"""
    parsed = parse_kv1(decode_text(data))
    tokens: dict[str, str] = {}

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key.lower() == "tokens" and isinstance(value, dict):
                    for k, v in value.items():
                        if isinstance(v, str):
                            tokens[k] = v
                else:
                    walk(value)

    walk(parsed)
    return tokens


# ------------------------------------------------------------ KV3 text

_KV3_HEADER_RE = re.compile(r"<!--\s*kv3\b.*?-->", re.DOTALL)


class _KV3TextParser:
    def __init__(self, text: str):
        self.text = _KV3_HEADER_RE.sub("", text, count=1)
        self.pos = 0
        self.n = len(self.text)

    def _skip(self):
        while self.pos < self.n:
            ch = self.text[self.pos]
            if ch.isspace() or ch == ",":
                self.pos += 1
            elif self.text.startswith("//", self.pos):
                end = self.text.find("\n", self.pos)
                self.pos = self.n if end < 0 else end + 1
            elif self.text.startswith("/*", self.pos):
                end = self.text.find("*/", self.pos + 2)
                self.pos = self.n if end < 0 else end + 2
            else:
                break

    def _peek(self) -> str:
        self._skip()
        return self.text[self.pos] if self.pos < self.n else ""

    def parse(self):
        value = self._value()
        return value

    def _value(self):
        ch = self._peek()
        if ch == "{":
            return self._object()
        if ch == "[":
            return self._array()
        if self.text.startswith("#[", self.pos):
            end = self.text.find("]", self.pos)
            if end < 0:
                raise KVError("KV3 hex 数组未闭合")
            hexpart = re.sub(r"\s+", "", self.text[self.pos + 2:end])
            self.pos = end + 1
            try:
                return bytes.fromhex(hexpart)
            except ValueError as exc:
                raise KVError(f"KV3 hex 数组非法: {exc}") from exc
        if self.text.startswith('"""', self.pos):
            end = self.text.find('"""', self.pos + 3)
            if end < 0:
                raise KVError("KV3 多行字符串未闭合")
            value = self.text[self.pos + 3:end]
            self.pos = end + 3
            return value
        if ch == '"':
            return self._string()
        # 裸值：true/false/null/数字，或 flag: 前缀（resource:"x"）
        m = re.match(r"[A-Za-z_][A-Za-z0-9_]*\s*:", self.text[self.pos:])
        if m and not re.match(r"(true|false|null)\b", self.text[self.pos:]):
            self.pos += m.end()
            return self._value()
        m = re.match(r"[^\s,\]{}]+", self.text[self.pos:])
        if not m:
            raise KVError(f"KV3 无法解析的值 @{self.pos}")
        raw = m.group(0)
        self.pos += m.end()
        low = raw.lower()
        if low == "true":
            return True
        if low == "false":
            return False
        if low == "null":
            return None
        try:
            return int(raw)
        except ValueError:
            pass
        try:
            return float(raw)
        except ValueError:
            return raw

    def _string(self) -> str:
        assert self.text[self.pos] == '"'
        self.pos += 1
        out = []
        while self.pos < self.n:
            ch = self.text[self.pos]
            if ch == "\\" and self.pos + 1 < self.n:
                nxt = self.text[self.pos + 1]
                out.append({"n": "\n", "t": "\t", "r": "\r"}.get(nxt, nxt))
                self.pos += 2
            elif ch == '"':
                self.pos += 1
                return "".join(out)
            else:
                out.append(ch)
                self.pos += 1
        raise KVError("KV3 字符串未闭合")

    def _key(self) -> str:
        self._skip()
        if self.pos < self.n and self.text[self.pos] == '"':
            return self._string()
        m = re.match(r"[^\s=,{}[\]]+", self.text[self.pos:])
        if not m:
            raise KVError(f"KV3 无法解析的键 @{self.pos}")
        self.pos += m.end()
        return m.group(0)

    def _object(self) -> dict:
        self.pos += 1  # {
        result = {}
        while True:
            ch = self._peek()
            if ch == "}":
                self.pos += 1
                return result
            if not ch:
                raise KVError("KV3 对象未闭合")
            key = self._key()
            self._skip()
            if self.pos < self.n and self.text[self.pos] == "=":
                self.pos += 1
            result[key] = self._value()

    def _array(self) -> list:
        self.pos += 1  # [
        result = []
        while True:
            ch = self._peek()
            if ch == "]":
                self.pos += 1
                return result
            if not ch:
                raise KVError("KV3 数组未闭合")
            result.append(self._value())


def parse_kv3_text(text: str):
    return _KV3TextParser(text).parse()


def parse_any_text(data: bytes):
    """按内容嗅探 KV3 text / KV1，返回解析结果。"""
    text = decode_text(data)
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped.startswith("<!--") and "kv3" in stripped[:64]:
        return parse_kv3_text(text)
    return parse_kv1(text)
