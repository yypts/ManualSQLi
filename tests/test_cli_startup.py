from __future__ import annotations

from core.request import RequestBuilder
from main import _startup_template


def test_raw_file_preserves_crlf_body(tmp_path):
    raw_file = tmp_path / "raw.txt"
    raw_file.write_bytes(
        b"POST /raw HTTP/1.1\r\n"
        b"Host: example.com\r\n"
        b"Content-Type: text/plain\r\n"
        b"\r\n"
        b"line1\r\nline2\r\n{{INJECT}}\r\n"
    )
    template = _startup_template(
        url=None,
        method="GET",
        inject=None,
        raw_file=raw_file,
        marker="{{INJECT}}",
        scheme="https",
        headers=[],
        cookies=[],
    )
    assert template is not None
    assert "\r\n" in template.raw_request
    prepared = RequestBuilder().build(template, "payload")
    assert prepared.body_text == "line1\r\nline2\r\npayload\r\n"
    assert prepared.content.count(b"\r\n") == 3


def test_raw_file_rejects_headers_combined_with_raw_mode(tmp_path):
    raw_file = tmp_path / "raw.txt"
    raw_file.write_bytes(b"GET / HTTP/1.1\r\nHost: example.com\r\n\r\n{{INJECT}}")
    try:
        _startup_template(
            url=None,
            method="GET",
            inject=None,
            raw_file=raw_file,
            marker="{{INJECT}}",
            scheme="https",
            headers=["X-Test: yes"],
            cookies=[],
        )
    except ValueError as exc:
        assert "--header" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("raw file and header were accepted together")
