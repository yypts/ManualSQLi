from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlsplit

import pytest

from core.request import (
    RequestBuildError,
    RequestBuilder,
    parse_json_path,
    parse_raw_request,
    split_url_query,
)
from models.request import (
    BodyType,
    HttpMethod,
    InjectionLocation,
    InjectionPoint,
    KeyValue,
    RequestTemplate,
)


@pytest.fixture
def builder():
    return RequestBuilder()


def _raw_template(raw: str, marker: str = "{{INJECT}}") -> RequestTemplate:
    return RequestTemplate(
        raw_request=raw,
        raw_scheme="https",
        injection=InjectionPoint(
            location=InjectionLocation.RAW_MARKER,
            name="raw",
            marker=marker,
        ),
    )


# ---------------------------------------------------------------- URL params
def test_url_injection_preserves_other_params_and_encodes_payload(builder):
    template = RequestTemplate(
        method=HttpMethod.GET,
        url="https://example.com/search?keep=a%2Fb&x=1",
        params=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(
            location=InjectionLocation.URL_PARAM, name="id"
        ),
    )
    prepared = builder.build(template, "1' AND 1=1#")

    query = urlsplit(prepared.url).query
    assert "keep=a%2Fb" in query
    assert "id=1%27%20AND%201%3D1%23" in query
    assert "%2527" not in query
    assert parse_qsl(query, keep_blank_values=True) == [
        ("keep", "a/b"),
        ("x", "1"),
        ("id", "1' AND 1=1#"),
    ]
    assert prepared.preview.startswith("GET /search?")
    assert "host: example.com" in prepared.preview
    assert prepared.has_body is False
    assert prepared.method == "GET"


def test_url_injection_can_replace_param_only_present_in_url(builder):
    template = RequestTemplate(
        url="https://example.com/search?id=1&x=2",
        injection=InjectionPoint(
            location=InjectionLocation.URL_PARAM, name="id"
        ),
    )
    prepared = builder.build(template, "1%27%20OR%201%3D1%23")
    query = urlsplit(prepared.url).query
    assert query == "id=1%27%20OR%201%3D1%23&x=2"


def test_template_params_override_same_name_url_params(builder):
    template = RequestTemplate(
        url="https://example.com/search?id=old&keep=1",
        params=[KeyValue(name="id", value="new")],
        injection=InjectionPoint(
            location=InjectionLocation.URL_PARAM, name="id"
        ),
    )
    prepared = builder.build(template, "payload")
    assert parse_qsl(urlsplit(prepared.url).query) == [
        ("keep", "1"),
        ("id", "payload"),
    ]


def test_url_payload_with_ampersand_and_hash_stays_in_one_param(builder):
    template = RequestTemplate(
        url="https://example.com/search",
        params=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(
            location=InjectionLocation.URL_PARAM, name="id"
        ),
    )
    payload = "1' AND 'a'='a'--&x=1#"
    prepared = builder.build(template, payload)
    assert parse_qsl(urlsplit(prepared.url).query, keep_blank_values=True) == [
        ("id", payload)
    ]


def test_url_injection_missing_target_is_an_error(builder):
    template = RequestTemplate(
        url="https://example.com/search?x=1",
        injection=InjectionPoint(
            location=InjectionLocation.URL_PARAM, name="id"
        ),
    )
    with pytest.raises(RequestBuildError, match="找不到 URL 参数"):
        builder.build(template, "1")


def test_cookie_header_is_merged_with_cookie_model(builder):
    template = RequestTemplate(
        url="https://example.com/",
        headers={
            "Authorization": "Bearer token",
            "User-Agent": "ManualSQLi-test",
            "Cookie": "a=1",
            "Content-Length": "999",
            "X-Custom": "yes",
        },
        cookies={"session": "abc"},
        params=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(
            location=InjectionLocation.URL_PARAM, name="id"
        ),
    )
    prepared = builder.build(template, "1")
    assert prepared.header("Authorization") == "Bearer token"
    assert prepared.header("User-Agent") == "ManualSQLi-test"
    assert prepared.header("Cookie") == "a=1; session=abc"
    assert prepared.header("X-Custom") == "yes"
    assert prepared.header("Content-Length") is None
    assert any("Content-Length" in note for note in prepared.encoding_notes)


