"""Payload transform pipeline. No HTTP concepts live here."""

from __future__ import annotations

from config.settings import TransformConfig
from transforms.base import RuleRegistry, TransformError, TransformStep

from .payload import PayloadTrace


def run_pipeline(
    original_payload: str,
    rules: list[TransformConfig],
    registry: RuleRegistry,
) -> PayloadTrace:
    """Apply enabled rules in the exact order supplied.

    Disabled rules are skipped. The original string is retained in the returned
    trace even when every rule changes the payload.
    """

    if not isinstance(original_payload, str):
        raise TransformError("原始 Payload 必须是字符串")

    current = original_payload
    steps: list[TransformStep] = []

    for position, config in enumerate(rules, start=1):
        if not config.enabled:
            continue
        try:
            rule = registry.require(config.name)
        except TransformError as exc:
            raise TransformError(f"第 {position} 条规则: {exc}") from exc
        try:
            after, effective_params = rule.run(current, config.params)
        except TransformError as exc:
            raise TransformError(
                f"第 {position} 条规则 {config.name} 执行失败: {exc}"
            ) from exc
        steps.append(
            TransformStep(
                rule=rule.name,
                label=rule.label,
                params=effective_params,
                before=current,
                after=after,
            )
        )
        current = after

    return PayloadTrace(
        original=original_payload,
        steps=tuple(steps),
        final=current,
    )
