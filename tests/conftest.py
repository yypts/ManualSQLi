from __future__ import annotations

import pytest

from config.settings import Settings
from transforms import build_builtin_registry


@pytest.fixture
def registry():
    return build_builtin_registry()


@pytest.fixture
def settings(tmp_path):
    return Settings(
        history_db=str(tmp_path / "history.db"),
        custom_rules_dir=str(tmp_path / "transforms"),
        timeout=5.0,
    )
