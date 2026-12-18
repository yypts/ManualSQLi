from __future__ import annotations

import json
from urllib.parse import parse_qsl, urlsplit

import httpx

from config.settings import TransformConfig
from core.history import HistoryStore
from core.request import HttpSender, RequestBuilder
from core.transform import run_pipeline
from models.request import (
    InjectionLocation,
    InjectionPoint,
    KeyValue,
    RequestTemplate,
)
from transforms import build_builtin_registry


def test_full_manual_flow_with_url_encoding_composition(settings):
    registry = build_builtin_registry()
    rules = [
        TransformConfig(name="space"),
        TransformConfig(name="url_full"),
    ]
    raw_payload = "1' AND 1=1#"
    trace = run_pipeline(raw_payload, rules, registry)

    # Pipeline stages are visible and original is retained.
    assert trace.original == raw_payload
    assert trace.steps[0].rule == "space"
    assert trace.steps[0].after == "1'/**/AND/**/1=1#"
    assert trace.steps[1].rule == "url_full"
    assert trace.final.startswith("%31%27")

    template = RequestTemplate(
        method="GET",
        url="https://example.com/search",
        params=[
            KeyValue(name="id", value="1"),
            KeyValue(name="keep", value="unchanged"),
        ],
        injection=InjectionPoint(
            location=InjectionLocation.URL_PARAM, name="id"
        ),
    )

    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["raw_query"] = request.url.query.decode("ascii")
        captured["method"] = request.method
        return httpx.Response(
            200,
            headers={"Content-Type": "application/json"},
            content=json.dumps({"ok": True}).encode(),
        )

    prepared = RequestBuilder().build(template, trace.final)
    response = HttpSender(
        settings, transport=httpx.MockTransport(handler)
    ).send(prepared)

    assert captured["method"] == "GET"
    # The wire query contains the encoded final payload exactly once. No
    # transport-level double encoding of '%' occurred.
    assert captured["raw_query"] == (
        f"id={trace.final}&keep=unchanged"
    )
    assert "%2531" not in captured["raw_query"]
    # Parsing the query once yields the SQL produced by the semantic transforms
    # before the URL-encoding stage. This is the "single decode" behavior of a
    # conventional query string.
    assert parse_qsl(captured["raw_query"], keep_blank_values=True) == [
        ("id", "1'/**/AND/**/1=1#"),
        ("keep", "unchanged"),
    ]
    assert response.status_code == 200
    assert response.body == '{"ok": true}'

    history = HistoryStore(settings)
    history_id = history.save(
        trace=trace,
        template=template,
        prepared=prepared,
        response=response,
    )
    entry = history.get(history_id)
    assert entry is not None
    assert entry.original_payload == raw_payload
    assert entry.final_payload == trace.final
    assert entry.trace["steps"][0]["rule"] == "space"
    assert entry.trace["steps"][1]["rule"] == "url_full"
    assert entry.status_code == 200
    assert entry.response_data().body == '{"ok": true}'
    assert entry.redacted is False


def test_template_is_reused_unchanged_for_new_payloads(settings):
    registry = build_builtin_registry()
    template = RequestTemplate(
        method="GET",
        url="https://example.com/search",
        params=[
            KeyValue(name="id", value="1"),
            KeyValue(name="keep", value="unchanged"),
        ],
        injection=InjectionPoint(
            location=InjectionLocation.URL_PARAM, name="id"
        ),
    )
    builder = RequestBuilder()

    first_trace = run_pipeline("1' AND 1=1#", [], registry)
    first = builder.build(template, first_trace.final)
    second_trace = run_pipeline(
        "2' OR 2=2#",
        [TransformConfig(name="space")],
        registry,
    )
    second = builder.build(template, second_trace.final)

    assert first.url != second.url
    assert template.params[0].value == "1"
    assert template.params[1].value == "unchanged"
    assert template.url == "https://example.com/search"
    assert parse_qsl(urlsplit(second.url).query) == [
        ("id", "2'/**/OR/**/2=2#"),
        ("keep", "unchanged"),
    ]


def test_pipeline_does_not_touch_http_transport():
    registry = build_builtin_registry()
    trace = run_pipeline(
        "1' AND 1=1#",
        [TransformConfig(name="space")],
        registry,
    )
    # Space replacement is an explicit Payload transform. HTTP transport
    # encoding only happens later in RequestBuilder.
    assert trace.final == "1'/**/AND/**/1=1#"
    assert "%20" not in trace.final
    assert "%27" not in trace.final