# --------------------------------------------------------------------- forms
def test_form_injection_preserves_fields_and_form_encodes(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/login",
        body_type=BodyType.FORM,
        form_fields=[
            KeyValue(name="id", value="1"),
            KeyValue(name="name", value="中文"),
        ],
        injection=InjectionPoint(location=InjectionLocation.FORM, name="id"),
    )
    prepared = builder.build(template, "1' OR '1'='1")

    assert prepared.body_text == (
        "id=1%27+OR+%271%27%3D%271&name=%E4%B8%AD%E6%96%87"
    )
    assert parse_qsl(prepared.body_text, keep_blank_values=True) == [
        ("id", "1' OR '1'='1"),
        ("name", "中文"),
    ]
    assert prepared.header("Content-Type") == "application/x-www-form-urlencoded"
    assert int(prepared.header("Content-Length") or 0) == len(prepared.content)
    assert prepared.has_body is True


def test_form_transport_does_not_double_encode_preencoded_payload(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/login",
        body_type=BodyType.FORM,
        form_fields=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(location=InjectionLocation.FORM, name="id"),
    )
    prepared = builder.build(template, "1%27%20AND%201%3D1%23")
    assert prepared.body_text == "id=1%27%20AND%201%3D1%23"
    assert "%2527" not in prepared.body_text


def test_form_allows_matching_content_type_parameters(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/login",
        headers={"content-type": "application/x-www-form-urlencoded; charset=UTF-8"},
        body_type=BodyType.FORM,
        form_fields=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(location=InjectionLocation.FORM, name="id"),
    )
    prepared = builder.build(template, "1")
    assert prepared.header("Content-Type") == (
        "application/x-www-form-urlencoded; charset=UTF-8"
    )


def test_form_rejects_mismatched_content_type(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/login",
        headers={"Content-Type": "application/json"},
        body_type=BodyType.FORM,
        form_fields=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(location=InjectionLocation.FORM, name="id"),
    )
    with pytest.raises(RequestBuildError, match="Content-Type"):
        builder.build(template, "1")


def test_form_missing_target_is_an_error(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/login",
        body_type=BodyType.FORM,
        form_fields=[KeyValue(name="x", value="1")],
        injection=InjectionPoint(location=InjectionLocation.FORM, name="id"),
    )
    with pytest.raises(RequestBuildError, match="找不到表单字段"):
        builder.build(template, "1")


# ---------------------------------------------------------------------- JSON
def test_json_injection_replaces_nested_path_and_preserves_other_values(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/api",
        body_type=BodyType.JSON,
        json_body={
            "user": {"name": "old", "role": "user"},
            "keep": [1, 2],
            "lang": "中文",
        },
        injection=InjectionPoint(location=InjectionLocation.JSON, name="user.name"),
    )
    original = json.loads(json.dumps(template.json_body))
    payload = "x' OR 1=1#"
    prepared = builder.build(template, payload)

    data = json.loads(prepared.body_text)
    assert data["user"]["name"] == payload
    assert data["user"]["role"] == "user"
    assert data["keep"] == [1, 2]
    assert data["lang"] == "中文"
    assert "中文" in prepared.body_text
    assert "\\u4e2d" not in prepared.body_text
    assert prepared.header("Content-Type") == "application/json"
    assert prepared.has_body is True
    assert template.json_body == original


def test_json_injection_can_add_top_level_field(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/api",
        body_type=BodyType.JSON,
        json_body={"a": 1},
        injection=InjectionPoint(location=InjectionLocation.JSON, name="id"),
    )
    prepared = builder.build(template, "1'")
    assert json.loads(prepared.body_text) == {"a": 1, "id": "1'"}


def test_json_injection_supports_array_index_path(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/api",
        body_type=BodyType.JSON,
        json_body={"items": [{"id": "1"}, {"id": "2"}]},
        injection=InjectionPoint(
            location=InjectionLocation.JSON, name="items[1].id"
        ),
    )
    prepared = builder.build(template, "x")
    assert json.loads(prepared.body_text)["items"][1]["id"] == "x"
    assert json.loads(prepared.body_text)["items"][0]["id"] == "1"


def test_json_injection_escapes_quotes_and_newlines(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/api",
        body_type=BodyType.JSON,
        json_body={"id": "1"},
        injection=InjectionPoint(location=InjectionLocation.JSON, name="id"),
    )
    payload = 'a"b\nc\\d'
    prepared = builder.build(template, payload)
    assert json.loads(prepared.body_text)["id"] == payload
    assert '\\"' in prepared.body_text
    assert "\\n" in prepared.body_text


