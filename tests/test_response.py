from __future__ import annotations

import json

import httpx
import pytest

from core.request import HttpSender, RequestBuilder, RequestSendError
from core.response import (
    format_html,
    format_json,
    format_response_body,
    search_body,
    unified_body_diff,
)
from models.request import (
    BodyType,
    InjectionLocation,
    InjectionPoint,
    KeyValue,
    RequestTemplate,
)
from models.result import ResponseData


@pytest.fixture
def builder():
    return RequestBuilder()


def _form_template() -> RequestTemplate:
    return RequestTemplate(
        method="POST",
        url="https://example.com/submit",
        body_type=BodyType.FORM,
        form_fields=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(location=InjectionLocation.FORM, name="id"),
    )


def _raw_get() -> RequestTemplate:
    return RequestTemplate(
        raw_request="GET /start?q={{INJECT}} HTTP/1.1\nHost: example.com\n\n",
        raw_scheme="https",
        injection=InjectionPoint(
            location=InjectionLocation.RAW_MARKER, name="raw"
        ),
    )


# --------------------------------------------------------------- formatting
def test_json_formatting():
    formatted, ok = format_json('{"a":1,"中文":"文"}')
    assert ok is True
    assert formatted == '{\n  "a": 1,\n  "中文": "文"\n}'
    original = '{"broken":'
    assert format_json(original) == (original, False)


def test_html_formatting_indents_block_elements_and_preserves_text():
    source = (
        "<div><p>Hello <b>there</b></p>"
        "<script>if (a < b) { x(); }</script></div>"
    )
    formatted, ok = format_html(source)
    assert ok is True
    assert "  <p>" in formatted
    assert "Hello <b>there</b>" in formatted
    assert "if (a < b) { x(); }" in formatted
    assert formatted.startswith("<div>")
    assert formatted.endswith("</div>")


def test_format_response_body_selects_json_and_html():
    response = ResponseData(
        status_code=200,
        elapsed_ms=1,
        content_type="application/json; charset=utf-8",
        body='{"a":1}',
    )
    formatted, lexer = format_response_body(response)
    assert lexer == "json"
    assert formatted == '{\n  "a": 1\n}'

    response = ResponseData(
        status_code=200,
        elapsed_ms=1,
        content_type="text/html",
        body="<div><p>x</p></div>",
    )
    formatted, lexer = format_response_body(response)
    assert lexer == "html"
    assert "<p>" in formatted
    assert "\n" in formatted

    response = ResponseData(
        status_code=200,
        elapsed_ms=1,
        content_type="text/plain",
        body="plain",
    )
    assert format_response_body(response) == ("plain", None)


# -------------------------------------------------------------------- search
def test_search_is_line_based_case_insensitive_and_has_context():
    body = "alpha\nALPHA beta\ngamma\nalpha end"
    hits = search_body(body, "alpha", context=1)
    assert [hit.line_number for hit in hits] == [1, 2, 4]
    assert hits[0].before == ()
    assert hits[0].after == ("ALPHA beta",)
    assert hits[1].before == ("alpha",)
    assert hits[1].after == ("gamma",)
    assert hits[2].before == ("gamma",)
    assert hits[2].after == ()


def test_search_can_be_case_sensitive_and_limited():
    body = "alpha\nALPHA\n"
    assert [hit.line_number for hit in search_body(body, "alpha", case_sensitive=True)] == [1]
    assert len(search_body("alpha\n" * 20, "alpha", max_hits=3)) == 3
    assert search_body(body, "") == []


def test_response_data_header_lookup_is_case_insensitive():
    response = ResponseData(
        status_code=200,
        elapsed_ms=1,
        headers=[("Set-Cookie", "a=1"), ("X-Test", "yes")],
    )
    assert response.header("set-cookie") == "a=1"
    assert response.header("X-TEST") == "yes"
    assert response.header("missing") is None


def test_unified_body_diff():
    diff = unified_body_diff("a\nb\nc\n", "a\nB\nc\n", left_label="R1", right_label="R2")
    assert "--- R1" in diff
    assert "+++ R2" in diff
    assert "-b" in diff
    assert "+B" in diff
    assert unified_body_diff("same", "same") == ""


