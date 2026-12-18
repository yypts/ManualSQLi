from __future__ import annotations

import pytest

from config.settings import TransformConfig
from core.transform import run_pipeline
from transforms.base import TransformError


def _run(payload, configs, registry):
    return run_pipeline(payload, configs, registry)


def test_builtin_rules_are_registered(registry):
    assert set(registry.names()) >= {
        "space",
        "case",
        "url_chars",
        "url_full",
        "url_double",
        "comments",
        "replace",
        "hex",
    }


def test_order_is_exact_and_original_is_preserved(registry):
    payload = "1 or 1=1"
    forward = _run(
        payload,
        [
            TransformConfig(name="case", params={"mode": "upper"}),
            TransformConfig(name="replace", params={"old": "OR", "new": "or"}),
        ],
        registry,
    )
    reverse = _run(
        payload,
        [
            TransformConfig(name="replace", params={"old": "OR", "new": "or"}),
            TransformConfig(name="case", params={"mode": "upper"}),
        ],
        registry,
    )

    assert forward.final == "1 or 1=1"
    assert reverse.final == "1 OR 1=1"
    assert forward.original == payload
    assert reverse.original == payload
    assert [step.rule for step in forward.steps] == ["case", "replace"]
    assert forward.steps[0].before == payload
    assert forward.steps[0].after == forward.steps[1].before
    assert forward.steps[-1].after == forward.final


def test_every_enabled_step_is_recorded(registry):
    trace = _run(
        "1' AND 1=1#",
        [TransformConfig(name="space"), TransformConfig(name="case", params={"mode": "lower"})],
        registry,
    )
    assert len(trace.steps) == 2
    assert trace.steps[0].before == "1' AND 1=1#"
    assert trace.steps[0].after == "1'/**/AND/**/1=1#"
    assert trace.steps[1].after == "1'/**/and/**/1=1#"
    assert trace.final == "1'/**/and/**/1=1#"
    assert trace.applied_rules == ["space", "case"]


def test_disabled_rules_are_skipped(registry):
    trace = _run(
        "Hello World",
        [
            TransformConfig(name="case", enabled=False, params={"mode": "upper"}),
            TransformConfig(name="replace", params={"old": "World", "new": "SQLi"}),
        ],
        registry,
    )
    assert [step.rule for step in trace.steps] == ["replace"]
    assert trace.final == "Hello SQLi"


def test_no_rules_keeps_original(registry):
    trace = _run("1' OR 1=1--", [], registry)
    assert trace.steps == ()
    assert trace.final == trace.original == "1' OR 1=1--"


def test_space_replacement(registry):
    trace = _run(
        "1' AND 1=1#",
        [TransformConfig(name="space", params={"replacement": "--"})],
        registry,
    )
    assert trace.final == "1'--AND--1=1#"


def test_case_rule_and_invalid_mode(registry):
    assert _run("SeLeCt", [TransformConfig(name="case", params={"mode": "upper"})], registry).final == "SELECT"
    assert _run("SeLeCt", [TransformConfig(name="case", params={"mode": "lower"})], registry).final == "select"
    with pytest.raises(TransformError, match="upper 或 lower"):
        _run("x", [TransformConfig(name="case", params={"mode": "swap"})], registry)


def test_url_chars_default_and_custom_chars(registry):
    assert (
        _run("1' AND 1=1#", [TransformConfig(name="url_chars")], registry).final
        == "1%27%20AND%201%3D1%23"
    )
    assert (
        _run("A B", [TransformConfig(name="url_chars", params={"chars": "A"})], registry).final
        == "%41 B"
    )


def _percent_all(value: str) -> str:
    return "".join(f"%{byte:02X}" for byte in value.encode("utf-8"))


def test_url_full_encodes_every_character(registry):
    payload = "a '中文"
    final = _run(payload, [TransformConfig(name="url_full")], registry).final
    assert final == _percent_all(payload)
    assert final.startswith("%61%20%27")
    assert "中文" not in final


