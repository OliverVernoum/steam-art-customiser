import struct

import pytest

from steamart.steam import vdf
from steamart.steam.vdf import VDFError


def test_nested_and_lowercased_keys():
    d = vdf.loads('"Root" { "Key" "Value" "Sub" { "A" "1" } }')
    assert d == {"root": {"key": "Value", "sub": {"a": "1"}}}


def test_escapes():
    assert vdf.loads(r'"k" "a\\b\"c\nd"') == {"k": 'a\\b"c\nd'}


def test_comments_conditionals_bare_tokens():
    d = vdf.loads('// hi\n"a" { b 1 // c\n "x" "y" [$WIN32] }')
    assert d == {"a": {"b": "1", "x": "y"}}


@pytest.mark.parametrize("bad", ['"a" {', '"a" "b" }', '{ "a" "b" }', '"a"', "}"])
def test_text_errors(bad):
    with pytest.raises(VDFError):
        vdf.loads(bad)


def test_too_deep():
    with pytest.raises(VDFError):
        vdf.loads('"a" {' * 100)


def test_acf():
    d = vdf.loads('"AppState"\n{\n\t"appid"\t\t"620"\n\t"name"\t\t"Portal 2"\n\t"UserConfig"\n\t{\n\t\t"language"\t"english"\n\t}\n}')
    assert d["appstate"]["name"] == "Portal 2"
    assert d["appstate"]["userconfig"]["language"] == "english"


def test_binary():
    data = (b"\x00shortcuts\x00\x000\x00" + b"\x02appid\x00" + struct.pack("<i", -1000)
            + b"\x01AppName\x00Game\x00\x08\x08\x08")
    d = vdf.loads_binary(data)
    assert d["shortcuts"]["0"] == {"appid": -1000, "appname": "Game"}


def test_binary_truncated():
    with pytest.raises(VDFError):
        vdf.loads_binary(b"\x00shortcuts\x00\x01a\x00b\x00")
    with pytest.raises(VDFError):
        vdf.loads_binary(b"\x02appid\x00\x01\x00")


def test_bom_file(tmp_path):
    f = tmp_path / "a.vdf"
    f.write_bytes(b"\xef\xbb\xbf" + b'"a" { "b" "c" }')
    assert vdf.load(f) == {"a": {"b": "c"}}  # a BOM must not break the first key


def test_loads_ignores_byte_order_mark():
    assert vdf.loads('﻿"a" { "b" "c" }') == {"a": {"b": "c"}}
