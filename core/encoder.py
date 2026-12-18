"""HTTP transport encoding helpers.

Payload transforms (``transforms/``) alter the SQL string itself. This module
only makes the final string safe for a particular HTTP carrier: query string,
form body, etc.

Policy for query/form components: encode every byte that is unsafe in that
component while preserving already valid ``%XX`` sequences. This means a
payload produced by a URL-encoding transform is put on the wire once rather
than being encoded a second time. A literal percent sign that is not followed
by two hexadecimal digits is encoded as ``%25``.
"""

from __future__ import annotations

from urllib.parse import quote

_HEX_DIGITS = frozenset("0123456789abcdefABCDEF")
_SAFE_CHARS = "-._~"


def _has_escape(value: str, index: int) -> bool:
    return (
        value[index] == "%"
        and index + 2 < len(value)
        and value[index + 1] in _HEX_DIGITS
        and value[index + 2] in _HEX_DIGITS
    )


def _encode_component(value: str, preserve_escapes: bool, space_as_plus: bool) -> str:
    if not isinstance(value, str):
        value = str(value)
    output: list[str] = []
    index = 0
    while index < len(value):
        char = value[index]
        if preserve_escapes and _has_escape(value, index):
            output.append(value[index : index + 3])
            index += 3
            continue
        if char == " " and space_as_plus:
            output.append("+")
        else:
            # Alphanumerics and RFC 3986 unreserved characters are unchanged;
            # everything else (including non-ASCII UTF-8 bytes) is %XX.
            output.append(quote(char, safe=_SAFE_CHARS))
        index += 1
    return "".join(output)


def encode_uri_component(value: str, *, preserve_escapes: bool = True) -> str:
    """Encode one URL query/path component. Spaces become ``%20``."""

    return _encode_component(value, preserve_escapes, space_as_plus=False)


def encode_form_component(value: str, *, preserve_escapes: bool = True) -> str:
    """Encode one application/x-www-form-urlencoded component. Space -> ``+``."""

    return _encode_component(value, preserve_escapes, space_as_plus=True)
