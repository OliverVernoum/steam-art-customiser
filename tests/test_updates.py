import hashlib
import tomllib
from pathlib import Path

import httpx
import pytest

from steamart import __version__, updates

DATA = b"MZ fake installer" * 100
SHA = hashlib.sha256(DATA).hexdigest()
NAME = "SteamArtCustomiser-9.0.0-Windows-Setup.exe"
URL = updates.DOWNLOAD_PREFIX + "v9.0.0/" + NAME


def release(tag="v9.0.0", **asset):
    a = {"name": NAME, "browser_download_url": URL, "size": len(DATA), "digest": "sha256:" + SHA}
    a.update(asset)
    return {"tag_name": tag, "html_url": updates.PAGE_PREFIX + "tag/" + tag, "assets": [a]}


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def api(reply, status=200):
    return client(lambda req: httpx.Response(status, json=reply))


def test_version_matches_pyproject():
    root = Path(__file__).resolve().parent.parent
    assert tomllib.loads((root / "pyproject.toml").read_text())["project"]["version"] == __version__


def test_newer_release_found():
    u = updates.check(api(release()), current="1.1.0", suffix="-Windows-Setup.exe")
    assert (u.version, u.asset_name, u.sha256) == ("9.0.0", NAME, SHA)


def test_same_or_older_is_none():
    assert updates.check(api(release("v1.1.0")), current="1.1.0") is None
    assert updates.check(api(release("v1.0.9")), current="1.1.0") is None
    assert updates.check(api({}, status=404), current="1.1.0") is None


@pytest.mark.parametrize("bad", [
    {"browser_download_url": "https://evil.example/x.exe"},
    {"browser_download_url": "https://github.com/someone/else/releases/download/v9.0.0/" + NAME},
    {"name": "../../evil-Windows-Setup.exe"},
    {"size": 10**12},
])
def test_untrusted_assets_ignored(bad):
    u = updates.check(api(release(**bad)), current="1.1.0", suffix="-Windows-Setup.exe")
    assert u.version == "9.0.0" and u.asset_url is None  # still tells the user, but offers no download


def test_bad_replies():
    for reply in ([], {"tag_name": "latest", "html_url": updates.PAGE_PREFIX}, {**release(), "html_url": "https://evil.example/"}):
        with pytest.raises(updates.UpdateError):
            updates.check(api(reply), current="1.1.0")
    with pytest.raises(updates.UpdateError):
        updates.check(api({}, status=500))
    with pytest.raises(updates.UpdateError):
        updates.check(client(lambda req: httpx.Response(200, content=b"x" * (updates.MAX_REPLY + 1))))


def test_asset_suffix():
    assert updates.asset_suffix("Windows", "AMD64") == "-Windows-Setup.exe"
    assert updates.asset_suffix("Darwin", "arm64") == "-macOS-arm64.zip"
    assert updates.asset_suffix("Darwin", "x86_64") is None
    assert updates.asset_suffix("Linux", "x86_64") == "-Linux-x86_64.tar.gz"


def files(redirect_to="https://release-assets.githubusercontent.com/abc", body=DATA):
    def handler(req):
        if str(req.url) == URL:
            return httpx.Response(302, headers={"location": redirect_to})
        return httpx.Response(200, content=body)
    return client(handler)


def update():
    return updates.check(api(release()), current="1.1.0", suffix="-Windows-Setup.exe")


def test_download_verifies(tmp_path):
    seen = []
    path = updates.download(update(), files(), tmp_path, lambda d, t: seen.append(d))
    assert path == tmp_path / NAME and path.read_bytes() == DATA and seen[-1] == len(DATA)


@pytest.mark.parametrize("kw", [
    {"redirect_to": "https://evil.example/x"},
    {"redirect_to": "http://release-assets.githubusercontent.com/x"},
    {"body": DATA[:-1] + b"!"},
    {"body": DATA + b"extra"},
])
def test_download_refuses(tmp_path, kw):
    with pytest.raises(updates.UpdateError):
        updates.download(update(), files(**kw), tmp_path)
    assert list(tmp_path.iterdir()) == []  # nothing (not even a .part file) is left


def test_download_needs_digest(tmp_path):
    u = updates.check(api(release(digest=None)), current="1.1.0", suffix="-Windows-Setup.exe")
    with pytest.raises(updates.UpdateError):
        updates.download(u, files(), tmp_path)
