"""SupportFlow Core Security & Cryptographic Utilities.

Provides Argon2id password hashing, constant-time verification,
and anti-timing attack verification helpers adhering to OWASP recommendations.
"""

from __future__ import annotations

import logging
from typing import Final

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

logger = logging.getLogger("supportflow.security")

# OWASP Recommended Argon2id parameters
ARGON2_TIME_COST: Final[int] = 3
ARGON2_MEMORY_COST: Final[int] = 65536  # 64 MiB
ARGON2_PARALLELISM: Final[int] = 1
ARGON2_HASH_LEN: Final[int] = 32
ARGON2_SALT_LEN: Final[int] = 16

password_hasher: Final[PasswordHasher] = PasswordHasher(
    time_cost=ARGON2_TIME_COST,
    memory_cost=ARGON2_MEMORY_COST,
    parallelism=ARGON2_PARALLELISM,
    hash_len=ARGON2_HASH_LEN,
    salt_len=ARGON2_SALT_LEN,
)

# Unusable password placeholder used for backfills and accounts without active credentials.
# Cannot authenticate against any plain password candidate.
UNUSABLE_PASSWORD_HASH: Final[str] = "$argon2id$v=19$m=65536,t=3,p=1$unusable_password_hash_placeholder"

# Lazily initialized dummy hash for constant-time dummy verification.
# Avoids expensive Argon2 hashing on module import.
_dummy_argon2_hash: str | None = None


def get_dummy_argon2_hash() -> str:
    """Return a lazily computed valid Argon2id hash for constant-time dummy verification."""
    global _dummy_argon2_hash
    if _dummy_argon2_hash is None:
        _dummy_argon2_hash = password_hasher.hash("supportflow_timing_protection_dummy_password")
    return _dummy_argon2_hash


def is_unusable_password_hash(hashed_password: str | None) -> bool:
    """Check if the hash represents an unusable password placeholder."""
    if not hashed_password or not isinstance(hashed_password, str):
        return True
    return (
        hashed_password == UNUSABLE_PASSWORD_HASH
        or hashed_password.startswith("$argon2id$v=19$m=65536,t=3,p=1$unusable_")
    )


def get_password_hash(password: str) -> str:
    """Hash a plaintext password using Argon2id.

    Args:
        password: Plaintext password to hash.

    Returns:
        Argon2id encoded hash string.

    Raises:
        TypeError: If password is not a string.
        ValueError: If password is empty.
    """
    if not isinstance(password, str):
        raise TypeError("Password must be a string")
    if not password:
        raise ValueError("Password cannot be empty")
    return password_hasher.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against an Argon2id hash.

    Args:
        plain_password: Plaintext password candidate.
        hashed_password: Argon2id encoded hash string.

    Returns:
        True if the password matches, False otherwise.
    """
    if not isinstance(plain_password, str) or not isinstance(hashed_password, str):
        return False
    if not plain_password or not hashed_password:
        return False
    if is_unusable_password_hash(hashed_password):
        return False

    try:
        return password_hasher.verify(hashed_password, plain_password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False
    except Exception as exc:
        logger.warning("Unexpected error during password verification: %s", type(exc).__name__)
        return False


def verify_password_timing_safe(plain_password: str, hashed_password: str | None) -> bool:
    """Verify password with constant-time defense against user enumeration.

    Ensures missing password hashes, unusable password placeholders, and
    malformed stored hashes all trigger dummy Argon2 verification before
    returning False, consuming identical CPU/wall-clock time.

    Args:
        plain_password: Plaintext password candidate.
        hashed_password: The actual stored hash or None if user does not exist.

    Returns:
        True if the password matches the actual stored hash, False otherwise.
    """
    dummy_hash = get_dummy_argon2_hash()
    safe_candidate = plain_password if (isinstance(plain_password, str) and plain_password) else "dummy"

    # Case 1: Missing or non-string hash
    if not hashed_password or not isinstance(hashed_password, str):
        try:
            password_hasher.verify(dummy_hash, safe_candidate)
        except Exception:
            pass
        return False

    # Case 2: Unusable placeholder hash (cannot authenticate)
    if is_unusable_password_hash(hashed_password):
        try:
            password_hasher.verify(dummy_hash, safe_candidate)
        except Exception:
            pass
        return False

    # Case 3: Obvious malformed hash (does not start with $argon2id$)
    if not hashed_password.startswith("$argon2id$"):
        try:
            password_hasher.verify(dummy_hash, safe_candidate)
        except Exception:
            pass
        return False

    # Case 4: Standard verification attempt
    try:
        return password_hasher.verify(hashed_password, safe_candidate)
    except VerifyMismatchError:
        return False
    except (InvalidHashError, VerificationError):
        # Corrupted/invalid hash parameters; run dummy verify to consume time
        try:
            password_hasher.verify(dummy_hash, safe_candidate)
        except Exception:
            pass
        return False
    except Exception as exc:
        logger.warning("Unexpected error during timing-safe password verification: %s", type(exc).__name__)
        try:
            password_hasher.verify(dummy_hash, safe_candidate)
        except Exception:
            pass
        return False


def needs_rehash(hashed_password: str) -> bool:
    """Check if the given hash requires rehashing with updated Argon2 parameters.

    Args:
        hashed_password: Argon2id encoded hash string.

    Returns:
        True if hash was computed with older/different parameters.
    """
    if not isinstance(hashed_password, str) or not hashed_password:
        return True
    if is_unusable_password_hash(hashed_password):
        return True
    try:
        return password_hasher.check_needs_rehash(hashed_password)
    except Exception:
        return True
