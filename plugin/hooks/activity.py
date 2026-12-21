#!/usr/bin/env python3
"""Tells Chargehand's live view what the lead's Claude Code session is doing (UI-PLAN §2.4).

Claude Code runs it on UserPromptSubmit, PreToolUse, PostToolUse for TodoWrite, and Stop.
It hands the hook event to `chargehand activity`, which turns it into a short phrase,
such as "Running make check" or the task in progress, and appends it to the lead log.

It must never slow or stop the session: it starts chargehand in the background, doesn't
wait for it, prints nothing and always exits 0. No chargehand on PATH means nothing to do.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


def main() -> int:
    try:
        event = sys.stdin.buffer.read(1 << 20)
        exe = shutil.which("chargehand")
        if exe is None or not Path(exe).is_absolute():
            return 0
        child = subprocess.Popen(
            [exe, "activity"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,  # it finishes on its own after the hook returns
        )
        if child.stdin is not None:
            child.stdin.write(event)
            child.stdin.close()
    except Exception:  # the view is a nicety: never let it break a tool call
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
