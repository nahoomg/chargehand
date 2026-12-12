"""A launcher that confines a command with Landlock, then becomes it (SPEC §6.5).

`python -I -m chargehand.confine COMMAND [ARGS...]` scopes itself so that it, and every
process it starts, can't connect to an abstract unix socket or signal a process created
outside the scope. Then it execs COMMAND, which in bwrap mode is bwrap. Hiding files
can't hide abstract sockets, because they live in the network namespace, and the worker
needs the network. The X server's socket is one: with `xhost +si:localuser`, any process
of the user that reaches it can type into the user's windows.

Scopes need Landlock ABI 6 (Linux 6.12). The launcher runs as its own program, imports
only the standard library, and runs with `-I`, so nothing from its working directory,
which may be a run clone, is imported.
"""

import ctypes
import os
import struct
import sys

SCOPE_ABI = 6  # the first Landlock ABI with scopes
_CREATE_RULESET = 444  # syscall numbers, the same on every architecture Chargehand runs on
_RESTRICT_SELF = 446
_CREATE_RULESET_VERSION = 1 << 0
_SCOPE_ABSTRACT_UNIX_SOCKET = 1 << 0
_SCOPE_SIGNAL = 1 << 1
_PR_SET_NO_NEW_PRIVS = 38
# struct landlock_ruleset_attr: handled_access_fs, handled_access_net, scoped
_RULESET = struct.pack("=QQQ", 0, 0, _SCOPE_ABSTRACT_UNIX_SOCKET | _SCOPE_SIGNAL)
# What Python sets LC_CTYPE to when it starts in the C locale (PEP 538).
_COERCED_CTYPE = frozenset({"C.UTF-8", "C.utf8", "UTF-8"})


def _syscall(number: int, *args: object) -> int:
    libc = ctypes.CDLL(None, use_errno=True)
    return libc.syscall(ctypes.c_long(number), *args)


def abi() -> int:
    """The kernel's Landlock ABI version, or 0 when Landlock is missing or turned off."""
    version = _syscall(_CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint(1))
    return max(version, 0)


def available() -> bool:
    """True when this kernel can scope abstract unix sockets and signals."""
    return abi() >= SCOPE_ABI


def restrict() -> None:
    """Scope this process and everything it starts from now on. Raises OSError on failure."""
    attr = ctypes.create_string_buffer(_RULESET, len(_RULESET))
    fd = _syscall(_CREATE_RULESET, attr, ctypes.c_size_t(len(_RULESET)), ctypes.c_uint(0))
    if fd < 0:
        raise _error("landlock_create_ruleset")
    try:
        # Landlock needs no_new_privs from an unprivileged process. bwrap sets it too.
        if ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
            raise _error("prctl(PR_SET_NO_NEW_PRIVS)")
        if _syscall(_RESTRICT_SELF, ctypes.c_int(fd), ctypes.c_uint(0)) != 0:
            raise _error("landlock_restrict_self")
    finally:
        os.close(fd)


def _error(call: str) -> OSError:
    code = ctypes.get_errno()
    return OSError(code, f"{call}: {os.strerror(code)}")


def environment(env: dict[str, str]) -> dict[str, str]:
    """`env` without the LC_CTYPE that Python's start-up may have added (PEP 538).

    When the character type resolves to the C locale, and LC_ALL isn't set, Python sets
    LC_CTYPE for itself and its children. That happens when LANG is unset, C, or names a
    locale that isn't installed. The command's environment is built from scratch (SPEC
    §6.4), so the launcher takes a C.UTF-8-like LC_CTYPE back out whenever LC_ALL isn't
    set. A user who passes LC_CTYPE through `[sandbox] env_allow` with that exact value
    loses it, and falls back on LANG.
    """
    coerced = not env.get("LC_ALL") and env.get("LC_CTYPE") in _COERCED_CTYPE
    return {k: v for k, v in env.items() if not (coerced and k == "LC_CTYPE")}


def main(argv: list[str]) -> int:
    """Confine, then exec `argv`. Returns only on failure: 2 for usage, 126 otherwise."""
    if not argv:
        print("usage: python -I -m chargehand.confine COMMAND [ARGS...]", file=sys.stderr)
        return 2
    try:
        restrict()
        # bwrap and its prefix, built by sandbox
        os.execvpe(argv[0], argv, environment(dict(os.environ)))  # noqa: S606
    except OSError as e:
        print(f"chargehand.confine: {argv[0]}: {e.strerror or e}", file=sys.stderr)
    return 126


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
