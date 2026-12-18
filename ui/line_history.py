"""Readline-backed line editing and persistent input history for the REPL."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

try:  # GNU readline is available in the standard library on the target platform.
    import readline as _readline
except ImportError:  # pragma: no cover - depends on the Python build/platform
    _readline: Any = None


class PayloadPromptHistory:
    """Enable cursor editing and Up/Down input history at the payload prompt.

    Only interactive terminals enable readline. The automatic readline history
    hook is disabled so wizard answers and confirmation choices do not pollute
    the history; the REPL adds each submitted ``payload ❯`` line explicitly.
    History is persisted with mode 0600 because payloads may be sensitive.
    """

    def __init__(self, path: Path, *, max_entries: int = 1_000) -> None:
        self.path = path
        self.max_entries = max_entries
        self._readline: Any | None = None
        self._enabled = False

    @property
    def enabled(self) -> bool:
        return self._enabled

    def enable(self) -> bool:
        if self._enabled:
            return True
        if _readline is None:
            return False
        try:
            if not sys.stdin.isatty():
                return False
        except (AttributeError, ValueError):
            return False
        try:
            readline = _readline
            readline.set_history_length(self.max_entries)
            set_auto_history = getattr(readline, "set_auto_history", None)
            if callable(set_auto_history):
                set_auto_history(False)
            if self.path.is_file():
                try:
                    readline.read_history_file(str(self.path))
                except (OSError, ValueError, UnicodeError):
                    # A corrupt/unreadable history file must not prevent startup.
                    pass
            self._readline = readline
            self._enabled = True
            return True
        except Exception:  # noqa: BLE001 - line editing is optional
            self._readline = None
            self._enabled = False
            return False

    def add(self, line: str) -> None:
        if not self._enabled or self._readline is None or not line:
            return
        readline = self._readline
        try:
            if readline.get_current_history_length():
                last = readline.get_history_item(readline.get_current_history_length())
                if last == line:
                    return
            readline.add_history(line)
        except Exception:  # noqa: BLE001 - history must not break input handling
            return

    def close(self) -> None:
        readline = self._readline
        self._enabled = False
        self._readline = None
        if readline is None:
            return
        try:
            if readline.get_current_history_length():
                self.path.parent.mkdir(parents=True, exist_ok=True)
                readline.write_history_file(str(self.path))
                try:
                    self.path.chmod(0o600)
                except OSError:
                    pass
        except (OSError, ValueError, UnicodeError):
            pass
