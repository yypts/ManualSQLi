from __future__ import annotations

import stat
from pathlib import Path

import ui.line_history as line_history
from ui.line_history import PayloadPromptHistory


class FakeStdin:
    def __init__(self, tty: bool) -> None:
        self.tty = tty

    def isatty(self) -> bool:
        return self.tty


class FakeReadline:
    def __init__(self) -> None:
        self.entries: list[str] = []
        self.length_limit: int | None = None
        self.auto_history: list[bool] = []
        self.read_path: str | None = None
        self.write_path: str | None = None
        self.read_error = False

    def set_history_length(self, length: int) -> None:
        self.length_limit = length

    def set_auto_history(self, enabled: bool) -> None:
        self.auto_history.append(enabled)

    def read_history_file(self, path: str) -> None:
        self.read_path = path
        if self.read_error:
            raise OSError("simulated unreadable history")
        data = Path(path).read_text(encoding="utf-8")
        self.entries.extend(data.splitlines())

    def get_current_history_length(self) -> int:
        return len(self.entries)

    def get_history_item(self, index: int) -> str:
        return self.entries[index - 1]

    def add_history(self, line: str) -> None:
        self.entries.append(line)

    def write_history_file(self, path: str) -> None:
        self.write_path = path
        Path(path).write_text("\n".join(self.entries) + "\n", encoding="utf-8")


def _configure(monkeypatch, fake_readline, tty=True):
    monkeypatch.setattr(line_history, "_readline", fake_readline)
    monkeypatch.setattr(line_history.sys, "stdin", FakeStdin(tty))


def test_history_loads_adds_deduplicates_and_persists_on_close(tmp_path, monkeypatch):
    path = tmp_path / "repl_history"
    path.write_text("old payload\n", encoding="utf-8")
    fake = FakeReadline()
    _configure(monkeypatch, fake)

    history = PayloadPromptHistory(path, max_entries=25)
    assert history.enable() is True
    assert history.enabled is True
    assert fake.length_limit == 25
    assert fake.auto_history == [False]
    assert fake.read_path == str(path)
    assert fake.entries == ["old payload"]

    history.add("new payload")
    history.add("new payload")  # consecutive duplicate is ignored
    history.add("")
    assert fake.entries == ["old payload", "new payload"]

    history.close()
    assert history.enabled is False
    assert fake.write_path == str(path)
    assert path.read_text(encoding="utf-8").splitlines() == [
        "old payload",
        "new payload",
    ]
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_history_is_disabled_for_non_interactive_stdin(tmp_path, monkeypatch):
    path = tmp_path / "repl_history"
    fake = FakeReadline()
    _configure(monkeypatch, fake, tty=False)
    history = PayloadPromptHistory(path)

    assert history.enable() is False
    history.add("not recorded")
    history.close()

    assert fake.entries == []
    assert fake.write_path is None
    assert not path.exists()


def test_history_is_disabled_when_readline_is_unavailable(tmp_path, monkeypatch):
    path = tmp_path / "repl_history"
    _configure(monkeypatch, None, tty=True)
    history = PayloadPromptHistory(path)

    assert history.enable() is False
    history.add("not recorded")
    history.close()
    assert not path.exists()


def test_enable_tolerates_unreadable_history_file(tmp_path, monkeypatch):
    path = tmp_path / "repl_history"
    path.write_text("old payload\n", encoding="utf-8")
    fake = FakeReadline()
    fake.read_error = True
    _configure(monkeypatch, fake, tty=True)
    history = PayloadPromptHistory(path)

    assert history.enable() is True
    assert history.enabled is True
    assert fake.read_path == str(path)
    history.close()
