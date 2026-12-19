"""prompt_toolkit-backed line editing and persistent input history."""

from __future__ import annotations

import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .console import console

try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.history import FileHistory, InMemoryHistory
except ImportError:  # pragma: no cover - prompt_toolkit is a declared dependency
    PromptSession = None  # type: ignore[assignment]
    FormattedText = None  # type: ignore[assignment]
    FileHistory = None  # type: ignore[assignment]
    InMemoryHistory = None  # type: ignore[assignment]

FALLBACK_PROMPT = "\n[bold cyan]payload ❯ [/bold cyan]"
_MAX_MIGRATED_ENTRIES = 1_000


def _terminal_is_interactive() -> bool:
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def prepare_history_file(path: Path) -> None:
    """Create an empty history file with mode 0600 when needed."""

    if path.exists() and not path.is_file():
        raise OSError(f"输入历史路径不是普通文件: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        descriptor = os.open(
            os.fspath(path), os.O_WRONLY | os.O_CREAT, 0o600
        )
        os.close(descriptor)
    os.chmod(path, 0o600)


def migrate_legacy_history(path: Path) -> bool:
    """Convert a previous readline-format history file to FileHistory format.

    The previous implementation wrote one submitted line per row. The new
    prompt_toolkit FileHistory format uses metadata/``+``-prefixed rows. Files
    already in the new format start with a blank line followed by a timestamp
    comment. Returns True when a migration was performed.
    """

    if not path.is_file():
        return False
    try:
        data = path.read_bytes()
    except OSError:
        raise
    if not data:
        return False
    # PromptSession/FileHistory writes "\n# <timestamp>\n+<entry>\n".
    if data.startswith(b"\n# "):
        return False
    text = data.decode("utf-8", errors="replace")
    entries = [line for line in text.splitlines() if line]
    entries = entries[-_MAX_MIGRATED_ENTRIES:]
    if not entries:
        return False

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    content = "".join(
        f"\n# {timestamp}\n+{entry}\n" for entry in entries
    ).encode("utf-8")
    descriptor, temp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=os.fspath(path.parent)
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)
    return True


class PayloadPrompt:
    """Line editor for the ``payload ❯`` prompt.

    On an interactive terminal, prompt_toolkit handles cursor movement, long
    line wrapping, Unicode, deletion and history. History is persisted to
    ``history_path`` (mode 0600) and only the payload-prompt lines are added.
    Wizard answers and confirmation prompts use Rich and never enter it.

    A non-TTY invocation, or an environment where prompt_toolkit is not
    installed, falls back to the previous Rich console input.
    """

    def __init__(self, history_path: Path) -> None:
        self.history_path = history_path
        self._session: Any | None = None
        self.persistent_history = False
        if PromptSession is None or not _terminal_is_interactive():
            return

        history: Any
        try:
            prepare_history_file(history_path)
            migrate_legacy_history(history_path)
            history = FileHistory(str(history_path))
            self.persistent_history = True
        except OSError:
            # Editing still works in this session; only persistence is lost.
            history = InMemoryHistory() if InMemoryHistory is not None else None

        try:
            self._session = PromptSession(
                history=history,
                placeholder=FormattedText(
                    [
                        (
                            "ansibrightblack",
                            "输入 SQL Payload；↑↓ 历史，:help 命令",
                        )
                    ]
                ),
                complete_while_typing=False,
                enable_history_search=False,
                search_ignore_case=True,
                mouse_support=False,
                reserve_space_for_menu=0,
            )
        except Exception:  # noqa: BLE001 - fall back to plain line input
            self._session = None
            self.persistent_history = False

    @property
    def interactive(self) -> bool:
        return self._session is not None

    def read(self) -> str:
        """Read one input line; raises EOFError/KeyboardInterrupt as usual."""

        if self._session is None:
            return console.input(FALLBACK_PROMPT)
        console.print()
        return self._session.prompt(
            FormattedText([("bold ansicyan", "payload ❯ ")])
        )
