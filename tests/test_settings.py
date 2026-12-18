from __future__ import annotations

import json

import pytest

from config.settings import (
    Settings,
    SettingsError,
    TransformConfig,
    apply_setting,
    get_data_dir,
    get_settings_path,
    load_settings,
    save_settings,
)


def test_defaults_and_resolved_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("MANUALSQLI_HOME", str(tmp_path))
    monkeypatch.delenv("MANUALSQLI_CONFIG", raising=False)
    settings = Settings()
    assert settings.timeout == 20.0
    assert settings.verify_tls is True
    assert settings.store_sensitive_history is False
    assert settings.rules == []
    assert settings.history_path() == tmp_path / "history.db"
    assert settings.custom_rules_path() == tmp_path / "transforms"
    assert get_data_dir() == tmp_path
    assert get_settings_path() == tmp_path / "settings.json"


def test_explicit_path_overrides(tmp_path):
    settings = Settings(
        history_db=str(tmp_path / "custom" / "h.db"),
        custom_rules_dir=str(tmp_path / "myrules"),
    )
    assert settings.history_path() == tmp_path / "custom" / "h.db"
    assert settings.custom_rules_path() == tmp_path / "myrules"


def test_env_config_path_is_used_directly(tmp_path, monkeypatch):
    config_path = tmp_path / "custom-config.json"
    monkeypatch.setenv("MANUALSQLI_CONFIG", str(config_path))
    assert get_settings_path() == config_path


def test_settings_roundtrip_preserves_rules(tmp_path):
    settings = Settings(
        timeout=7.5,
        proxy="http://127.0.0.1:8080",
        verify_tls=False,
        follow_redirects=True,
        rules=[
            TransformConfig(name="space", enabled=True, params={"replacement": "/**/"})
        ],
    )
    path = tmp_path / "nested" / "settings.json"
    saved_path = save_settings(settings, path)
    assert saved_path == path
    loaded = load_settings(path)
    assert loaded.timeout == 7.5
    assert loaded.proxy == "http://127.0.0.1:8080"
    assert loaded.verify_tls is False
    assert loaded.follow_redirects is True
    assert loaded.rules == settings.rules
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1


def test_missing_settings_file_returns_defaults(tmp_path):
    assert load_settings(tmp_path / "missing.json") == Settings()


def test_corrupt_settings_raise_settings_error(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(SettingsError, match="无法读取设置文件"):
        load_settings(path)

    path.write_text('{"timeout": -1}', encoding="utf-8")
    with pytest.raises(SettingsError):
        load_settings(path)


def test_apply_scalar_settings(tmp_path):
    settings = Settings()
    assert apply_setting(settings, "timeout", "9.5") == "9.5"
    assert settings.timeout == 9.5
    apply_setting(settings, "verify_tls", "false")
    assert settings.verify_tls is False
    apply_setting(settings, "follow_redirects", "yes")
    assert settings.follow_redirects is True
    apply_setting(settings, "max_response_bytes", "1024")
    assert settings.max_response_bytes == 1024
    apply_setting(settings, "proxy", "http://127.0.0.1:8080")
    assert settings.proxy == "http://127.0.0.1:8080"
    apply_setting(settings, "proxy", "null")
    assert settings.proxy is None


def test_apply_setting_rejects_bad_values_and_keys():
    settings = Settings()
    with pytest.raises(ValueError, match="未知设置项"):
        apply_setting(settings, "not_a_setting", "1")
    with pytest.raises(ValueError, match="不能通过该命令"):
        apply_setting(settings, "rules", "[]")
    with pytest.raises(ValueError, match="不能通过该命令"):
        apply_setting(settings, "version", "2")
    with pytest.raises(ValueError):
        apply_setting(settings, "timeout", "fast")
    with pytest.raises(ValueError):
        apply_setting(settings, "timeout", "-1")
    with pytest.raises(ValueError):
        apply_setting(settings, "verify_tls", "maybe")
    with pytest.raises(ValueError):
        apply_setting(settings, "max_response_bytes", "0")


def test_env_home_controls_default_history_and_custom_dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("MANUALSQLI_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MANUALSQLI_CONFIG", raising=False)
    settings = Settings()
    assert settings.history_path() == tmp_path / "home" / "history.db"
    assert settings.custom_rules_path() == tmp_path / "home" / "transforms"
    assert get_settings_path() == tmp_path / "home" / "settings.json"


def test_unknown_fields_are_rejected():
    with pytest.raises(Exception):
        Settings.model_validate({"not_a_field": 1})