# -------------------------------------------------------------------- sender
def test_sender_returns_normalized_response_and_sends_exact_form(builder, settings):
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["headers"] = request.headers
        captured["body"] = request.content
        content = json.dumps({"ok": True, "汉字": "值"}, ensure_ascii=False).encode("utf-8")
        return httpx.Response(
            200,
            headers=[
                ("Content-Type", "application/json; charset=utf-8"),
                ("Set-Cookie", "a=1"),
                ("Set-Cookie", "b=2"),
            ],
            content=content,
        )

    prepared = builder.build(_form_template(), "1' OR 1=1#")
    local_settings = settings.model_copy(update={"max_response_bytes": 1_000_000})
    sender = HttpSender(local_settings, transport=httpx.MockTransport(handler))
    response = sender.send(prepared)

    assert captured["method"] == "POST"
    assert captured["url"] == "https://example.com/submit"
    assert captured["body"] == b"id=1%27+OR+1%3D1%23"
    assert captured["headers"]["content-type"] == "application/x-www-form-urlencoded"
    assert response.status_code == 200
    assert response.body == '{"ok": true, "汉字": "值"}'
    assert response.length == len(response.body.encode("utf-8"))
    assert response.content_type == "application/json; charset=utf-8"
    assert response.url == "https://example.com/submit"
    assert response.method == "POST"
    assert response.elapsed_ms >= 0
    assert response.truncated is False
    assert [value for name, value in response.headers if name == "set-cookie"] == [
        "a=1",
        "b=2",
    ]


def test_sender_can_use_supplied_client(builder, settings):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, content=b"ok")

    prepared = builder.build(_raw_get(), "1")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        response = HttpSender(settings).send(prepared, client=client)
    assert response.status_code == 200
    assert len(calls) == 1


def test_response_can_be_truncated_without_losing_total_length(builder, settings):
    def handler(request):
        return httpx.Response(200, content=b"0123456789")

    prepared = builder.build(_raw_get_prepared_template(), "1")
    local_settings = settings.model_copy(update={"max_response_bytes": 5})
    response = HttpSender(
        local_settings, transport=httpx.MockTransport(handler)
    ).send(prepared)
    assert response.body == "01234"
    assert response.length == 10
    assert response.truncated is True


def _raw_get_prepared_template() -> RequestTemplate:
    return RequestTemplate(
        raw_request="GET /?q={{INJECT}} HTTP/1.1\nHost: example.com\n\n",
        injection=InjectionPoint(
            location=InjectionLocation.RAW_MARKER, name="raw"
        ),
    )


def test_response_honors_declared_charset(builder, settings):
    def handler(request):
        return httpx.Response(
            200,
            headers={"Content-Type": "text/plain; charset=gbk"},
            content="中文".encode("gbk"),
        )

    prepared = builder.build(_raw_get_prepared_template(), "1")
    response = HttpSender(
        settings, transport=httpx.MockTransport(handler)
    ).send(prepared)
    assert response.body == "中文"


def test_redirects_are_controlled_by_settings(builder, settings):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path == "/start":
            return httpx.Response(302, headers={"Location": "/end"}, content=b"")
        return httpx.Response(200, content=b"done")

    transport = httpx.MockTransport(handler)
    prepared = builder.build(_raw_get(), "one")

    no_follow = settings.model_copy(update={"follow_redirects": False})
    response = HttpSender(no_follow, transport=transport).send(prepared)
    assert response.status_code == 302
    assert calls == ["/start"]

    calls.clear()
    follow = settings.model_copy(update={"follow_redirects": True})
    response = HttpSender(follow, transport=transport).send(prepared)
    assert response.status_code == 200
    assert response.body == "done"
    assert calls == ["/start", "/end"]


def test_sender_wraps_network_errors(builder, settings):
    def handler(request):
        raise httpx.ReadTimeout("too slow", request=request)

    prepared = builder.build(_raw_get(), "one")
    with pytest.raises(RequestSendError, match="HTTP 请求失败"):
        HttpSender(
            settings, transport=httpx.MockTransport(handler)
        ).send(prepared)
