"""Application settings and transform rule configuration."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

APP_NAME = "ManualSQLi"
SETTINGS_VERSION = 1


class SettingsError(RuntimeError):
    """Raised when the settings file cannot be read or validated."""


class TransformConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    enabled: bool = True
    params: dict[str, Any] = Field(default_factory=dict)


def get_data_dir() -> Path:
    override = os.environ.get("MANUALSQLI_HOME")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".manualsqi"


def get_settings_path() -> Path:
    override = os.environ.get("MANUALSQLI_CONFIG")
    if override:
        return Path(override).expanduser()
    return get_data_dir() / "settings.json"


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = SETTINGS_VERSION

    timeout: float = Field(default=20.0, gt=0)
    verify_tls: bool = True
    follow_redirects: bool = False
    proxy: str | None = None
    max_response_bytes: int = Field(default=2_000_000, gt=0)
    max_display_chars: int = Field(default=120_000, gt=0)

    # Default: history records are redacted. Set to true only when you accept
    # that Cookie / Authorization values are written to the local SQLite file.
    store_sensitive_history: bool = False

    # Optional overrides. Empty means "<data-dir>/history.db" and
    # "<data-dir>/transforms".
    history_db: str = ""
    custom_rules_dir: str = ""

    rules: list[TransformConfig] = Field(default_factory=list)

    def history_path(self) -> Path:
        if self.history_db:
            return Path(self.history_db).expanduser()
        return get_data_dir() / "history.db"

    def custom_rules_path(self) -> Path:
        if self.custom_rules_dir:
            return Path(self.custom_rules_dir).expanduser()
        return get_data_dir() / "transforms"

    def display_limit(self) -> int:
        return max(1_000, self.max_display_chars)


def load_settings(path: Path | None = None) -> Settings:
    settings_path = path or get_settings_path()
    if not settings_path.exists():
        return Settings()
    try:
        raw = json.loads(settings_path.read_text(encoding="utf-8"))
        return Settings.model_validate(raw)
    except (OSError, json.JSONDecodeError, ValidationError) as exc:
        raise SettingsError(f"无法读取设置文件 {settings_path}: {exc}") from exc


def save_settings(settings: Settings, path: Path | None = None) -> Path:
    settings_path = path or get_settings_path()
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    payload = settings.model_dump(mode="json")
    tmp = settings_path.with_name(settings_path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, settings_path)
    return settings_path


def parse_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "y", "on"}:
        return True
    if normalized in {"0", "false", "no", "n", "off"}:
        return False
    raise ValueError(f"无法将 {value!r} 解析为布尔值（true/false）")


def apply_setting(settings: Settings, key: str, raw_value: str) -> str:
    """Update one scalar setting and return its normalized representation."""

    fields = Settings.model_fields
    if key not in fields:
        raise ValueError(f"未知设置项: {key}")
    if key in {"version", "rules"}:
        raise ValueError(f"设置项 {key} 不能通过该命令修改")

    value: Any = raw_value
    if key == "proxy":
        stripped = raw_value.strip()
        value = None if stripped.lower() in {"", "null", "none", "~"} else stripped
    else:
        annotation = fields[key].annotation
        if annotation is bool:
            value = parse_bool(raw_value)
        elif annotation is int:
            value = int(raw_value)
        elif annotation is float:
            value = float(raw_value)
        else:
            value = raw_value

    try:
        new_settings = Settings.model_validate(
            {**settings.model_dump(), key: value}
        )
    except ValidationError as exc:
        raise ValueError(f"设置项 {key} 的值无效: {exc}") from exc

    setattr(settings, key, getattr(new_settings, key))
    return "null" if value is None else str(value).lower() if isinstance(value, bool) else str(value)
