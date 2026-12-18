"""Payload-level URL encoding rules.

These rules are *not* HTTP transport encoding. They intentionally produce
percent-escaped text as part of the SQL Payload. The request layer separately
ensures that the payload is carried safely by the request format.
"""

from __future__ import annotations

from .base import TransformRule


def _percent_encode_all(value: str) -> str:
    """Percent-encode every UTF-8 byte, including letters and digits."""

    return "".join(f"%{byte:02X}" for byte in value.encode("utf-8"))

DEFAULT_URL_CHARS = "'\"();,=<>#&+ "


class UrlCharsRule(TransformRule):
    name = "url_chars"
    label = "字符 URL 编码"
    description = "只对指定字符进行百分号 URL 编码，其余字符保持原样。"
    defaults = {"chars": DEFAULT_URL_CHARS}
    params_help = {"chars": "需要编码的字符集合，默认包含引号、空格、括号、注释符等"}

    def apply(self, payload: str, **params: object) -> str:
        chars = str(params.get("chars", DEFAULT_URL_CHARS))
        wanted = set(chars)
        return "".join(_percent_encode_all(ch) if ch in wanted else ch for ch in payload)


class UrlFullRule(TransformRule):
    name = "url_full"
    label = "全字符 URL 编码"
    description = "把 Payload 中的每一个字符都编码成 %XX（包括字母和数字）。"
    defaults: dict[str, str] = {}
    params_help: dict[str, str] = {}

    def apply(self, payload: str, **params: object) -> str:
        return _percent_encode_all(payload)


class UrlDoubleRule(TransformRule):
    name = "url_double"
    label = "双重 URL 编码"
    description = "先对全部字符做 URL 编码，再对结果做第二次 URL 编码。"
    defaults: dict[str, str] = {}
    params_help: dict[str, str] = {}

    def apply(self, payload: str, **params: object) -> str:
        once = _percent_encode_all(payload)
        return _percent_encode_all(once)
