"""Exceptions for the document storage subsystem."""


class StorageError(Exception):
    """Base exception for storage-related failures."""


class InvalidStorageKeyError(StorageError, ValueError):
    """Raised when a storage key is invalid or unsafe."""


class ObjectAlreadyExistsError(StorageError, FileExistsError):
    """Raised when attempting to overwrite an existing object."""


class ObjectNotFoundError(StorageError, FileNotFoundError):
    """Raised when a requested storage object does not exist."""


class StorageLimitExceededError(StorageError, ValueError):
    """Raised when an object exceeds its configured size limit."""


class StorageIntegrityError(StorageError):
    """Raised when stored object integrity verification fails."""


class StorageOperationError(StorageError):
    """Raised when a storage operation fails."""
