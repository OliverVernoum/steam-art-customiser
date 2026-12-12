"""Read-only parsers for Valve's KeyValues files ("VDF").

Text VDF (libraryfolders.vdf, loginusers.vdf, *.acf) looks like:
    "AppState" { "appid" "620"  "name" "Portal 2" }
Binary VDF (shortcuts.vdf) stores the same tree as type-tagged bytes.

Valve treats keys case-insensitively and files in the wild mix "AppName"/"appname",
so every key is lower-cased here. Values are left exactly as found.
These files come from disk and can be corrupt or hostile, so both parsers cap size and
depth and raise VDFError instead of crashing.
"""
import re
import struct
from pathlib import Path

MAX_BYTES = 16 * 1024 * 1024  # real files are KBs; anything this big is corrupt
MAX_DEPTH = 32


class VDFError(ValueError):
    pass


# One token per match: quoted string | { | } | comment | [$CONDITIONAL] | bare word | whitespace
_TOKEN = re.compile(r'"((?:\\.|[^"\\])*)"|(\{)|(\})|//[^\n]*|\[[^\]\n]*\]|([^\s{}"]+)|\s+')
_ESCAPES = {"n": "\n", "t": "\t", "\\": "\\", '"': '"'}


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: _ESCAPES.get(m.group(1), "\\" + m.group(1)), s)


def loads(text: str) -> dict:
    """Parse text VDF into nested dicts of str -> str | dict."""
    text = text.removeprefix("\ufeff")  # a byte-order mark from Notepad is not a key
    root: dict = {}
    stack = [root]
    key = None
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            raise VDFError(f"unexpected character at offset {pos}")
        pos = m.end()
        quoted, opened, closed, bare = m.group(1), m.group(2), m.group(3), m.group(4)
        if opened:
            if key is None:
                raise VDFError("'{' without a key")
            if len(stack) > MAX_DEPTH:
                raise VDFError("nesting too deep")
            child: dict = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif closed:
            if key is not None or len(stack) == 1:
                raise VDFError("unbalanced '}'")
            stack.pop()
        elif quoted is not None or bare is not None:
            word = _unescape(quoted) if quoted is not None else bare
            if key is None:
                key = word.lower()
            else:
                stack[-1][key] = word
                key = None
        # else: whitespace, comment or [$PLATFORM] conditional, all ignored
    if key is not None or len(stack) != 1:
        raise VDFError("unexpected end of file")
    return root


def loads_binary(data: bytes) -> dict:
    """Parse binary VDF (shortcuts.vdf). Ints are returned as Python ints."""
    if len(data) > MAX_BYTES:
        raise VDFError("file too large")
    pos = 0

    def cstr() -> str:
        nonlocal pos
        end = data.find(b"\0", pos)
        if end < 0:
            raise VDFError("unterminated string")
        s = data[pos:end].decode("utf-8", "replace")
        pos = end + 1
        return s

    def read_map(depth: int) -> dict:
        nonlocal pos
        if depth > MAX_DEPTH:
            raise VDFError("nesting too deep")
        out: dict = {}
        while True:
            if pos >= len(data):
                raise VDFError("truncated file")
            kind = data[pos]
            pos += 1
            if kind == 0x08:  # end of map
                return out
            key = cstr().lower()
            if kind == 0x00:
                out[key] = read_map(depth + 1)
            elif kind == 0x01:
                out[key] = cstr()
            elif kind in (0x02, 0x03, 0x07):  # int32, float32, uint64
                fmt = {0x02: "<i", 0x03: "<f", 0x07: "<Q"}[kind]
                try:
                    out[key] = struct.unpack_from(fmt, data, pos)[0]
                except struct.error:
                    raise VDFError("truncated number") from None
                pos += struct.calcsize(fmt)
            else:
                raise VDFError(f"unknown type byte 0x{kind:02x} at offset {pos - 1}")

    return read_map(0)


def _read_capped(path: Path) -> bytes:
    if path.stat().st_size > MAX_BYTES:
        raise VDFError(f"{path.name} is too large")
    return path.read_bytes()


def load(path: Path) -> dict:
    return loads(_read_capped(path).decode("utf-8-sig", "replace"))  # -sig drops a BOM


def load_binary(path: Path) -> dict:
    return loads_binary(_read_capped(path))