def test_url_double_encodes_twice(registry):
    payload = "1' AND 1=1#"
    once = _percent_all(payload)
    final = _run(payload, [TransformConfig(name="url_double")], registry).final
    assert final == _percent_all(once)
    assert "25" in final


def test_keyword_comment_rule_preserves_keywords(registry):
    trace = _run(
        "SELECT 1 FROM t AND 2=2",
        [TransformConfig(name="comments")],
        registry,
    )
    assert trace.final == "SELECT/**/ 1 FROM/**/ t AND/**/ 2=2"
    before = _run(
        "select 1",
        [TransformConfig(name="comments", params={"placement": "before"})],
        registry,
    )
    assert before.final == "/**/select 1"
    assert (
        _run(
            "SELECT 1",
            [TransformConfig(name="comments", params={"keywords": "SELECT"})],
            registry,
        ).final
        == "SELECT/**/ 1"
    )


def test_keyword_comment_rule_does_not_split_identifiers(registry):
    assert (
        _run(
            "HANDLE 1",
            [TransformConfig(name="comments")],
            registry,
        ).final
        == "HANDLE 1"
    )


def test_keyword_comment_rule_rejects_bad_placement(registry):
    with pytest.raises(TransformError, match="before 或 after"):
        _run(
            "SELECT 1",
            [TransformConfig(name="comments", params={"placement": "middle"})],
            registry,
        )


def test_replace_literal_count_and_regex(registry):
    first = _run(
        "foo bar foo",
        [TransformConfig(name="replace", params={"old": "foo", "new": "X", "count": 1})],
        registry,
    )
    assert first.final == "X bar foo"

    regex = _run(
        "id=12&n=345",
        [
            TransformConfig(
                name="replace",
                params={"old": r"(\d+)", "new": r"NUM(\1)", "regex": True},
            )
        ],
        registry,
    )
    assert regex.final == "id=NUM(12)&n=NUM(345)"


def test_replace_requires_old_and_new(registry):
    with pytest.raises(TransformError, match="缺少参数"):
        _run(
            "x",
            [TransformConfig(name="replace", params={"old": "x"})],
            registry,
        )


def test_replace_rejects_empty_old(registry):
    with pytest.raises(TransformError, match="old 不能为空"):
        _run(
            "x",
            [TransformConfig(name="replace", params={"old": "", "new": "y"})],
            registry,
        )


def test_hex_literal_and_char_modes(registry):
    literal = _run(
        "'admin'='admin'",
        [TransformConfig(name="hex", params={"target": "admin"})],
        registry,
    )
    assert literal.final == "'0x61646d696e'='0x61646d696e'"

    char = _run(
        "x admin y",
        [TransformConfig(name="hex", params={"mode": "char", "target": "admin"})],
        registry,
    )
    assert char.final == "x CHAR(97,100,109,105,110) y"


def test_hex_whole_payload_and_unicode(registry):
    assert (
        _run("1", [TransformConfig(name="hex")], registry).final == "0x31"
    )
    assert (
        _run("中文", [TransformConfig(name="hex")], registry).final
        == "0xe4b8ade69687"
    )
    with pytest.raises(TransformError, match="未找到 target"):
        _run(
            "abc",
            [TransformConfig(name="hex", params={"target": "zzz"})],
            registry,
        )
    with pytest.raises(TransformError, match="literal 或 char"):
        _run(
            "abc",
            [TransformConfig(name="hex", params={"mode": "raw"})],
            registry,
        )


def test_unknown_rule_and_unknown_param_are_errors(registry):
    with pytest.raises(TransformError, match="未知转换规则"):
        _run("x", [TransformConfig(name="missing")], registry)
    with pytest.raises(TransformError, match="不支持参数"):
        _run(
            "x",
            [TransformConfig(name="case", params={"bogus": True})],
            registry,
        )


def test_pipeline_reports_step_position(registry):
    with pytest.raises(TransformError, match="第 2 条规则"):
        _run(
            "x",
            [
                TransformConfig(name="case", params={"mode": "upper"}),
                TransformConfig(name="missing"),
            ],
            registry,
        )