def test_json_missing_intermediate_path_is_an_error(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/api",
        body_type=BodyType.JSON,
        json_body={"user": {}},
        injection=InjectionPoint(
            location=InjectionLocation.JSON, name="user.profile.name"
        ),
    )
    with pytest.raises(RequestBuildError, match="不存在字段"):
        builder.build(template, "x")


def test_json_missing_leaf_is_created_under_existing_parent(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/api",
        body_type=BodyType.JSON,
        json_body={"user": {}},
        injection=InjectionPoint(
            location=InjectionLocation.JSON, name="user.name"
        ),
    )
    prepared = builder.build(template, "x")
    assert json.loads(prepared.body_text) == {"user": {"name": "x"}}


def test_json_rejects_mismatched_content_type(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/api",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body_type=BodyType.JSON,
        json_body={"id": "1"},
        injection=InjectionPoint(location=InjectionLocation.JSON, name="id"),
    )
    with pytest.raises(RequestBuildError, match="Content-Type"):
        builder.build(template, "x")


def test_json_path_parser():
    assert parse_json_path("user.name") == ["user", "name"]
    assert parse_json_path("items[0].id") == ["items", 0, "id"]
    for bad in ("", ".id", "a..b", "a[x]", "a[0", "a[0]b"):
        with pytest.raises(RequestBuildError):
            parse_json_path(bad)


# ----------------------------------------------------------------- multipart
def test_multipart_injection_preserves_fields_and_boundary(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/upload",
        body_type=BodyType.MULTIPART,
        multipart_fields=[
            KeyValue(name="id", value="1"),
            KeyValue(name="note", value="中文 field"),
        ],
        injection=InjectionPoint(
            location=InjectionLocation.MULTIPART, name="id"
        ),
    )
    prepared = builder.build(template, "1' AND 1=1#")

    header = prepared.header("Content-Type") or ""
    assert header.startswith("multipart/form-data; boundary=")
    boundary = header.split("boundary=", 1)[1]
    assert f"--{boundary}--" in prepared.body_text
    assert 'name="id"' in prepared.body_text
    assert 'name="note"' in prepared.body_text
    assert "1' AND 1=1#" in prepared.body_text
    assert "中文 field" in prepared.body_text
    assert prepared.has_body is True
    assert int(prepared.header("Content-Length") or 0) == len(prepared.content)


def test_multipart_missing_target_is_an_error(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/upload",
        body_type=BodyType.MULTIPART,
        multipart_fields=[KeyValue(name="x", value="1")],
        injection=InjectionPoint(
            location=InjectionLocation.MULTIPART, name="id"
        ),
    )
    with pytest.raises(RequestBuildError, match="找不到 multipart"):
        builder.build(template, "x")


def test_multipart_rejects_mismatched_content_type(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/upload",
        headers={"Content-Type": "application/json"},
        body_type=BodyType.MULTIPART,
        multipart_fields=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(
            location=InjectionLocation.MULTIPART, name="id"
        ),
    )
    with pytest.raises(RequestBuildError, match="Content-Type"):
        builder.build(template, "x")


def test_multipart_existing_boundary_is_replaced(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/upload",
        headers={"content-type": "multipart/form-data; boundary=old"},
        body_type=BodyType.MULTIPART,
        multipart_fields=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(
            location=InjectionLocation.MULTIPART, name="id"
        ),
    )
    prepared = builder.build(template, "x")
    header = prepared.header("Content-Type") or ""
    boundary = header.split("boundary=", 1)[1]
    assert boundary != "old"
    assert re.fullmatch(r"----ManualSQLi[0-9a-f]+", boundary)


# ----------------------------------------------------------------------- raw
def test_raw_injection_replaces_marker_without_reencoding_body(builder):
    raw = (
        "POST /search HTTP/1.1\r\n"
        "Host: example.com\r\n"
        "Content-Type: application/x-www-form-urlencoded\r\n"
        "Content-Length: 1\r\n"
        "X-Keep: yes\r\n"
        "\r\n"
        "id={{INJECT}}&x=1"
    )
    template = _raw_template(raw)
    prepared = builder.build(template, "1' AND 1=1#")

    assert prepared.method == "POST"
    assert prepared.url == "https://example.com/search"
    assert prepared.body_text == "id=1' AND 1=1#&x=1"
    assert prepared.header("Content-Type") == "application/x-www-form-urlencoded"
    assert prepared.header("X-Keep") == "yes"
    assert prepared.header("Content-Length") == str(len(prepared.content))
    assert prepared.header("Content-Length") != "1"
    assert "id=1' AND 1=1#&x=1" in prepared.preview


