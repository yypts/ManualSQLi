from __future__ import annotations

from typer.testing import CliRunner

from config.settings import load_settings, save_settings, Settings
from main import app


def _invoke_repl(tmp_path, monkeypatch, input_text: str, *, url: str = "https://example.com/search?id=1"):
    monkeypatch.setenv("MANUALSQLI_HOME", str(tmp_path))
    monkeypatch.delenv("MANUALSQLI_CONFIG", raising=False)
    # Keep the test independent from the developer's real settings file.
    save_settings(Settings())
    runner = CliRunner()
    return runner.invoke(
        app,
        [
            "repl",
            "--url",
            url,
            "--authorized",
        ],
        input=input_text,
        catch_exceptions=False,
    )


def test_rule_params_update_keeps_required_values(tmp_path, monkeypatch):
    result = _invoke_repl(
        tmp_path,
        monkeypatch,
        ":rule add replace old=AND new=OR\n:rule params 1 count=1\n:quit\n",
    )
    assert result.exit_code == 0, result.output
    settings = load_settings(tmp_path / "settings.json")
    assert len(settings.rules) == 1
    assert settings.rules[0].name == "replace"
    assert settings.rules[0].params == {
        "old": "AND",
        "new": "OR",
        "regex": False,
        "count": 1,
    }


def test_rule_add_move_toggle_and_params(tmp_path, monkeypatch):
    result = _invoke_repl(
        tmp_path,
        monkeypatch,
        ":rule add space\n"
        ":rule add case mode=lower\n"
        ":rule move 2 1\n"
        ":rule off 1\n"
        ":rule params 2 replacement=--\n"
        ":rule params 1 mode=upper\n"
        ":quit\n",
    )
    assert result.exit_code == 0, result.output
    settings = load_settings(tmp_path / "settings.json")
    assert [rule.name for rule in settings.rules] == ["case", "space"]
    assert settings.rules[0].enabled is False
    assert settings.rules[0].params == {"mode": "upper"}
    assert settings.rules[1].enabled is True
    assert settings.rules[1].params == {"replacement": "--"}


def test_inject_switches_parameter_without_rebuilding_template(tmp_path, monkeypatch):
    result = _invoke_repl(
        tmp_path,
        monkeypatch,
        ":inject q\n"
        "1' OR 1=1#\n"
        "n\n"
        ":quit\n",
        url="https://example.com/search?id=1&q=2",
    )
    assert result.exit_code == 0, result.output
    assert "已切换注入参数: q" in result.output
    assert "q=1%27%20OR%201%3D1%23" in result.output
    assert "注入位置: url_param  参数/路径: q" in result.output
