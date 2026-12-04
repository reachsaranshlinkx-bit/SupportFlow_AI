"""Provider-independent storage contracts."""

from abc import ABC, abstractmethod
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class StoredObjectMetadata:
    """Metadata calculated from the actual stored object."""

    storage_key: str
    size_bytes: int
    sha256: str


class StorageBackend(ABC):
    """Abstract interface for private document storage providers."""

    @abstractmethod
    async def put(
        self,
        chunks: AsyncIterable[bytes],
        *,
        namespace: str,
        storage_key: str | None = None,
        max_bytes: int | None = None,
    ) -> StoredObjectMetadata:
        """Store a streamed object using a server-generated storage key.

        If storage_key is provided, the implementation must use that exact
        validated key and must never overwrite an existing object.

        If storage_key is omitted, the implementation may generate a new key.

        The implementation must calculate the actual byte count and SHA-256
        while consuming the stream.
        """

    @abstractmethod
    def open_read(
        self,
        storage_key: str,
        *,
        chunk_size: int = 1024 * 1024,
    ) -> AsyncIterator[bytes]:
        """Return an asynchronous iterator over an object's bytes."""

    @abstractmethod
    async def delete(self, storage_key: str) -> None:
        """Delete an existing stored object."""

    @abstractmethod
    async def exists(self, storage_key: str) -> bool:
        """Check whether a stored object exists."""
