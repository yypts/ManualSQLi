from __future__ import annotations

from datetime import datetime

from config.settings import Settings, TransformConfig
from core.history import REDACTED, HistoryStore, redact_raw_http
from core.request import RequestBuilder
from core.transform import run_pipeline
from models.request import (
    BodyType,
    InjectionLocation,
    InjectionPoint,
    KeyValue,
    RequestTemplate,
)
from models.result import ResponseData
from transforms import build_builtin_registry

TOKEN_SECRET = "TOKEN_SECRET_9f3a"
COOKIE_SECRET = "COOKIE_SECRET_7c2b"
RESPONSE_SECRET = "RESPONSE_SECRET_4e8d"
RAW_TOKEN = "RAW_TOKEN_2b6f"
RAW_COOKIE = "RAW_COOKIE_1a9c"


def _sample(settings: Settings, payload: str = "1' AND 1=1#", *, sensitive: bool = True,
            response_sensitive: bool = True):
    registry = build_builtin_registry()
    trace = run_pipeline(
        payload,
        [TransformConfig(name="space")],
        registry,
    )
    headers = (
        {"Authorization": f"Bearer {TOKEN_SECRET}", "X-Keep": "yes"}
        if sensitive
        else {"X-Keep": "yes"}
    )
    cookies = {"session": COOKIE_SECRET} if sensitive else {}
    template = RequestTemplate(
        method="POST",
        url="https://example.com/login",
        headers=headers,
        cookies=cookies,
        body_type=BodyType.FORM,
        form_fields=[
            KeyValue(name="id", value="1"),
            KeyValue(name="note", value="keep"),
        ],
        injection=InjectionPoint(location=InjectionLocation.FORM, name="id"),
    )
    prepared = RequestBuilder().build(template, trace.final)
    response_headers = [("X-Response", "ok")]
    if response_sensitive:
        response_headers.insert(0, ("Set-Cookie", f"sid={RESPONSE_SECRET}"))
    response = ResponseData(
        status_code=200,
        reason_phrase="OK",
        elapsed_ms=12.5,
        headers=response_headers,
        body="login page",
        length=10,
        content_type="text/plain",
        url=str(prepared.url),
        method=prepared.method,
    )
    return trace, template, prepared, response


def test_history_redacts_sensitive_headers_and_cookies_by_default(settings):
    trace, template, prepared, response = _sample(settings)
    store = HistoryStore(settings)
    history_id = store.save(
        trace=trace, template=template, prepared=prepared, response=response
    )
    entry = store.get(history_id)

    assert entry is not None
    assert entry.redacted is True
    assert entry.request_redacted is True
    assert entry.response_redacted is True
    assert entry.request["headers"]["Authorization"] == REDACTED
    assert entry.request["headers"]["X-Keep"] == "yes"
    assert entry.request["cookies"] == {"session": REDACTED}
    wire_headers = dict(entry.wire["headers"])
    assert wire_headers["authorization"] == REDACTED
    assert wire_headers["cookie"] == REDACTED
    assert wire_headers["x-keep"] == "yes"
    assert dict(entry.response["headers"])["Set-Cookie"] == REDACTED
    assert dict(entry.response["headers"])["X-Response"] == "ok"
    assert entry.response["body"] == "login page"

    # Save must not mutate the live request objects.
    assert template.headers["Authorization"] == f"Bearer {TOKEN_SECRET}"
    assert template.cookies["session"] == COOKIE_SECRET
    assert prepared.header("Authorization") == f"Bearer {TOKEN_SECRET}"
    assert prepared.header("Cookie") == f"session={COOKIE_SECRET}"

    raw_db = settings.history_path().read_bytes()
    for secret in (TOKEN_SECRET, COOKIE_SECRET, RESPONSE_SECRET):
        assert secret.encode() not in raw_db

    reloaded = HistoryStore(settings).get(history_id)
    assert reloaded is not None
    loaded_template = reloaded.request_template()
    assert loaded_template.headers["Authorization"] == REDACTED
    assert loaded_template.headers["X-Keep"] == "yes"
    assert loaded_template.form_fields[0].name == "id"
    response2 = reloaded.response_data()
    assert response2.status_code == 200
    assert response2.body == "login page"
    assert dict(response2.headers)["Set-Cookie"] == REDACTED


def test_history_metadata_trace_and_summary(settings):
    trace, template, prepared, response = _sample(settings)
    store = HistoryStore(settings)
    history_id = store.save(
        trace=trace, template=template, prepared=prepared, response=response
    )
    entry = store.get(history_id)
    assert entry is not None
    assert entry.method == "POST"
    assert entry.url == "https://example.com/login"
    assert entry.status_code == 200
    assert entry.elapsed_ms == 12.5
    assert entry.original_payload == "1' AND 1=1#"
    assert entry.final_payload == "1'/**/AND/**/1=1#"
    assert entry.trace["original"] == entry.original_payload
    assert entry.trace["final"] == entry.final_payload
    assert entry.trace["steps"][0]["rule"] == "space"
    assert entry.trace["steps"][0]["before"] == "1' AND 1=1#"
    assert entry.trace["steps"][0]["after"] == "1'/**/AND/**/1=1#"
    assert entry.wire["method"] == "POST"
    assert entry.wire["body"] == prepared.body_text
    declared = datetime.fromisoformat(entry.created_at)
    assert declared.tzinfo is not None

    summaries = store.list()
    assert len(summaries) == 1
    summary = summaries[0]
    assert summary.id == history_id
    assert summary.method == "POST"
    assert summary.url == "https://example.com/login"
    assert summary.status_code == 200
    assert summary.original_payload == entry.original_payload
    assert summary.final_payload == entry.final_payload
    assert summary.redacted is True


