"""Built-in transform plugins and their registration."""

from __future__ import annotations

from .base import (
    FunctionRule,
    RuleRegistry,
    TransformError,
    TransformRule,
    TransformSpec,
    TransformStep,
)
from .case import CaseRule
from .comments import KeywordCommentRule, SpaceReplacementRule
from .encoding import UrlCharsRule, UrlDoubleRule, UrlFullRule
from .misc import HexRule, ReplaceRule


def build_builtin_registry() -> RuleRegistry:
    registry = RuleRegistry()
    for rule in (
        SpaceReplacementRule(),
        CaseRule(),
        UrlCharsRule(),
        UrlFullRule(),
        UrlDoubleRule(),
        KeywordCommentRule(),
        ReplaceRule(),
        HexRule(),
    ):
        registry.register(rule)
    return registry


__all__ = [
    "FunctionRule",
    "RuleRegistry",
    "TransformError",
    "TransformRule",
    "TransformSpec",
    "TransformStep",
    "build_builtin_registry",
]
