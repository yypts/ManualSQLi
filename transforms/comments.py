"""Whitespace and SQL-comment obfuscation rules."""

from __future__ import annotations

import re

from .base import TransformError, TransformRule

DEFAULT_COMMENT_KEYWORDS = (
    "SELECT,UNION,FROM,WHERE,AND,OR,ORDER,BY,GROUP,HAVING,INSERT,UPDATE,"
    "DELETE,DROP,INTO,LIMIT,OFFSET,SLEEP,BENCHMARK"
)


class SpaceReplacementRule(TransformRule):
    name = "space"
    label = "空格替换"
    description = "把普通空格替换为指定文本，默认替换为内联 SQL 注释 /**/。"
    defaults = {"replacement": "/**/"}
    params_help = {"replacement": "空格替换后的文本"}

    def apply(self, payload: str, **params: object) -> str:
        replacement = params.get("replacement", "/**/")
        if not isinstance(replacement, str):
            raise TransformError("space 规则的 replacement 必须是字符串")
        return payload.replace(" ", replacement)


class KeywordCommentRule(TransformRule):
    name = "comments"
    label = "关键字注释插入"
    description = (
        "在指定 SQL 关键字后插入 /**/，例如 SELECT 1 -> SELECT/**/1。"
        "匹配不区分大小写，原有大小写和关键字本身都会保留。"
    )
    defaults = {"keywords": DEFAULT_COMMENT_KEYWORDS, "placement": "after"}
    params_help = {
        "keywords": "逗号分隔的关键字列表",
        "placement": "after 表示插入到关键字后，before 表示插入到关键字前",
    }

    def apply(self, payload: str, **params: object) -> str:
        raw_keywords = params.get("keywords", DEFAULT_COMMENT_KEYWORDS)
        if isinstance(raw_keywords, str):
            keywords = [item.strip() for item in raw_keywords.split(",")]
        elif isinstance(raw_keywords, (list, tuple)):
            keywords = [str(item).strip() for item in raw_keywords]
        else:
            raise TransformError("comments 规则的 keywords 必须是字符串或列表")
        keywords = sorted({item for item in keywords if item}, key=len, reverse=True)
        if not keywords:
            return payload

        placement = str(params.get("placement", "after")).lower()
        if placement not in {"before", "after"}:
            raise TransformError("comments 规则的 placement 只能是 before 或 after")

        pattern = re.compile(
            r"\b(" + "|".join(re.escape(item) for item in keywords) + r")\b",
            flags=re.IGNORECASE,
        )

        def replace(match: re.Match[str]) -> str:
            token = match.group(0)
            return f"/**/{token}" if placement == "before" else f"{token}/**/"

        return pattern.sub(replace, payload)