def test_raw_marker_can_be_custom_and_replace_multiple_places(builder):
    raw = (
        "GET /?a={{MARK}}&b={{MARK}} HTTP/1.1\n"
        "Host: example.com\n"
        "\n"
    )
    template = _raw_template(raw, marker="{{MARK}}")
    prepared = builder.build(template, "x")
    assert "a=x&b=x" in prepared.url


def test_raw_relative_request_uses_configured_scheme(builder):
    raw = "GET /x?q={{INJECT}} HTTP/1.1\nHost: example.com\n\n"
    template = _raw_template(raw)
    template.raw_scheme = "http"
    prepared = builder.build(template, "1")
    assert prepared.url == "http://example.com/x?q=1"


def test_raw_missing_marker_is_an_error(builder):
    raw = "GET / HTTP/1.1\nHost: example.com\n\n"
    template = _raw_template(raw)
    with pytest.raises(RequestBuildError, match="未找到注入标记"):
        builder.build(template, "1")


def test_raw_marker_in_host_header_is_rejected(builder):
    raw = "GET / HTTP/1.1\nHost: {{INJECT}}\n\n"
    template = _raw_template(raw)
    with pytest.raises(RequestBuildError, match="Host"):
        builder.build(template, "example.com")


def test_raw_requires_marker_location(builder):
    raw = "GET / HTTP/1.1\nHost: example.com\n\n"
    template = RequestTemplate(
        raw_request=raw,
        url="https://example.com/",
        injection=InjectionPoint(location=InjectionLocation.URL_PARAM, name="id"),
    )
    with pytest.raises(RequestBuildError, match="RAW_MARKER"):
        builder.build(template, "1")


def test_raw_body_line_endings_are_preserved(builder):
    raw = (
        "POST /x HTTP/1.1\r\n"
        "Host: example.com\r\n"
        "Content-Type: text/plain\r\n"
        "\r\n"
        "line1\r\nline2\r\n{{INJECT}}\r\n"
    )
    prepared = builder.build(_raw_template(raw), "payload")
    assert prepared.body_text == "line1\r\nline2\r\npayload\r\n"
    assert prepared.content.count(b"\r\n") == 3


def test_raw_parser_reports_malformed_requests():
    with pytest.raises(RequestBuildError, match="空行"):
        parse_raw_request("GET / HTTP/1.1\nHost: example.com\n")
    with pytest.raises(RequestBuildError, match="请求行"):
        parse_raw_request("GET / HTTP/1.1 extra\nHost: example.com\n\n")
    with pytest.raises(RequestBuildError, match="请求头"):
        parse_raw_request("GET / HTTP/1.1\nBadHeader\n\n")
    with pytest.raises(RequestBuildError, match="请求头"):
        parse_raw_request("GET / HTTP/1.1\nBad Header: x\n\n")


# ------------------------------------------------------------------ utilities
def test_split_url_query_returns_decoded_pairs_and_clean_base():
    base, params = split_url_query(
        "https://example.com/search?id=1&x=a%20b&empty=&dup=1&dup=2#frag"
    )
    assert base == "https://example.com/search"
    assert [(p.name, p.value) for p in params] == [
        ("id", "1"),
        ("x", "a b"),
        ("empty", ""),
        ("dup", "1"),
        ("dup", "2"),
    ]


def test_structured_request_requires_http_url(builder):
    template = RequestTemplate(
        url="example.com/search",
        injection=InjectionPoint(
            location=InjectionLocation.URL_PARAM, name="id"
        ),
    )
    with pytest.raises(RequestBuildError, match="http"):
        builder.build(template, "1")


def test_structured_injection_location_must_match_body_type(builder):
    template = RequestTemplate(
        method=HttpMethod.POST,
        url="https://example.com/",
        body_type=BodyType.FORM,
        form_fields=[KeyValue(name="id", value="1")],
        injection=InjectionPoint(location=InjectionLocation.JSON, name="id"),
    )
    with pytest.raises(RequestBuildError, match="请求体类型"):
        builder.build(template, "1")


def test_preview_contains_request_line_headers_and_body(builder):
    raw = (
        "POST /search HTTP/1.1\nHost: example.com\n"
        "Content-Type: text/plain\n\n"
        "{{INJECT}}"
    )
    prepared = builder.build(_raw_template(raw), "hello")
    assert prepared.preview.startswith("POST /search HTTP/1.1")
    assert "host: example.com" in prepared.preview.lower()
    assert prepared.preview.endswith("\n\nhello")
