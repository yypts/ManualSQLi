"""Discovery and creation of user transform plugins.

A plugin is a ``*.py`` file in the custom rules directory containing:

    def transform(payload: str, **kwargs) -> str:
        return payload

Optional module attributes: ``DESCRIPTION`` (str) and ``DEFAULTS`` (dict).
The rule name is ``custom_<file-stem>``.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

from .base import FunctionRule, RuleRegistry

PLUGIN_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
PLUGIN_SCAFFOLD = '''"""ManualSQLi custom transform plugin.

The file stem becomes the rule name: {stem}.py -> custom_{stem}.
Edit transform() and then use ":rule add custom_{stem}" in the REPL.
"""

DESCRIPTION = "Describe what this rule does."
DEFAULTS: dict = {{}}


def transform(payload: str, **kwargs) -> str:
    # Example: return payload.replace(" ", "/**/")
    return payload
'''

SCAFFOLD = PLUGIN_SCAFFOLD


@dataclass
class CustomLoadReport:
    loaded: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    directory: str = ""


def _load_module(path: Path) -> ModuleType:
    module_name = f"manualsqi_custom_{path.stem}_{abs(hash(str(path))) % 10_000_000}"
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载插件: {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_custom_plugins(registry: RuleRegistry, directory: str | Path) -> CustomLoadReport:
    """(Re)load all custom plugins. Existing custom rules are replaced."""

    directory = Path(directory).expanduser()
    report = CustomLoadReport(directory=str(directory))
    registry.remove_custom()
    if not directory.exists():
        return report
    if not directory.is_dir():
        report.errors.append(f"{directory} 不是目录")
        return report

    sys.path.insert(0, str(directory))
    try:
        for path in sorted(directory.glob("*.py")):
            if path.name.startswith("_"):
                continue
            try:
                module = _load_module(path)
                function = getattr(module, "transform", None)
                if not callable(function):
                    raise AttributeError(
                        "插件必须定义可调用的 transform(payload, **kwargs) 函数"
                    )
                defaults = getattr(module, "DEFAULTS", {})
                if not isinstance(defaults, dict):
                    raise TypeError("DEFAULTS 必须是字典")
                description = (
                    getattr(module, "DESCRIPTION", "")
                    or (module.__doc__ or "").strip()
                    or "自定义 Python 转换函数"
                )
                name = f"custom_{path.stem.lower()}"
                registry.register(
                    FunctionRule(
                        name,
                        function,
                        label=f"自定义: {path.stem}",
                        description=str(description),
                        defaults=defaults,
                    ),
                    replace=True,
                )
                report.loaded.append(name)
            except Exception as exc:  # noqa: BLE001 - one bad plugin must not hide others
                report.errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
    finally:
        try:
            sys.path.remove(str(directory))
        except ValueError:
            pass
    return report


def create_plugin_scaffold(directory: str | Path, name: str) -> Path:
    """Create a new custom rule file and return its path. Refuses to overwrite."""

    if not PLUGIN_NAME_RE.match(name):
        raise ValueError(
            "自定义规则名只能包含字母、数字和下划线，并且不能以数字开头"
        )
    target_dir = Path(directory).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{name}.py"
    if path.exists():
        raise FileExistsError(f"文件已存在: {path}")
    path.write_text(
        PLUGIN_SCAFFOLD.format(stem=name), encoding="utf-8"
    )
    return path
