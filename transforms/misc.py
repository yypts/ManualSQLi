"""String replacement and hexadecimal conversion rules."""

from __future__ import annotations

import re

from .base import TransformError, TransformRule


class ReplaceRule(TransformRule):
    name = "replace"
    label = "指定字符串替换"
    description = "按字面量或正则表达式替换 Payload 中的指定字符串。"
    defaults = {"regex": False, "count": 0}
    params_help = {
        "old": "要查找的原字符串或正则表达式（必填）",
        "new": "替换后的字符串（必填，可为空）",
        "regex": "true 表示把 old 当作正则表达式",
        "count": "最多替换次数；0 表示全部",
    }
    required_params = ("old", "new")

    def apply(self, payload: str, **params: object) -> str:
        old = params.get("old")
        new = params.get("new")
        if not isinstance(old, str) or not isinstance(new, str):
            raise TransformError("replace 规则的 old 和 new 必须是字符串")
        if old == "":
            raise TransformError("replace 规则的 old 不能为空")

        regex = params.get("regex", False)
        if not isinstance(regex, bool):
            raise TransformError("replace 规则的 regex 必须是布尔值")
        try:
            count = int(params.get("count", 0))
        except (TypeError, ValueError) as exc:
            raise TransformError("replace 规则的 count 必须是整数") from exc
        if count < 0:
            raise TransformError("replace 规则的 count 不能为负数")

        if regex:
            return re.sub(old, new, payload, count=count)
        if count == 0:
            return payload.replace(old, new)
        return payload.replace(old, new, count)


class HexRule(TransformRule):
    name = "hex"
    label = "十六进制转换"
    description = (
        "把指定子串或整个 Payload 转换为 MySQL 十六进制字面量（0x...）"
        "或 CHAR(...) 形式。提供 target 时只转换该子串，可安全用于表达式的一部分。"
    )
    defaults = {"mode": "literal", "target": ""}
    params_help = {
        "mode": "literal -> 0x...；char -> CHAR(字节列表)",
        "target": "只转换这个子串；留空表示转换整个 Payload",
    }

    def apply(self, payload: str, **params: object) -> str:
        mode = str(params.get("mode", "literal")).lower()
        target = params.get("target", "")
        if not isinstance(target, str):
            raise TransformError("hex 规则的 target 必须是字符串")
        if mode not in {"literal", "char"}:
            raise TransformError("hex 规则的 mode 只能是 literal 或 char")
        if target and target not in payload:
            raise TransformError(
                f"hex 规则未找到 target 指定的子串: {target!r}"
            )

        def convert(text: str) -> str:
            raw = text.encode("utf-8")
            if mode == "literal":
                return "0x" + raw.hex()
            return "CHAR(" + ",".join(str(byte) for byte in raw) + ")"

        if target:
            return payload.replace(target, convert(target))
        return convert(payload)
