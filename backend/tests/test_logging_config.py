"""Tests for shared application logging configuration."""

import logging
from unittest.mock import Mock

import pytest

from app.core.logging_config import configure_logging

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("debug", "expected_level"),
    [
        (False, logging.INFO),
        (True, logging.DEBUG),
    ],
)
def test_configure_logging_sets_expected_level(
    monkeypatch: pytest.MonkeyPatch,
    debug: bool,
    expected_level: int,
) -> None:
    basic_config_mock = Mock()

    monkeypatch.setattr(
        logging,
        "basicConfig",
        basic_config_mock,
    )

    configure_logging(debug=debug)

    basic_config_mock.assert_called_once_with(
        level=expected_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
