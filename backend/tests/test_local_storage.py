"""Unit tests for private local document storage."""

import hashlib
from types import SimpleNamespace
from uuid import uuid4

import pytest

import app.services.storage.local as local_module
from app.services.storage import LocalStorage
from app.services.storage.exceptions import (
    InvalidStorageKeyError,
    ObjectAlreadyExistsError,
    ObjectNotFoundError,
    StorageLimitExceededError,
)


async def byte_stream(*chunks: bytes):
    """Yield byte chunks asynchronously."""
    for chunk in chunks:
        yield chunk


async def broken_stream():
    """Simulate an interrupted input stream."""
    yield b"partial-content"
    raise RuntimeError("Simulated stream failure")


async def read_all(storage: LocalStorage, key: str) -> bytes:
    """Collect a stored object for assertions."""
    result = bytearray()

    async for chunk in storage.open_read(key):
        result.extend(chunk)

    return bytes(result)


@pytest.fixture
def storage(tmp_path):
    """Provide isolated temporary local storage."""
    return LocalStorage(tmp_path / "private-storage")


@pytest.mark.asyncio
async def test_put_stores_bytes_and_calculates_metadata(storage):
    content = b"SupportFlow secure document storage"

    metadata = await storage.put(
        byte_stream(content[:10], content[10:]),
        namespace="knowledge",
    )

    assert metadata.size_bytes == len(content)
    assert metadata.sha256 == hashlib.sha256(content).hexdigest()
    assert metadata.storage_key.startswith("knowledge/")

    stored_path = storage.root / metadata.storage_key
    assert stored_path.read_bytes() == content


@pytest.mark.asyncio
async def test_put_accepts_empty_stream(storage):
    metadata = await storage.put(
        byte_stream(),
        namespace="knowledge",
    )

    assert metadata.size_bytes == 0
    assert metadata.sha256 == hashlib.sha256(b"").hexdigest()
    assert await storage.exists(metadata.storage_key)


@pytest.mark.asyncio
async def test_read_returns_bounded_chunks(storage):
    content = b"0123456789abcdef"

    metadata = await storage.put(
        byte_stream(content),
        namespace="knowledge",
    )

    chunks = [
        chunk
        async for chunk in storage.open_read(
            metadata.storage_key,
            chunk_size=4,
        )
    ]

    assert b"".join(chunks) == content
    assert all(len(chunk) <= 4 for chunk in chunks)
    assert len(chunks) == 4


@pytest.mark.asyncio
async def test_read_missing_object_raises(storage):
    key = "knowledge/" + ("a" * 32)

    with pytest.raises(ObjectNotFoundError):
        await read_all(storage, key)


@pytest.mark.asyncio
async def test_delete_and_exists(storage):
    metadata = await storage.put(
        byte_stream(b"temporary content"),
        namespace="knowledge",
    )

    assert await storage.exists(metadata.storage_key)

    await storage.delete(metadata.storage_key)

    assert not await storage.exists(metadata.storage_key)


@pytest.mark.asyncio
async def test_delete_missing_object_raises(storage):
    key = "knowledge/" + ("b" * 32)

    with pytest.raises(ObjectNotFoundError):
        await storage.delete(key)


