import keyring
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
