import keyring
import keyring.backends.fail
import keyring.backends.null
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import KeyringError

from steamart import secrets


class Mem(KeyringBackend):
    priority = 1

    def __init__(self):
        self.d = {}

    def get_password(self, s, u):
        return self.d.get((s, u))

    def set_password(self, s, u, p):
        self.d[(s, u)] = p

    def delete_password(self, s, u):
        self.d.pop((s, u), None)


class Broken(Mem):
    def get_password(self, s, u):
        raise KeyringError("x")

    def set_password(self, s, u, p):
        raise KeyringError("x")


@pytest.fixture
def restore():
    old = keyring.get_keyring()
    yield
    keyring.set_keyring(old)


def test_roundtrip(restore):
    keyring.set_keyring(Mem())
    assert secrets.get_key() is None
    secrets.set_key("  abc123  ")
    assert secrets.get_key() == "abc123"
    secrets.delete_key()
    assert secrets.get_key() is None


@pytest.mark.parametrize("bad", ["", "   ", "a b", "é", "x" * 201, "a\tb"])
def test_invalid(restore, bad):
    keyring.set_keyring(Mem())
    with pytest.raises(ValueError):
        secrets.set_key(bad)


def test_unavailable(restore):
    keyring.set_keyring(Broken())
    assert secrets.get_key() is None
    with pytest.raises(secrets.KeychainUnavailable):
        secrets.set_key("abc")


class Plain(Mem):
    __module__ = "keyrings.alt.file"  # looks like the plaintext-file backend


class Low(Mem):
    priority = 0.5


@pytest.mark.parametrize("backend", [Plain, Low, keyring.backends.null.Keyring, keyring.backends.fail.Keyring])
def test_insecure_backend_refused(restore, backend):
    keyring.set_keyring(Mem())
    secrets.set_key("abc")
    keyring.set_keyring(backend())
    assert secrets.get_key() is None
    with pytest.raises(secrets.KeychainUnavailable):
        secrets.set_key("abc")


def test_chainer_with_insecure_member_refused(restore):
    class Chain(Mem):
        priority = 10
        backends = [Mem(), Plain()]

    keyring.set_keyring(Chain())
    with pytest.raises(secrets.KeychainUnavailable):
        secrets.set_key("abc")
