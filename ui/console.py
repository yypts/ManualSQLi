"""Shared Rich console object."""

from __future__ import annotations

from rich.console import Console

# highlight=False prevents Rich from styling arbitrary substrings inside table
# cells; user payloads and HTTP bodies should be printed as data, not markup.
console = Console(highlight=False, soft_wrap=False)
