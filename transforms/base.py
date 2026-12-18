"""Transform rule primitives and registry.

Rules are deliberately independent from HTTP transport encoding and from the
request builder.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, ClassVar


class TransformError(ValueError):
    """A rule could not be resolved or failed while transforming a payload."""


@dataclass(frozen=True)
class TransformSpec:
    name: str
    label: str
    description: str
    defaults: dict[str, Any]
    params_help: dict[str, str]
    required_params: tuple[str, ...]
    custom: bool = False


@dataclass(frozen=True)
class TransformStep:
    rule: str
    label: str
    params: dict[str, Any]
    before: str
    after: str


class TransformRule(ABC):
    """Base class for one payload transform.

    ``defaults`` contains optional parameters. Parameters that must explicitly
    be supplied by the user belong in ``required_params``. Unknown parameters
    are rejected for built-in rules; custom Python functions opt out via
    ``strict_params = False``.
    """

    name: ClassVar[str] = ""
    label: ClassVar[str] = ""
    description: ClassVar[str] = ""
    defaults: ClassVar[dict[str, Any]] = {}
    params_help: ClassVar[dict[str, str]] = {}
    required_params: ClassVar[tuple[str, ...]] = ()
    strict_params: ClassVar[bool] = True
    is_custom: ClassVar[bool] = False

    def spec(self) -> TransformSpec:
        return TransformSpec(
            name=self.name,
            label=self.label,
            description=self.description,
            defaults=dict(self.defaults),
            params_help=dict(self.params_help),
            required_params=self.required_params,
            custom=self.is_custom,
        )

    def resolve_params(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        supplied = dict(params or {})
        if not isinstance(supplied, dict):
            raise TransformError(f"规则 {self.name} 的参数必须是对象")
        if self.strict_params:
            allowed = (
                set(self.defaults) | set(self.params_help) | set(self.required_params)
            )
            unknown = sorted(set(supplied) - allowed)
            if unknown:
                raise TransformError(
                    f"规则 {self.name} 不支持参数: {', '.join(unknown)}"
                )
        effective = {**self.defaults, **supplied}
        missing = [name for name in self.required_params if name not in effective]
        if missing:
            raise TransformError(
                f"规则 {self.name} 缺少参数: {', '.join(missing)}"
            )
        return effective

    def run(self, payload: str, params: dict[str, Any] | None = None) -> tuple[str, dict[str, Any]]:
        effective = self.resolve_params(params)
        try:
            result = self.apply(payload, **effective)
        except TransformError:
            raise
        except Exception as exc:  # noqa: BLE001 - surfaced to the user as a rule error
            raise TransformError(f"规则 {self.name} 执行失败: {exc}") from exc
        if not isinstance(result, str):
            raise TransformError(
                f"规则 {self.name} 必须返回 str，实际返回 {type(result).__name__}"
            )
        return result, effective

    @abstractmethod
    def apply(self, payload: str, **params: Any) -> str:
        """Return the transformed string. The input must not be mutated."""


class FunctionRule(TransformRule):
    """A custom rule backed by ``transform(payload, **kwargs) -> str``."""

    strict_params = False
    is_custom = True

    def __init__(
        self,
        name: str,
        function: Callable[..., str],
        *,
        label: str | None = None,
        description: str = "",
        defaults: dict[str, Any] | None = None,
        params_help: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.function = function
        self.label = label or name
        self.description = description or "自定义 Python 转换函数"
        self.defaults = dict(defaults or {})
        self.params_help = dict(params_help or {})
        self.required_params = ()

    def apply(self, payload: str, **params: Any) -> str:
        return self.function(payload, **params)


class RuleRegistry:
    """Name -> rule registry. Rule names are case-insensitive."""

    def __init__(self) -> None:
        self._rules: dict[str, TransformRule] = {}

    def register(self, rule: TransformRule, *, replace: bool = False) -> None:
        name = rule.name.strip().lower()
        if not name:
            raise TransformError("转换规则必须声明非空的 name")
        if name in self._rules and not replace:
            raise TransformError(f"转换规则重名: {name}")
        self._rules[name] = rule

    def get(self, name: str) -> TransformRule | None:
        return self._rules.get(name.strip().lower())

    def require(self, name: str) -> TransformRule:
        rule = self.get(name)
        if rule is None:
            known = ", ".join(sorted(self._rules)) or "(无)"
            raise TransformError(f"未知转换规则 {name!r}；可用规则: {known}")
        return rule

    def remove_custom(self) -> None:
        for name, rule in list(self._rules.items()):
            if rule.is_custom:
                del self._rules[name]

    def names(self) -> list[str]:
        return sorted(self._rules)

    def custom_names(self) -> list[str]:
        return sorted(name for name, rule in self._rules.items() if rule.is_custom)

    def specs(self) -> list[TransformSpec]:
        return [self._rules[name].spec() for name in self.names()]

    def count(self) -> int:
        return len(self._rules)

    def load_custom(self, directory: Any) -> Any:
        # Imported lazily because custom.py imports FunctionRule from this file.
        from .custom import load_custom_plugins

        return load_custom_plugins(self, directory)
