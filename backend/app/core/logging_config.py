"""Shared logging configuration for SupportFlow processes."""

import logging


def configure_logging(*, debug: bool = False) -> None:
    """Configure consistent console logging across application processes."""

    logging.basicConfig(
        level=logging.DEBUG if debug else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
