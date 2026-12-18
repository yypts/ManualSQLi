from __future__ import annotations

from core.encoder import encode_form_component, encode_uri_component


def test_uri_component_encodes_utf8_and_reserved_characters():
    value = "a b&c=中'#"
    assert (
        encode_uri_component(value)
        == "a%20b%26c%3D%E4%B8%AD%27%23"
    )


def test_form_component_uses_plus_for_space():
    assert (
        encode_form_component("a b&c=中文")
        == "a+b%26c%3D%E4%B8%AD%E6%96%87"
    )


def test_existing_percent_escapes_are_preserved():
    pre_encoded = "1%27%20AND%201%3D1%23"
    assert encode_uri_component(pre_encoded) == pre_encoded
    assert encode_form_component(pre_encoded) == pre_encoded
    assert encode_uri_component("%2f%2F") == "%2f%2F"


def test_invalid_percent_is_encoded():
    assert encode_uri_component("50% off") == "50%25%20off"
    assert encode_form_component("50% off") == "50%25+off"


def test_strict_mode_encodes_percent_even_in_valid_escapes():
    assert (
        encode_uri_component("1%27", preserve_escapes=False)
        == "1%2527"
    )
    assert (
        encode_form_component("a b%27", preserve_escapes=False)
        == "a+b%2527"
    )


def test_url_encoded_payload_is_not_double_encoded_by_transport():
    encoded = "1%27%20AND%201%3D1%23"
    assert encode_uri_component(encoded) == encoded
    assert encode_uri_component(encoded, preserve_escapes=False) == (
        "1%2527%2520AND%25201%253D1%2523"
    )


def test_encoders_leave_unreserved_characters_alone():
    assert encode_uri_component("AZaz09-._~") == "AZaz09-._~"
    assert encode_form_component("AZaz09-._~") == "AZaz09-._~"