@pytest.mark.asyncio
async def test_size_limit_rejects_excessive_stream(storage):
    namespace_dir = storage.root / "knowledge"

    with pytest.raises(StorageLimitExceededError):
        await storage.put(
            byte_stream(b"12345", b"67890"),
            namespace="knowledge",
            max_bytes=8,
        )

    assert list(namespace_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_zero_size_limit_accepts_empty_stream(storage):
    metadata = await storage.put(
        byte_stream(),
        namespace="knowledge",
        max_bytes=0,
    )

    assert metadata.size_bytes == 0


@pytest.mark.asyncio
async def test_negative_size_limit_is_rejected(storage):
    with pytest.raises(ValueError, match="max_bytes"):
        await storage.put(
            byte_stream(b"content"),
            namespace="knowledge",
            max_bytes=-1,
        )


@pytest.mark.asyncio
async def test_non_integer_size_limit_is_rejected(storage):
    with pytest.raises(ValueError, match="max_bytes"):
        await storage.put(
            byte_stream(b"content"),
            namespace="knowledge",
            max_bytes=1.5,  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_boolean_size_limit_is_rejected(storage):
    with pytest.raises(ValueError, match="max_bytes"):
        await storage.put(
            byte_stream(b"content"),
            namespace="knowledge",
            max_bytes=True,
        )


@pytest.mark.asyncio
async def test_non_bytes_stream_is_rejected_and_cleaned(storage):
    namespace_dir = storage.root / "knowledge"

    with pytest.raises(TypeError, match="must yield bytes"):
        await storage.put(
            byte_stream("not bytes"),  # type: ignore[arg-type]
            namespace="knowledge",
        )

    assert list(namespace_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_failed_stream_is_cleaned(storage):
    namespace_dir = storage.root / "knowledge"

    with pytest.raises(RuntimeError, match="Simulated stream failure"):
        await storage.put(
            broken_stream(),
            namespace="knowledge",
        )

    assert list(namespace_dir.iterdir()) == []


@pytest.mark.asyncio
async def test_duplicate_storage_key_does_not_overwrite(
    storage,
    monkeypatch,
):
    fixed_id = "c" * 32

    monkeypatch.setattr(
        local_module.uuid,
        "uuid4",
        lambda: SimpleNamespace(hex=fixed_id),
    )

    first = await storage.put(
        byte_stream(b"original"),
        namespace="knowledge",
    )

    with pytest.raises(ObjectAlreadyExistsError):
        await storage.put(
            byte_stream(b"replacement"),
            namespace="knowledge",
        )

    assert await read_all(storage, first.storage_key) == b"original"

    namespace_dir = storage.root / "knowledge"
    assert len(list(namespace_dir.iterdir())) == 1


@pytest.mark.parametrize(
    "key",
    [
        "../outside/" + ("a" * 32),
        "/absolute/" + ("a" * 32),
        "knowledge\\\\" + ("a" * 32),
        "knowledge/../" + ("a" * 32),
        "knowledge/",
        "knowledge/" + "invalid",
        "knowledge/" + ("A" * 32),
        "",
    ],
)
@pytest.mark.asyncio
async def test_invalid_storage_keys_are_rejected(storage, key):
    with pytest.raises(InvalidStorageKeyError):
        await storage.exists(key)


@pytest.mark.parametrize(
    "namespace",
    [
        "",
        "../outside",
        "Knowledge",
        "knowledge/test",
        "knowledge\\\\test",
        "knowledge.test",
        "a" * 65,
    ],
)
@pytest.mark.asyncio
async def test_invalid_namespaces_are_rejected(storage, namespace):
    with pytest.raises(InvalidStorageKeyError):
        await storage.put(
            byte_stream(b"content"),
            namespace=namespace,
        )


@pytest.mark.asyncio
async def test_invalid_read_chunk_size_is_rejected(storage):
    metadata = await storage.put(
        byte_stream(b"content"),
        namespace="knowledge",
    )

    with pytest.raises(ValueError, match="chunk_size"):
        storage.open_read(metadata.storage_key, chunk_size=0)


@pytest.mark.asyncio
async def test_namespace_symlink_escape_is_rejected(storage, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()

    namespace_link = storage.root / "knowledge"

    try:
        namespace_link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Directory symlinks unavailable: {exc}")

    key = "knowledge/" + ("d" * 32)

    with pytest.raises(InvalidStorageKeyError):
        await storage.exists(key)


@pytest.mark.asyncio
async def test_object_symlink_escape_is_rejected(storage, tmp_path):
    namespace_dir = storage.root / "knowledge"
    namespace_dir.mkdir()

    outside_file = tmp_path / "outside.txt"
    outside_file.write_text("outside content", encoding="utf-8")

    object_id = "e" * 32
    object_link = namespace_dir / object_id
    key = f"knowledge/{object_id}"

    try:
        object_link.symlink_to(outside_file)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"File symlinks unavailable: {exc}")

    with pytest.raises(InvalidStorageKeyError):
        await storage.exists(key)

    with pytest.raises(InvalidStorageKeyError):
        await read_all(storage, key)

    with pytest.raises(InvalidStorageKeyError):
        await storage.delete(key)

    assert outside_file.read_text(encoding="utf-8") == "outside content"


@pytest.mark.asyncio
async def test_put_uses_preallocated_storage_key(tmp_path):
    storage = LocalStorage(root=tmp_path / "private-documents")

    expected_key = f"knowledge-documents/{uuid4().hex}"
    content = b"preallocated storage key test"

    async def chunks():
        yield content

    metadata = await storage.put(
        chunks(),
        namespace="knowledge-documents",
        storage_key=expected_key,
    )

    assert metadata.storage_key == expected_key
    assert metadata.size_bytes == len(content)
    assert await storage.exists(expected_key)

    stored_chunks = [chunk async for chunk in storage.open_read(expected_key)]
    assert b"".join(stored_chunks) == content
