from __future__ import annotations

import pytest

from config.settings import TransformConfig
from core.transform import run_pipeline
from transforms import build_builtin_registry
from transforms.base import FunctionRule
from transforms.custom import (
    create_plugin_scaffold,
    load_custom_plugins,
)


def _write_plugin(directory, name, body):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.py"
    path.write_text(body, encoding="utf-8")
    return path


def test_custom_plugin_is_discovered_and_composable(registry, tmp_path):
    directory = tmp_path / "rules"
    _write_plugin(
        directory,
        "add_suffix",
        "DEFAULTS = {'suffix': '!'}\n"
        "def transform(payload: str, **kwargs) -> str:\n"
        "    return payload + kwargs.get('suffix', '')\n",
    )
    report = load_custom_plugins(registry, directory)
    assert report.loaded == ["custom_add_suffix"]
    assert report.errors == []
    rule = registry.require("custom_add_suffix")
    assert isinstance(rule, FunctionRule)
    assert "custom" == registry.get("CUSTOM_ADD_SUFFIX").name.split("_")[0]

    trace = run_pipeline(
        "1' OR 1=1#",
        [TransformConfig(name="space"), TransformConfig(name="custom_add_suffix")],
        registry,
    )
    assert trace.final == "1'/**/OR/**/1=1#!"
    assert trace.steps[-1].params == {"suffix": "!"}


def test_custom_plugin_params_can_be_overridden(registry, tmp_path):
    directory = tmp_path / "rules"
    _write_plugin(
        directory,
        "wrap",
        "DEFAULTS = {'left': '[', 'right': ']'}\n"
        "def transform(payload: str, left='[', right=']') -> str:\n"
        "    return left + payload + right\n",
    )
    load_custom_plugins(registry, directory)
    trace = run_pipeline(
        "x",
        [
            TransformConfig(
                name="custom_wrap",
                params={"left": "(", "right": ")"},
            )
        ],
        registry,
    )
    assert trace.final == "(x)"


def test_custom_plugin_error_is_reported_without_hiding_others(registry, tmp_path):
    directory = tmp_path / "rules"
    _write_plugin(
        directory,
        "good",
        "def transform(payload: str, **kwargs) -> str:\n    return payload.upper()\n",
    )
    _write_plugin(
        directory,
        "bad",
        "def transform(payload: str, **kwargs) -> str:\n    return payload.nonexistent\n",
    )
    _write_plugin(
        directory,
        "no_transform",
        "x = 1\n",
    )
    report = load_custom_plugins(registry, directory)
    assert "custom_good" in report.loaded
    assert "custom_bad" in report.loaded
    assert len(report.errors) == 1
    assert any("no_transform.py" in error for error in report.errors)
    assert any("transform" in error for error in report.errors)
    rule = registry.require("custom_good")
    assert rule.run("a")[0] == "A"
    with pytest.raises(Exception, match="nonexistent"):
        registry.require("custom_bad").run("x")


def test_reloading_clears_removed_custom_rules(registry, tmp_path):
    directory = tmp_path / "rules"
    path = _write_plugin(
        directory,
        "temporary",
        "def transform(payload: str, **kwargs) -> str:\n    return payload\n",
    )
    load_custom_plugins(registry, directory)
    assert registry.get("custom_temporary") is not None
    path.unlink()
    report = load_custom_plugins(registry, directory)
    assert report.loaded == []
    assert registry.get("custom_temporary") is None


def test_load_missing_directory_is_empty(registry, tmp_path):
    report = load_custom_plugins(registry, tmp_path / "does-not-exist")
    assert report.loaded == []
    assert report.errors == []


def test_non_string_return_is_rejected(registry, tmp_path):
    directory = tmp_path / "rules"
    _write_plugin(
        directory,
        "number",
        "def transform(payload: str, **kwargs):\n    return 123\n",
    )
    load_custom_plugins(registry, directory)
    with pytest.raises(Exception, match="必须返回 str"):
        registry.require("custom_number").run("x")


def test_scaffold_creates_valid_loadable_plugin(registry, tmp_path):
    path = create_plugin_scaffold(tmp_path / "rules", "my_rule")
    assert path.name == "my_rule.py"
    assert "def transform(payload: str, **kwargs) -> str:" in path.read_text(
        encoding="utf-8"
    )
    report = load_custom_plugins(registry, tmp_path / "rules")
    assert report.loaded == ["custom_my_rule"]
    assert "def transform" in path.read_text(encoding="utf-8")


def test_scaffold_refuses_bad_names_and_overwrite(tmp_path):
    directory = tmp_path / "rules"
    for name in ("1bad", "bad-name", "", "bad name"):
        try:
            create_plugin_scaffold(directory, name)
        except ValueError:
            pass
        else:  # pragma: no cover
            raise AssertionError(f"bad name accepted: {name!r}")

    create_plugin_scaffold(directory, "good")
    try:
        create_plugin_scaffold(directory, "good")
    except FileExistsError:
        pass
    else:  # pragma: no cover
        raise AssertionError("existing file was overwritten")


def test_builtin_registry_is_independent():
    first = build_builtin_registry()
    second = build_builtin_registry()
    assert "custom_x" not in first.names()
    assert first.names() == second.names()
