"""Immutable payload trace.

The original Payload is stored explicitly and is never overwritten. Every
transform step keeps both sides of its own transformation for display/debugging.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from transforms.base import TransformStep


@dataclass(frozen=True)
class PayloadTrace:
    original: str
    steps: tuple[TransformStep, ...] = ()
    final: str = ""

    @property
    def applied_rules(self) -> list[str]:
        return [step.rule for step in self.steps]

    @property
    def changed(self) -> bool:
        return self.original != self.final

    def to_dict(self) -> dict[str, Any]:
        return {
            "original": self.original,
            "final": self.final,
            "steps": [
                {
                    "rule": step.rule,
                    "label": step.label,
                    "params": step.params,
                    "before": step.before,
                    "after": step.after,
                }
                for step in self.steps
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PayloadTrace":
        steps = tuple(
            TransformStep(
                rule=str(step.get("rule", "")),
                label=str(step.get("label", "")),
                params=dict(step.get("params") or {}),
                before=str(step.get("before", "")),
                after=str(step.get("after", "")),
            )
            for step in data.get("steps", [])
        )
        original = str(data.get("original", ""))
        return cls(
            original=original,
            steps=steps,
            final=str(data.get("final", original)),
        )
