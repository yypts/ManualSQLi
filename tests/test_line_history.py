from __future__ import annotations

import stat

import ui.line_history as line_history
from prompt_toolkit.history import FileHistory, InMemoryHistory
from ui.line_history import PayloadPrompt, migrate_legacy_history, prepare_history_file


class FakePromptSession:
    def __init__(self, **kwargs) -> None:
        self.kwargs = kwargs
        self.messages: list[object] = []
        self.next_value = "returned line"

    def prompt(self, message: object) -> str:
        self.messages.append(message)
        return self.next_value


def test_prepare_history_file_creates_private_file(tmp_path):
    path = tmp_path / "nested" / "repl_history"
    prepare_history_file(path)
    assert path.is_file()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    # Calling it again is harmless and keeps the permissions.
    path.write_text("keep\n", encoding="utf-8")
    path.chmod(0o644)
    prepare_history_file(path)
    assert path.read_text(encoding="utf-8") == "keep\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_legacy_readline_history_is_migrated_to_file_history(tmp_path):
    path = tmp_path / "repl_history"
    path.write_text(
        "1' OR 1=1#\n:rule add space\n\na payload with spaces\n",
        encoding="utf-8",
    )
    assert migrate_legacy_history(path) is True
    data = path.read_bytes()
    assert data.startswith(b"\n# ")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    loaded = list(FileHistory(str(path)).load_history_strings())
    assert loaded == ["a payload with spaces", ":rule add space", "1' OR 1=1#"]

    # Already converted; a second call must not wrap the new format again.
    before = path.read_bytes()
    assert migrate_legacy_history(path) is False
    assert path.read_bytes() == before


def test_prompt_toolkit_history_format_is_not_migrated(tmp_path):
    path = tmp_path / "repl_history"
    path.write_text("", encoding="utf-8")
    writer = FileHistory(str(path))
    writer.store_string("first line")
    writer.store_string("second line")
    before = path.read_bytes()
    assert before.startswith(b"\n# ")

    assert migrate_legacy_history(path) is False
    assert path.read_bytes() == before
    assert list(FileHistory(str(path)).load_history_strings()) == [
        "second line",
        "first line",
    ]


def test_interactive_prompt_uses_prompt_session_and_persistent_history(
    tmp_path, monkeypatch
):
    path = tmp_path / "repl_history"
    path.write_text("old payload\n", encoding="utf-8")
    monkeypatch.setattr(line_history, "_terminal_is_interactive", lambda: True)
    monkeypatch.setattr(line_history, "PromptSession", FakePromptSession)
    monkeypatch.setattr(line_history.console, "print", lambda *a, **k: None)

    prompt = PayloadPrompt(path)
    assert prompt.interactive is True
    assert prompt.persistent_history is True
    session = prompt._session
    assert isinstance(session, FakePromptSession)
    assert isinstance(session.kwargs["history"], FileHistory)
    assert "placeholder" in session.kwargs

    assert prompt.read() == "returned line"
    assert len(session.messages) == 1
    # The legacy file was migrated before FileHistory was constructed.
    assert list(session.kwargs["history"].load_history_strings()) == ["old payload"]


def test_non_interactive_stdin_falls_back_without_creating_history_file(
    tmp_path, monkeypatch
):
    path = tmp_path / "repl_history"
    monkeypatch.setattr(line_history, "_terminal_is_interactive", lambda: False)
    monkeypatch.setattr(
        line_history.console, "input", lambda prompt: "fallback payload"
    )

    prompt = PayloadPrompt(path)
    assert prompt.interactive is False
    assert prompt.persistent_history is False
    assert prompt.read() == "fallback payload"
    assert not path.exists()


def test_unusable_history_path_still_offers_interactive_editing(
    tmp_path, monkeypatch
):
    path = tmp_path / "repl_history"
    path.mkdir()
    monkeypatch.setattr(line_history, "_terminal_is_interactive", lambda: True)
    monkeypatch.setattr(line_history, "PromptSession", FakePromptSession)
    monkeypatch.setattr(line_history.console, "print", lambda *a, **k: None)

    prompt = PayloadPrompt(path)
    assert prompt.interactive is True
    assert prompt.persistent_history is False
    assert isinstance(prompt._session, FakePromptSession)
    assert isinstance(prompt._session.kwargs["history"], InMemoryHistory)


def test_missing_prompt_toolkit_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(line_history, "_terminal_is_interactive", lambda: True)
    monkeypatch.setattr(line_history, "PromptSession", None)
    monkeypatch.setattr(
        line_history.console, "input", lambda prompt: "plain input"
    )

    prompt = PayloadPrompt(tmp_path / "repl_history")
    assert prompt.interactive is False
    assert prompt.read() == "plain input"
