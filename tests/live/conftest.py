"""The live tests' view of the developer's real environment, read before any fixture runs.

The autouse `isolated_env` fixture gives every test a scratch home, a stub `agy` first on
PATH and no session bus. A live test puts the real ones back, because the real agy signs
in through the real home's keyring and session bus.
"""

import os

import pytest

REAL = {
    name: os.environ.get(name)
    for name in ("HOME", "PATH", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
}


@pytest.fixture
def real_env(monkeypatch):
    """The real home, PATH and session bus, with the state root still a scratch one."""
    for name, value in REAL.items():
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)