def test_store_sensitive_history_is_opt_in(settings):
    sensitive_settings = settings.model_copy(
        update={"store_sensitive_history": True}
    )
    trace, template, prepared, response = _sample(sensitive_settings)
    store = HistoryStore(sensitive_settings)
    history_id = store.save(
        trace=trace, template=template, prepared=prepared, response=response
    )
    entry = store.get(history_id)
    assert entry is not None
    assert entry.redacted is False
    assert entry.request_redacted is False
    assert entry.response_redacted is False
    assert entry.request["headers"]["Authorization"] == f"Bearer {TOKEN_SECRET}"
    assert entry.request["cookies"]["session"] == COOKIE_SECRET
    assert dict(entry.wire["headers"])["authorization"] == f"Bearer {TOKEN_SECRET}"
    assert dict(entry.response["headers"])["Set-Cookie"] == f"sid={RESPONSE_SECRET}"
    raw_db = sensitive_settings.history_path().read_bytes()
    assert TOKEN_SECRET.encode() in raw_db


def test_raw_http_template_is_redacted_but_body_is_left_alone(settings):
    raw = (
        "POST /search HTTP/1.1\r\n"
        "Host: example.com\r\n"
        f"Cookie: session={RAW_COOKIE}\r\n"
        f"Authorization: Bearer {RAW_TOKEN}\r\n"
        "Content-Type: application/x-www-form-urlencoded\r\n"
        "\r\n"
        "id={{INJECT}}&x=1\r\n"
        "Authorization: this-is-body-not-a-header\r\n"
    )
    template = RequestTemplate(
        raw_request=raw,
        raw_scheme="https",
        injection=InjectionPoint(
            location=InjectionLocation.RAW_MARKER, name="raw"
        ),
    )
    registry = build_builtin_registry()
    trace = run_pipeline("1' OR 1=1#", [], registry)
    prepared = RequestBuilder().build(template, trace.final)
    store = HistoryStore(settings)
    history_id = store.save(
        trace=trace,
        template=template,
        prepared=prepared,
        response=ResponseData(
            status_code=200,
            elapsed_ms=1,
            body="ok",
            length=2,
            url=str(prepared.url),
            method=prepared.method,
        ),
    )
    entry = store.get(history_id)
    assert entry is not None
    assert entry.redacted is True
    assert entry.request_redacted is True
    assert entry.response_redacted is False
    stored_raw = entry.request["raw_request"]
    assert f"Cookie: {REDACTED}" in stored_raw
    assert f"Authorization: {REDACTED}" in stored_raw
    assert "Authorization: this-is-body-not-a-header" in stored_raw
    assert "id={{INJECT}}&x=1" in stored_raw
    assert RAW_COOKIE not in stored_raw
    assert RAW_TOKEN not in stored_raw
    assert template.raw_request == raw
    raw_db = settings.history_path().read_bytes()
    assert RAW_COOKIE.encode() not in raw_db
    assert RAW_TOKEN.encode() not in raw_db


def test_redact_raw_http_stops_at_blank_line():
    text = (
        "POST / HTTP/1.1\r\n"
        "Cookie: session=secret\r\n"
        "Authorization: Bearer secret\r\n"
        "\r\n"
        "Authorization: keep-this-body-line\r\n"
    )
    redacted = redact_raw_http(text)
    assert f"Cookie: {REDACTED}" in redacted
    assert f"Authorization: {REDACTED}" in redacted
    assert redacted.endswith("Authorization: keep-this-body-line\r\n")


def test_history_list_delete_clear_and_persistence(settings):
    store = HistoryStore(settings)
    first_trace, template, prepared, response = _sample(settings, payload="1' OR 1=1#")
    first_id = store.save(
        trace=first_trace,
        template=template,
        prepared=prepared,
        response=response,
    )
    second_trace, template, prepared, response = _sample(settings, payload="2' AND 2=2#")
    second_id = store.save(
        trace=second_trace,
        template=template,
        prepared=prepared,
        response=response,
    )
    assert first_id != second_id
    assert store.count() == 2

    latest = HistoryStore(settings).list(limit=1)
    assert [item.id for item in latest] == [second_id]
    assert [item.id for item in store.list(offset=1)] == [first_id]

    assert store.delete(first_id) is True
    assert store.delete(first_id) is False
    assert store.get(first_id) is None
    assert store.count() == 1

    assert store.clear() == 1
    assert store.count() == 0
    assert store.list() == []


def test_history_without_sensitive_data_is_not_marked_redacted(settings):
    trace, template, prepared, response = _sample(
        settings, sensitive=False, response_sensitive=False
    )
    store = HistoryStore(settings)
    history_id = store.save(
        trace=trace, template=template, prepared=prepared, response=response
    )
    entry = store.get(history_id)
    assert entry is not None
    assert entry.redacted is False
    assert entry.request_redacted is False
    assert entry.response_redacted is False
    assert entry.request["headers"] == {"X-Keep": "yes"}
    assert dict(entry.response["headers"]) == {"X-Response": "ok"}


def test_response_only_redaction_does_not_require_restoring_request(settings):
    trace, template, prepared, response = _sample(
        settings, sensitive=False, response_sensitive=True
    )
    store = HistoryStore(settings)
    history_id = store.save(
        trace=trace, template=template, prepared=prepared, response=response
    )
    entry = store.get(history_id)
    assert entry is not None
    assert entry.redacted is True
    assert entry.request_redacted is False
    assert entry.response_redacted is True
    assert entry.request["headers"] == {"X-Keep": "yes"}
