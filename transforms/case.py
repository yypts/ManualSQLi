"""Case conversion rules."""

from __future__ import annotations

from .base import TransformError, TransformRule


class CaseRule(TransformRule):
    name = "case"
    label = "大小写转换"
    description = "把 Payload 转为大写或小写，常用于关键字大小写混淆。"
    defaults = {"mode": "upper"}
    params_help = {"mode": "upper 或 lower"}
    required_params = ()

    def apply(self, payload: str, **params: object) -> str:
        mode = str(params.get("mode", "upper")).lower()
        if mode == "upper":
            return payload.upper()
        if mode == "lower":
            return payload.lower()
        raise TransformError("case 规则的 mode 只能是 upper 或 lower")
