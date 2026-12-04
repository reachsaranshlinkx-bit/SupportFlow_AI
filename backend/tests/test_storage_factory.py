"""Unit tests for the storage backend factory.

All tests are strictly offline: no filesystem I/O involving real storage
directories occurs; ``LocalStorage.__init__`` is patched where the real
implementation would create directories.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.services.storage.exceptions import StorageOperationError
from app.services.storage.factory import create_storage_backend
from app.services.storage.local import LocalStorage

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_settings(
    *,
    backend: str = "local",
    root: Path | None = None,
) -> MagicMock:
    """Return a minimal mock Settings object."""
    s = MagicMock()
    s.DOCUMENT_STORAGE_BACKEND = backend
    s.DOCUMENT_STORAGE_ROOT = root or Path("/tmp/sf-test-storage")
    return s


# ---------------------------------------------------------------------------
# 1. Successful local backend creation
# ---------------------------------------------------------------------------


def test_factory_returns_local_storage_for_local_backend(tmp_path: Path) -> None:
    """Factory must return a LocalStorage instance when backend is 'local'."""
    settings = _make_settings(backend="local", root=tmp_path)
    backend = create_storage_backend(settings)
    assert isinstance(backend, LocalStorage)


def test_factory_configures_correct_root(tmp_path: Path) -> None:
    """LocalStorage root must match the configured DOCUMENT_STORAGE_ROOT."""
    settings = _make_settings(backend="local", root=tmp_path)
    backend = create_storage_backend(settings)
    assert isinstance(backend, LocalStorage)
    assert backend.root == tmp_path.resolve()


def test_factory_creates_root_directory_if_absent(tmp_path: Path) -> None:
    """LocalStorage.__init__ creates the root directory when it does not exist."""
    new_root = tmp_path / "nested" / "storage"
    assert not new_root.exists()
    settings = _make_settings(backend="local", root=new_root)
    backend = create_storage_backend(settings)
    assert isinstance(backend, LocalStorage)
    assert new_root.exists()


# ---------------------------------------------------------------------------
# 2. Unsupported backend handling
# ---------------------------------------------------------------------------


def test_factory_raises_value_error_for_unsupported_backend() -> None:
    """Factory must raise ValueError for any unrecognised backend name."""
    settings = _make_settings(backend="s3")
    with pytest.raises(ValueError, match="Unsupported document storage backend: 's3'"):
        create_storage_backend(settings)


def test_factory_raises_value_error_for_gcs_backend() -> None:
    """Factory must raise ValueError for 'gcs' (not yet implemented)."""
    settings = _make_settings(backend="gcs")
    with pytest.raises(ValueError, match="Unsupported document storage backend: 'gcs'"):
        create_storage_backend(settings)


def test_factory_raises_value_error_for_empty_string_backend() -> None:
    """Factory must raise ValueError for an empty string backend name."""
    settings = _make_settings(backend="")
    with pytest.raises(ValueError, match="Unsupported document storage backend: ''"):
        create_storage_backend(settings)


# ---------------------------------------------------------------------------
# 3. Storage initialisation errors propagate from LocalStorage
# ---------------------------------------------------------------------------


def test_factory_propagates_storage_operation_error() -> None:
    """StorageOperationError from LocalStorage.__init__ must propagate unchanged."""
    settings = _make_settings(backend="local", root=Path("/tmp/sf-patched"))
    with (
        patch(
            "app.services.storage.factory.LocalStorage",
            side_effect=StorageOperationError("disk full"),
        ),
        pytest.raises(StorageOperationError, match="disk full"),
    ):
        create_storage_backend(settings)


# ---------------------------------------------------------------------------
# 4. Factory is accessible from the package __init__
# ---------------------------------------------------------------------------


def test_create_storage_backend_importable_from_package() -> None:
    """Factory must be importable directly from app.services.storage."""
    from app.services.storage import create_storage_backend as factory_fn

    assert callable(factory_fn)
    assert factory_fn is create_storage_backend
