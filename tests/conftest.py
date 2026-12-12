import os
from pathlib import Path

import pytest

_symlink_to = Path.symlink_to


@pytest.fixture(autouse=True)
def _skip_without_symlinks(monkeypatch):
    """Windows only lets admins or Developer Mode create symlinks (WinError 1314): skip those tests there."""
    def symlink_to(self, *args, **kwargs):
        try:
            return _symlink_to(self, *args, **kwargs)
        except OSError as exc:
            if os.name == "nt":
                pytest.skip(f"can't create symlinks on this PC: {exc}")
            raise
    monkeypatch.setattr(Path, "symlink_to", symlink_to)
