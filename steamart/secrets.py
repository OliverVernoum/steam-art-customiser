"""API key storage in the OS keychain. Values are never logged or printed."""
import keyring
from keyring.errors import KeyringError

SERVICE = "steamart"


class KeychainUnavailable(Exception):
    pass


def _validate(value: str) -> str:
    value = value.strip()
    if not (1 <= len(value) <= 200) or not value.isascii() or not value.isprintable() or any(c.isspace() for c in value):
        raise ValueError("invalid key")
    return value


def _secure(backend) -> bool:
    """False for the null/fail backends and keyrings.alt (plaintext files): they would store the key unprotected."""
    if type(backend).__module__.startswith("keyrings.alt") or backend.priority < 1:
        return False
    # The chainer delegates to real backends, so each of those must be secure too.
    return all(_secure(b) for b in getattr(backend, "backends", ()))


def get_key(name: str = "steamgriddb") -> str | None:
    if not _secure(keyring.get_keyring()):
        return None
    try:
        return keyring.get_password(SERVICE, name)
    except KeyringError:
        return None


def set_key(value: str, name: str = "steamgriddb") -> None:
    value = _validate(value)
    if not _secure(keyring.get_keyring()):
        raise KeychainUnavailable("OS keychain unavailable")
    try:
        keyring.set_password(SERVICE, name, value)
    except KeyringError as e:
        raise KeychainUnavailable("OS keychain unavailable") from e


def delete_key(name: str = "steamgriddb") -> None:
    try:
        keyring.delete_password(SERVICE, name)
    except keyring.errors.PasswordDeleteError:
        return  # no key stored: nothing to delete
    except KeyringError as e:
        raise KeychainUnavailable("OS keychain unavailable") from e
