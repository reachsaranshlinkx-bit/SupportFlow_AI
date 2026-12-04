"""Storage backend factory.

Constructs the configured storage backend from application settings.
Currently supports only the ``local`` filesystem backend.
"""

from app.core.config import Settings
from app.services.storage.base import StorageBackend
from app.services.storage.local import LocalStorage


def create_storage_backend(settings: Settings) -> StorageBackend:
    """Instantiate and return the configured storage backend.

    Parameters
    ----------
    settings:
        Application settings instance; must expose ``DOCUMENT_STORAGE_BACKEND``
        (``str``) and ``DOCUMENT_STORAGE_ROOT`` (``pathlib.Path``).

    Returns
    -------
    StorageBackend
        A ready-to-use storage backend instance.

    Raises
    ------
    ValueError
        When ``DOCUMENT_STORAGE_BACKEND`` names an unsupported provider.  This
        is a belt-and-suspenders guard: ``Settings`` already validates the value
        at construction time, but explicit rejection here makes the factory
        independently self-documenting and prevents silent errors if the
        factory is ever called with a hand-crafted settings object.
    StorageOperationError
        When the local backend cannot initialise its root directory (propagated
        unchanged from ``LocalStorage.__init__``).
    """
    backend = settings.DOCUMENT_STORAGE_BACKEND

    if backend == "local":
        return LocalStorage(root=settings.DOCUMENT_STORAGE_ROOT)

    raise ValueError(
        f"Unsupported document storage backend: '{backend}'. "
        "Only 'local' is currently implemented."
    )
