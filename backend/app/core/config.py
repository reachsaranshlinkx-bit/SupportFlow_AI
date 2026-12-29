import ipaddress
import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from pydantic import (
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

BACKEND_ROOT = Path(__file__).resolve().parents[2]

DISALLOWED_PRODUCTION_DATABASES: Final[frozenset[str]] = frozenset(
    {
        "supportflow_dev",
        "supportflow_test",
        "supportflow_migration_test",
        "postgres",
        "template0",
        "template1",
    }
)

INSECURE_OR_PLACEHOLDER_PASSWORDS: Final[frozenset[str]] = frozenset(
    {
        "postgres",
        "local-development-only-change-this",
        "change-this",
        "password",
        "admin",
        "root",
        "your-password-here",
        "placeholder",
        "123456",
        "secret",
    }
)

INSECURE_OR_PLACEHOLDER_SECRETS: Final[frozenset[str]] = frozenset(
    {
        "local-development-jwt-secret-key-change-this-in-production-min32chars",
        "secret",
        "changeme",
        "change-this",
        "jwt-secret",
        "password",
        "admin",
        "placeholder",
        "your-jwt-secret-here",
        "12345678901234567890123456789012",
        "test-secret-key-change-in-production",
        "your-secret-key",
        "default-secret-key",
    }
)

ALLOWED_JWT_ALGORITHMS: Final[frozenset[str]] = frozenset(
    {
        "HS256",
        "HS384",
        "HS512",
    }
)

ALLOWED_PLATFORM_OIDC_ALGORITHMS: Final[frozenset[str]] = frozenset(
    {
        "RS256",
        "RS384",
        "RS512",
        "PS256",
        "PS384",
        "PS512",
        "ES256",
        "ES384",
        "ES512",
        "EdDSA",
    }
)


class Settings(BaseSettings):
    """Application settings using Pydantic Settings (Pydantic v2)."""

    PROJECT_NAME: str = "SupportFlow AI API"
    SERVICE_NAME: str = "supportflow-api"
    VERSION: str = "0.1.0"
    API_V1_STR: str = "/api/v1"
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    BACKEND_CORS_ORIGINS: list[str] = ["http://localhost:3000"]

    # Database Settings
    POSTGRES_SERVER: str = "localhost"
    POSTGRES_PORT: int = 5433
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "postgres"
    POSTGRES_DB: str = "supportflow_dev"
    POSTGRES_SSL_MODE: str = "disable"
    DATABASE_URL: str | None = None
    MIGRATION_DATABASE_URL: str | None = None

    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 5
    DB_POOL_RECYCLE: int = 1800
    DB_ECHO: bool = False

    # JWT & Session Authentication Settings
    JWT_SECRET_KEY: str = (
        "local-development-jwt-secret-key-change-this-in-production-min32chars"
    )
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    JWT_ISSUER: str = "supportflow"
    JWT_AUDIENCE: str = "supportflow:api"

    # Platform Operator OIDC Authentication Settings
    PLATFORM_OIDC_ENABLED: bool = False

    PLATFORM_OIDC_ISSUER: str | None = None
    PLATFORM_OIDC_AUDIENCE: str | None = None
    PLATFORM_OIDC_CLIENT_ID: str | None = None

    # First Platform Operator Bootstrap

    # Dedicated public Native application Client ID for CLI Device Authorization.
    # The CLI uses this as its isolated PLATFORM_OIDC_CLIENT_ID.
    PLATFORM_OPERATOR_BOOTSTRAP_CLIENT_ID: str | None = None

    # Authorization secret for the one-time bootstrap CLI.
    PLATFORM_OPERATOR_BOOTSTRAP_SECRET: SecretStr | None = None

    # Additional explicitly trusted HTTPS origins for provider JWKS endpoints.
    # The configured issuer origin is trusted automatically.
    PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS: tuple[str, ...] = ()

    PLATFORM_OIDC_ALLOWED_ALGORITHMS: tuple[str, ...] = ("RS256",)

    PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS: float = 5.0
    PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS: int = 300
    PLATFORM_OIDC_CLOCK_SKEW_SECONDS: int = 30

    # Redis & Rate Limiting Settings
    REDIS_URL: str = "redis://127.0.0.1:6379/0"
    REDIS_SOCKET_TIMEOUT: float = 1.0
    REDIS_CONNECT_TIMEOUT: float = 1.0

    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_FAIL_OPEN: bool = True

    # Document Storage Settings
    DOCUMENT_STORAGE_BACKEND: str = "local"

    DOCUMENT_STORAGE_ROOT: Path = BACKEND_ROOT / "var" / "private-documents"

    DOCUMENT_STORAGE_MAX_FILE_BYTES: int = 25 * 1024 * 1024

    # Upload Lease & Recovery Worker Settings
    UPLOAD_LEASE_SECONDS: int = 120
    UPLOAD_HEARTBEAT_INTERVAL_SECONDS: int = 30
    UPLOAD_RECOVERY_BATCH_SIZE: int = 50
    UPLOAD_RECOVERY_LEASE_SECONDS: int = 120
    UPLOAD_RECOVERY_HEARTBEAT_INTERVAL_SECONDS: int = 30
    UPLOAD_RECOVERY_PREPARED_GRACE_SECONDS: int = 300
    UPLOAD_RECOVERY_STORED_GRACE_SECONDS: int = 300
    UPLOAD_RECOVERY_MAX_ATTEMPTS: int = 5
    UPLOAD_RECOVERY_BASE_BACKOFF_SECONDS: int = 30
    UPLOAD_RECOVERY_MAX_BACKOFF_SECONDS: int = 1800

    # Upload Archive Lease Settings
    UPLOAD_ARCHIVE_LEASE_SECONDS: int = 120
    UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS: int = 30
    UPLOAD_ARCHIVE_MAX_BYTES: int = 50 * 1024 * 1024
    UPLOAD_ARCHIVE_MAX_ATTEMPTS: int = 5
    UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS: int = 30
    UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS: int = 1800
    UPLOAD_ARCHIVE_VERIFICATION_MAX_ATTEMPTS: int = 5
    UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS: int = 30
    UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS: int = 1800
    # Upload Archive Worker Settings
    UPLOAD_ARCHIVE_SELECTION_ENABLED: bool = False
    UPLOAD_ARCHIVE_RESTORATION_ENABLED: bool = False
    UPLOAD_ARCHIVE_RETENTION_DAYS: int | None = None
    UPLOAD_ARCHIVE_SELECTION_BATCH_SIZE: int = 100
    UPLOAD_ARCHIVE_WORKER_POLL_INTERVAL_SECONDS: int = 30
    # Upload Archive Source-Operation Purge Settings (disabled by default)
    UPLOAD_ARCHIVE_PURGE_ENABLED: bool = False
    UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS: int | None = None
    UPLOAD_ARCHIVE_PURGE_BATCH_SIZE: int = 100

    # Knowledge Ingestion Worker Settings
    KNOWLEDGE_INGESTION_WORKER_POLL_INTERVAL_SECONDS: int = 30
    KNOWLEDGE_INGESTION_LEASE_SECONDS: int = 120
    KNOWLEDGE_INGESTION_HEARTBEAT_INTERVAL_SECONDS: int = 30
    KNOWLEDGE_INGESTION_MAX_ATTEMPTS: int = 5
    KNOWLEDGE_INGESTION_BASE_BACKOFF_SECONDS: int = 30
    KNOWLEDGE_INGESTION_MAX_BACKOFF_SECONDS: int = 1800
    KNOWLEDGE_INGESTION_RECOVERY_BATCH_SIZE: int = 50

    # OpenAI & Knowledge Embedding Settings
    OPENAI_API_KEY: SecretStr | None = None
    OPENAI_EMBEDDING_MODEL: str = "text-embedding-3-small"
    OPENAI_EMBEDDING_DIMENSIONS: int = 1536
    OPENAI_EMBEDDING_TIMEOUT_SECONDS: float = 30.0
    OPENAI_EMBEDDING_BATCH_SIZE: int = 64

    # Knowledge Chunking & Extraction Settings
    KNOWLEDGE_CHUNK_MAX_TOKENS: int = 600
    KNOWLEDGE_CHUNK_OVERLAP_TOKENS: int = 80
    KNOWLEDGE_MAX_EXTRACTED_CHARS: int = 5_000_000

    # Knowledge RAG & Retrieval Settings
    OPENAI_CHAT_MODEL: str = "gpt-6-luna"
    OPENAI_CHAT_TIMEOUT_SECONDS: float = 60.0
    KNOWLEDGE_RAG_MAX_CONTEXT_TOKENS: int = 3000
    KNOWLEDGE_RETRIEVAL_TOP_K: int = 8
    KNOWLEDGE_RETRIEVAL_MAX_TOP_K: int = 20
    # Provisional starting relevance threshold; tune against production evals.
    KNOWLEDGE_RETRIEVAL_MIN_SIMILARITY: float = 0.35

    # Trusted proxy IP/CIDR list for X-Forwarded-For resolution.
    # Defaults strictly to local loopback. In production, configure the exact IP/CIDR
    # of trusted ingress/reverse proxies; broad private networks must not be trusted blindly.
    RATE_LIMIT_TRUSTED_PROXIES: list[str] = [
        "127.0.0.1",
        "::1",
    ]

    # Route Rate Limit Defaults: tuple[int, int] as (max_requests, window_seconds)
    RATE_LIMIT_LOGIN_IP: tuple[int, int] = (10, 60)
    RATE_LIMIT_LOGIN_ACCOUNT: tuple[int, int] = (5, 900)
    RATE_LIMIT_REGISTER_IP: tuple[int, int] = (5, 60)
    RATE_LIMIT_REFRESH_IP: tuple[int, int] = (30, 60)
    RATE_LIMIT_DEFAULT_IP: tuple[int, int] = (100, 60)

    @field_validator("DOCUMENT_STORAGE_BACKEND")
    @classmethod
    def validate_document_storage_backend(cls, value: str) -> str:
        """Allow only implemented storage providers."""
        if not isinstance(value, str):
            raise ValueError(  # noqa: TRY004
                "DOCUMENT_STORAGE_BACKEND must be a string."
            )

        normalized = value.strip().lower()

        if normalized != "local":
            raise ValueError(
                "Only the local document storage backend is currently supported."
            )

        return normalized

    @field_validator("PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS")
    @classmethod
    def validate_platform_oidc_allowed_jwks_origins(
        cls,
        value: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Validate and normalize explicitly trusted JWKS HTTPS origins."""

        normalized: list[str] = []

        for origin in value:
            if (
                not isinstance(origin, str)
                or not origin
                or origin != origin.strip()
                or any(character.isspace() for character in origin)
                or "\\" in origin
                or "?" in origin
                or "#" in origin
            ):
                raise ValueError(
                    "PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS contains an invalid origin."
                )

            try:
                parsed = urlsplit(origin)
                hostname = parsed.hostname
                port = parsed.port
            except ValueError as exc:
                raise ValueError(
                    "PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS must contain valid HTTPS origins."
                ) from exc

            if (
                parsed.scheme != "https"
                or not parsed.netloc
                or not hostname
                or port == 0
                or parsed.username is not None
                or parsed.password is not None
                or parsed.path not in ("", "/")
                or parsed.query
                or parsed.fragment
            ):
                raise ValueError(
                    "Each allowed JWKS origin must be an HTTPS origin "
                    "without credentials, paths, queries, or fragments."
                )

            display_host = f"[{hostname}]" if ":" in hostname else hostname

            normalized_origin = f"https://{display_host}"

            if port is not None and port != 443:
                normalized_origin += f":{port}"

            normalized_origin = normalized_origin.lower()

            if normalized_origin in normalized:
                raise ValueError(
                    "PLATFORM_OIDC_ALLOWED_JWKS_ORIGINS must not contain duplicates."
                )

            normalized.append(normalized_origin)

        return tuple(normalized)

    @field_validator("DOCUMENT_STORAGE_ROOT", mode="before")
    @classmethod
    def validate_document_storage_root(cls, value: Any) -> Path:
        """Normalize document storage root to an absolute backend path."""
        if not isinstance(value, (str, Path)):
            raise ValueError(  # noqa: TRY004
                "DOCUMENT_STORAGE_ROOT must be a valid filesystem path."
            )

        raw_path = str(value).strip()

        if not raw_path:
            raise ValueError("DOCUMENT_STORAGE_ROOT must not be empty.")

        path = Path(raw_path).expanduser()

        if not path.is_absolute():
            path = BACKEND_ROOT / path

        return path

    @field_validator("DOCUMENT_STORAGE_MAX_FILE_BYTES", mode="before")
    @classmethod
    def validate_document_storage_max_file_bytes(cls, value: Any) -> int:
        """Require a positive integer upload limit."""
        if isinstance(value, bool):
            raise ValueError(  # noqa: TRY004
                "DOCUMENT_STORAGE_MAX_FILE_BYTES must be a positive integer."
            )

        if isinstance(value, int):
            parsed = value
        elif isinstance(value, str) and value.strip().isdecimal():
            parsed = int(value.strip())
        else:
            raise ValueError(
                "DOCUMENT_STORAGE_MAX_FILE_BYTES must be a positive integer."
            )

        if parsed <= 0:
            raise ValueError(
                "DOCUMENT_STORAGE_MAX_FILE_BYTES must be greater than zero."
            )

        return parsed

        return parsed

    @field_validator(
        "UPLOAD_LEASE_SECONDS",
        "UPLOAD_HEARTBEAT_INTERVAL_SECONDS",
        "UPLOAD_RECOVERY_BATCH_SIZE",
        "UPLOAD_RECOVERY_LEASE_SECONDS",
        "UPLOAD_RECOVERY_HEARTBEAT_INTERVAL_SECONDS",
        "UPLOAD_RECOVERY_MAX_ATTEMPTS",
        "UPLOAD_RECOVERY_BASE_BACKOFF_SECONDS",
        "UPLOAD_RECOVERY_MAX_BACKOFF_SECONDS",
        "UPLOAD_ARCHIVE_LEASE_SECONDS",
        "UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS",
        "UPLOAD_ARCHIVE_MAX_BYTES",
        "UPLOAD_ARCHIVE_MAX_ATTEMPTS",
        "UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS",
        "UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS",
        "UPLOAD_ARCHIVE_VERIFICATION_MAX_ATTEMPTS",
        "UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS",
        "UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS",
        "KNOWLEDGE_INGESTION_WORKER_POLL_INTERVAL_SECONDS",
        "KNOWLEDGE_INGESTION_LEASE_SECONDS",
        "KNOWLEDGE_INGESTION_HEARTBEAT_INTERVAL_SECONDS",
        "KNOWLEDGE_INGESTION_MAX_ATTEMPTS",
        "KNOWLEDGE_INGESTION_BASE_BACKOFF_SECONDS",
        "KNOWLEDGE_INGESTION_MAX_BACKOFF_SECONDS",
        "KNOWLEDGE_INGESTION_RECOVERY_BATCH_SIZE",
        "OPENAI_EMBEDDING_DIMENSIONS",
        "OPENAI_EMBEDDING_BATCH_SIZE",
        "KNOWLEDGE_CHUNK_MAX_TOKENS",
        "KNOWLEDGE_MAX_EXTRACTED_CHARS",
        "KNOWLEDGE_RAG_MAX_CONTEXT_TOKENS",
        "KNOWLEDGE_RETRIEVAL_TOP_K",
        "KNOWLEDGE_RETRIEVAL_MAX_TOP_K",
        mode="before",
    )
    @classmethod
    def validate_positive_recovery_int(cls, v: Any, info: ValidationInfo) -> int:
        if isinstance(v, bool):
            raise ValueError(  # noqa: TRY004
                f"{info.field_name} must be a positive integer, got {v}."
            )
        if isinstance(v, int):
            parsed = v
        elif isinstance(v, str) and v.strip().isdecimal():
            parsed = int(v.strip())
        else:
            raise ValueError(f"{info.field_name} must be a positive integer, got {v}.")
        if parsed <= 0:
            raise ValueError(
                f"{info.field_name} must be a positive integer, got {parsed}."
            )
        return parsed

    @field_validator(
        "UPLOAD_RECOVERY_PREPARED_GRACE_SECONDS",
        "UPLOAD_RECOVERY_STORED_GRACE_SECONDS",
        "KNOWLEDGE_CHUNK_OVERLAP_TOKENS",
        mode="before",
    )
    @classmethod
    def validate_non_negative_recovery_int(cls, v: Any, info: ValidationInfo) -> int:
        if isinstance(v, bool):
            raise ValueError(  # noqa: TRY004
                f"{info.field_name} must be a non-negative integer, got {v}."
            )
        if isinstance(v, int):
            parsed = v
        elif isinstance(v, str) and v.strip().isdecimal():
            parsed = int(v.strip())
        else:
            raise ValueError(
                f"{info.field_name} must be a non-negative integer, got {v}."
            )
        if parsed < 0:
            raise ValueError(
                f"{info.field_name} must be a non-negative integer, got {parsed}."
            )
        return parsed

    @model_validator(mode="after")
    def validate_recovery_backoff_bounds(self) -> "Settings":
        if self.UPLOAD_HEARTBEAT_INTERVAL_SECONDS >= self.UPLOAD_LEASE_SECONDS:
            raise ValueError(
                "UPLOAD_HEARTBEAT_INTERVAL_SECONDS must be strictly less than "
                "UPLOAD_LEASE_SECONDS."
            )
        if (
            self.UPLOAD_RECOVERY_HEARTBEAT_INTERVAL_SECONDS
            >= self.UPLOAD_RECOVERY_LEASE_SECONDS
        ):
            raise ValueError(
                "UPLOAD_RECOVERY_HEARTBEAT_INTERVAL_SECONDS must be strictly less than "
                "UPLOAD_RECOVERY_LEASE_SECONDS."
            )
        if (
            self.UPLOAD_RECOVERY_MAX_BACKOFF_SECONDS
            < self.UPLOAD_RECOVERY_BASE_BACKOFF_SECONDS
        ):
            raise ValueError(
                "UPLOAD_RECOVERY_MAX_BACKOFF_SECONDS must be greater than or equal to "
                "UPLOAD_RECOVERY_BASE_BACKOFF_SECONDS."
            )
        if (
            self.UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS
            >= self.UPLOAD_ARCHIVE_LEASE_SECONDS
        ):
            raise ValueError(
                "UPLOAD_ARCHIVE_HEARTBEAT_INTERVAL_SECONDS must be strictly less than "
                "UPLOAD_ARCHIVE_LEASE_SECONDS."
            )
        if (
            self.UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS
            < self.UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS
        ):
            raise ValueError(
                "UPLOAD_ARCHIVE_MAX_BACKOFF_SECONDS must be greater than or equal to "
                "UPLOAD_ARCHIVE_BASE_BACKOFF_SECONDS."
            )
        if (
            self.UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS
            < self.UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS
        ):
            raise ValueError(
                "UPLOAD_ARCHIVE_VERIFICATION_MAX_BACKOFF_SECONDS must be greater than "
                "or equal to UPLOAD_ARCHIVE_VERIFICATION_BASE_BACKOFF_SECONDS."
            )
        if (
            self.UPLOAD_ARCHIVE_SELECTION_ENABLED
            and self.UPLOAD_ARCHIVE_RETENTION_DAYS is None
        ):
            raise ValueError(
                "UPLOAD_ARCHIVE_RETENTION_DAYS is required "
                "when UPLOAD_ARCHIVE_SELECTION_ENABLED is true."
            )
        if (
            self.UPLOAD_ARCHIVE_PURGE_ENABLED
            and self.UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS is None
        ):
            raise ValueError(
                "UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS is required "
                "when UPLOAD_ARCHIVE_PURGE_ENABLED is true."
            )
        if (
            self.KNOWLEDGE_INGESTION_HEARTBEAT_INTERVAL_SECONDS
            >= self.KNOWLEDGE_INGESTION_LEASE_SECONDS
        ):
            raise ValueError(
                "KNOWLEDGE_INGESTION_HEARTBEAT_INTERVAL_SECONDS must be strictly less "
                "than KNOWLEDGE_INGESTION_LEASE_SECONDS."
            )
        if (
            self.KNOWLEDGE_INGESTION_MAX_BACKOFF_SECONDS
            < self.KNOWLEDGE_INGESTION_BASE_BACKOFF_SECONDS
        ):
            raise ValueError(
                "KNOWLEDGE_INGESTION_MAX_BACKOFF_SECONDS must be greater than or equal "
                "to KNOWLEDGE_INGESTION_BASE_BACKOFF_SECONDS."
            )
        if self.KNOWLEDGE_CHUNK_OVERLAP_TOKENS >= self.KNOWLEDGE_CHUNK_MAX_TOKENS:
            raise ValueError(
                "KNOWLEDGE_CHUNK_OVERLAP_TOKENS must be strictly less than "
                "KNOWLEDGE_CHUNK_MAX_TOKENS."
            )
        if self.KNOWLEDGE_RETRIEVAL_TOP_K > self.KNOWLEDGE_RETRIEVAL_MAX_TOP_K:
            raise ValueError(
                "KNOWLEDGE_RETRIEVAL_TOP_K must not exceed "
                "KNOWLEDGE_RETRIEVAL_MAX_TOP_K."
            )
        return self

    @field_validator("OPENAI_API_KEY", mode="before")
    @classmethod
    def validate_openai_api_key(cls, value: Any) -> Any:
        """Allow None/empty string when disabled; reject whitespace-only keys."""
        if value is None:
            return None
        if isinstance(value, SecretStr):
            raw = value.get_secret_value()
        elif isinstance(value, str):
            raw = value
        else:
            raise ValueError("OPENAI_API_KEY must be a string or SecretStr.")  # noqa: TRY004
        if raw == "":
            return None
        if not raw.strip() or raw != raw.strip():
            raise ValueError(
                "OPENAI_API_KEY must not be whitespace-only or have surrounding whitespace."
            )
        return value

    @field_validator("OPENAI_EMBEDDING_MODEL", "OPENAI_CHAT_MODEL")
    @classmethod
    def validate_openai_model_name(cls, value: str, info: ValidationInfo) -> str:
        """Require non-empty bounded OpenAI model identifiers."""
        if not isinstance(value, str):
            raise ValueError(f"{info.field_name} must be a string.")  # noqa: TRY004
        normalized = value.strip()
        if not normalized or len(normalized) > 128:
            raise ValueError(f"{info.field_name} must be between 1 and 128 characters.")
        return normalized

    @field_validator("OPENAI_EMBEDDING_DIMENSIONS")
    @classmethod
    def validate_openai_embedding_dimensions(cls, value: int) -> int:
        """Require 1536 dimensions to match the Vector(1536) PostgreSQL schema."""
        if value != 1536:
            raise ValueError(
                "OPENAI_EMBEDDING_DIMENSIONS must be 1536 to match the Vector(1536) schema."
            )
        return value

    @field_validator(
        "OPENAI_EMBEDDING_TIMEOUT_SECONDS",
        "OPENAI_CHAT_TIMEOUT_SECONDS",
        mode="before",
    )
    @classmethod
    def validate_openai_timeouts(cls, value: Any, info: ValidationInfo) -> float:
        """Require positive finite timeouts up to 300 seconds."""
        if isinstance(value, bool):
            raise ValueError(  # noqa: TRY004
                f"{info.field_name} must be a positive number."
            )
        try:
            parsed = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{info.field_name} must be a positive number.") from exc
        if not math.isfinite(parsed) or parsed <= 0 or parsed > 300.0:
            raise ValueError(
                f"{info.field_name} must be greater than 0 and at most 300 seconds."
            )
        return parsed

    @field_validator("OPENAI_EMBEDDING_BATCH_SIZE")
    @classmethod
    def validate_openai_embedding_batch_size(cls, value: int) -> int:
        """Bound embedding batch size to [1, 2048]."""
        if value > 2048:
            raise ValueError("OPENAI_EMBEDDING_BATCH_SIZE must not exceed 2048.")
        return value

    @field_validator("KNOWLEDGE_CHUNK_MAX_TOKENS")
    @classmethod
    def validate_knowledge_chunk_max_tokens(cls, value: int) -> int:
        """Bound max chunk tokens to [1, 8192]."""
        if value > 8192:
            raise ValueError("KNOWLEDGE_CHUNK_MAX_TOKENS must not exceed 8192.")
        return value

    @field_validator("KNOWLEDGE_MAX_EXTRACTED_CHARS")
    @classmethod
    def validate_knowledge_max_extracted_chars(cls, value: int) -> int:
        """Bound max extracted characters to [1, 50_000_000]."""
        if value > 50_000_000:
            raise ValueError("KNOWLEDGE_MAX_EXTRACTED_CHARS must not exceed 50000000.")
        return value

    @field_validator("KNOWLEDGE_RAG_MAX_CONTEXT_TOKENS")
    @classmethod
    def validate_knowledge_rag_max_context_tokens(cls, value: int) -> int:
        """Bound RAG context token budget to [1, 128_000]."""
        if value > 128_000:
            raise ValueError("KNOWLEDGE_RAG_MAX_CONTEXT_TOKENS must not exceed 128000.")
        return value

    @field_validator("KNOWLEDGE_RETRIEVAL_TOP_K", "KNOWLEDGE_RETRIEVAL_MAX_TOP_K")
    @classmethod
    def validate_knowledge_retrieval_top_k_bounds(
        cls, value: int, info: ValidationInfo
    ) -> int:
        """Bound retrieval top-k limits to [1, 100]."""
        if value > 100:
            raise ValueError(f"{info.field_name} must not exceed 100.")
        return value

    @field_validator("KNOWLEDGE_RETRIEVAL_MIN_SIMILARITY", mode="before")
    @classmethod
    def validate_knowledge_retrieval_min_similarity(cls, value: Any) -> float:
        """Require a finite cosine similarity threshold in [0.0, 1.0]."""
        if isinstance(value, bool):
            raise ValueError(  # noqa: TRY004
                "KNOWLEDGE_RETRIEVAL_MIN_SIMILARITY must be a number between 0 and 1."
            )
        try:
            parsed = float(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                "KNOWLEDGE_RETRIEVAL_MIN_SIMILARITY must be a number between 0 and 1."
            ) from exc
        if not math.isfinite(parsed) or parsed < 0.0 or parsed > 1.0:
            raise ValueError(
                "KNOWLEDGE_RETRIEVAL_MIN_SIMILARITY must be between 0.0 and 1.0."
            )
        return parsed

    @field_validator("REDIS_URL")
    @classmethod
    def validate_redis_url(cls, v: str) -> str:
        if not v or not isinstance(v, str) or not v.strip():
            raise ValueError("REDIS_URL must be a non-empty string.")
        clean_url = v.strip()
        allowed_schemes = ("redis://", "rediss://", "unix://")
        if not any(clean_url.startswith(scheme) for scheme in allowed_schemes):
            raise ValueError(
                f"Invalid REDIS_URL scheme: expected redis://, rediss://, or unix://, got '{clean_url}'."
            )
        return clean_url

    @field_validator("REDIS_SOCKET_TIMEOUT", "REDIS_CONNECT_TIMEOUT")
    @classmethod
    def validate_positive_timeout(cls, v: float, info: ValidationInfo) -> float:
        if v <= 0:
            raise ValueError(f"{info.field_name} must be a positive float, got {v}.")
        return v

    @field_validator("RATE_LIMIT_TRUSTED_PROXIES", mode="before")
    @classmethod
    def assemble_trusted_proxies(cls, v: Any) -> Any:
        if isinstance(v, str) and not v.startswith("["):
            return [i.strip() for i in v.split(",") if i.strip()]
        return v

    @field_validator("RATE_LIMIT_TRUSTED_PROXIES")
    @classmethod
    def validate_trusted_proxies(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("RATE_LIMIT_TRUSTED_PROXIES must not be empty.")
        validated: list[str] = []
        for entry in v:
            if not isinstance(entry, str) or not entry.strip():
                raise ValueError(
                    "RATE_LIMIT_TRUSTED_PROXIES contains invalid or empty entry."
                )
            clean_entry = entry.strip()
            try:
                net = ipaddress.ip_network(clean_entry, strict=False)
                if net.prefixlen == 0:
                    raise ValueError(
                        f"RATE_LIMIT_TRUSTED_PROXIES cannot include wildcard 0.0.0.0/0 or ::/0: '{clean_entry}'"
                    )
            except ValueError as exc:
                if "wildcard" in str(exc):
                    raise
                raise ValueError(
                    f"Invalid IP address or CIDR network in RATE_LIMIT_TRUSTED_PROXIES: '{clean_entry}'"
                ) from exc
            validated.append(clean_entry)
        return validated

    @field_validator(
        "RATE_LIMIT_LOGIN_IP",
        "RATE_LIMIT_LOGIN_ACCOUNT",
        "RATE_LIMIT_REGISTER_IP",
        "RATE_LIMIT_REFRESH_IP",
        "RATE_LIMIT_DEFAULT_IP",
        mode="before",
    )
    @classmethod
    def assemble_rate_limit_tuple(cls, v: Any) -> Any:
        if isinstance(v, str):
            parts = [int(p.strip()) for p in v.split(",") if p.strip()]
            return tuple(parts)
        if isinstance(v, (list, tuple)):
            return tuple(v)
        return v

    @field_validator(
        "RATE_LIMIT_LOGIN_IP",
        "RATE_LIMIT_LOGIN_ACCOUNT",
        "RATE_LIMIT_REGISTER_IP",
        "RATE_LIMIT_REFRESH_IP",
        "RATE_LIMIT_DEFAULT_IP",
    )
    @classmethod
    def validate_rate_limit_values(
        cls, v: tuple[int, int], info: ValidationInfo
    ) -> tuple[int, int]:
        if not isinstance(v, tuple) or len(v) != 2:
            raise ValueError(
                f"{info.field_name} must be a pair of (max_requests, window_seconds)."
            )
        limit, window = v
        if not isinstance(limit, int) or limit <= 0:
            raise ValueError(
                f"{info.field_name} max_requests must be a positive integer, got {limit}."
            )
        if not isinstance(window, int) or window <= 0:
            raise ValueError(
                f"{info.field_name} window_seconds must be a positive integer, got {window}."
            )
        return (limit, window)

    @field_validator("BACKEND_CORS_ORIGINS", mode="before")
    @classmethod
    def assemble_cors_origins(cls, v: Any) -> Any:
        if isinstance(v, str) and not v.startswith("["):
            return [i.strip() for i in v.split(",") if i.strip()]
        return v

    @staticmethod
    def _normalize_database_url(raw_url: str) -> URL:
        """Parse and normalize direct database URL for asyncpg compatibility.

        - Normalizes postgresql:// and postgres:// to postgresql+asyncpg://
        - Translates query parameter 'sslmode' to asyncpg's 'ssl'
        - Preserves other valid query parameters
        - Detects conflicting SSL parameters and raises ValueError
        """
        url = make_url(raw_url)

        # Normalize driver scheme
        if url.drivername in ("postgresql", "postgres"):
            url = url.set(drivername="postgresql+asyncpg")

        query = dict(url.query)
        sslmode_val = query.get("sslmode")
        ssl_val = query.get("ssl")

        if sslmode_val is not None and ssl_val is not None:
            norm_sslmode = sslmode_val.lower().strip()
            norm_ssl = ssl_val.lower().strip()
            if norm_sslmode != norm_ssl:
                raise ValueError(
                    "Conflicting SSL parameters in database URL: "
                    f"both 'sslmode={sslmode_val}' and 'ssl={ssl_val}' were provided."
                )
            query.pop("sslmode")
            query["ssl"] = ssl_val
        elif sslmode_val is not None:
            query.pop("sslmode")
            query["ssl"] = sslmode_val

        return url.set(query=query)

    @property
    def is_production(self) -> bool:
        """Return True if the current environment is production or staging."""
        return self.ENVIRONMENT.lower().strip() in ("production", "prod", "staging")

    @model_validator(mode="after")
    def validate_production_database_security(self) -> "Settings":
        """Enforce strict database security rules when deployed to production or staging.

        Prevents silent fallbacks to development defaults, insecure default passwords,
        placeholder credentials from .env.example, or development database names.
        """
        if not self.is_production:
            return self

        # Case 1: DATABASE_URL is provided
        if self.DATABASE_URL and self.DATABASE_URL.strip():
            try:
                url = make_url(self.DATABASE_URL.strip())
            except Exception:  # noqa: BLE001
                raise ValueError(
                    "Production configuration error: Failed to parse DATABASE_URL as a valid SQLAlchemy database URL."
                ) from None

            if url.drivername not in ("postgresql", "postgres", "postgresql+asyncpg"):
                raise ValueError(
                    f"Production configuration error: DATABASE_URL must use a PostgreSQL driver, "
                    f"got '{url.drivername}'."
                )

            # Database host validation
            if not url.host or not url.host.strip():
                raise ValueError(
                    "Production configuration error: DATABASE_URL must include a non-empty database host."
                )

            if not url.database or not url.database.strip():
                raise ValueError(
                    "Production configuration error: DATABASE_URL must specify a target database."
                )
            clean_db = url.database.strip().lower()
            if clean_db in DISALLOWED_PRODUCTION_DATABASES:
                raise ValueError(
                    f"Production configuration error: Development/system database '{url.database}' "
                    "cannot be targeted in production. Explicitly configure a production database."
                )

            if not url.password or not url.password.strip():
                raise ValueError(
                    "Production configuration error: DATABASE_URL must include a non-empty password."
                )
            clean_pass = url.password.strip().lower()
            if clean_pass in INSECURE_OR_PLACEHOLDER_PASSWORDS:
                raise ValueError(
                    "Production configuration error: Insecure or placeholder password detected in "
                    "DATABASE_URL. A secure production credential is required."
                )

            if not url.username or not url.username.strip():
                raise ValueError(
                    "Production configuration error: DATABASE_URL must include a username."
                )

            return self

        # Case 2: Discrete environment variables (no DATABASE_URL)
        # 1. Host validation: require POSTGRES_SERVER to be explicitly configured and non-empty
        if "POSTGRES_SERVER" not in self.model_fields_set:
            raise ValueError(
                "Production configuration error: POSTGRES_SERVER must be explicitly configured "
                "in production when DATABASE_URL is not set."
            )
        if not self.POSTGRES_SERVER or not self.POSTGRES_SERVER.strip():
            raise ValueError(
                "Production configuration error: POSTGRES_SERVER must be a non-empty host in production."
            )

        # 2. Port validation: require POSTGRES_PORT to be explicitly configured and valid TCP port (1-65535)
        if "POSTGRES_PORT" not in self.model_fields_set:
            raise ValueError(
                "Production configuration error: POSTGRES_PORT must be explicitly configured "
                "in production when DATABASE_URL is not set."
            )
        if not isinstance(self.POSTGRES_PORT, int) or not (
            1 <= self.POSTGRES_PORT <= 65535
        ):
            raise ValueError(
                f"Production configuration error: POSTGRES_PORT must be a valid TCP port between 1 and 65535, "
                f"got {self.POSTGRES_PORT}."
            )

        # 3. User validation: require POSTGRES_USER to be explicitly configured and non-empty
        if "POSTGRES_USER" not in self.model_fields_set:
            raise ValueError(
                "Production configuration error: POSTGRES_USER must be explicitly configured "
                "in production when DATABASE_URL is not set."
            )
        if not self.POSTGRES_USER or not self.POSTGRES_USER.strip():
            raise ValueError(
                "Production configuration error: POSTGRES_USER must be a non-empty user in production."
            )

        # 4. Password validation
        if not self.POSTGRES_PASSWORD or not self.POSTGRES_PASSWORD.strip():
            raise ValueError(
                "Production configuration error: POSTGRES_PASSWORD must be explicitly provided "
                "in production when DATABASE_URL is not set."
            )
        clean_pass = self.POSTGRES_PASSWORD.strip().lower()
        if clean_pass in INSECURE_OR_PLACEHOLDER_PASSWORDS:
            raise ValueError(
                "Production configuration error: Insecure or default database password cannot be "
                "used in production. Explicitly configure a secure POSTGRES_PASSWORD or DATABASE_URL."
            )

        # 5. Database name validation
        if not self.POSTGRES_DB or not self.POSTGRES_DB.strip():
            raise ValueError(
                "Production configuration error: POSTGRES_DB must be explicitly provided "
                "in production when DATABASE_URL is not set."
            )
        clean_db = self.POSTGRES_DB.strip().lower()
        if clean_db in DISALLOWED_PRODUCTION_DATABASES:
            raise ValueError(
                f"Production configuration error: Development/system database '{self.POSTGRES_DB}' "
                "cannot be used in production. Explicitly configure POSTGRES_DB or DATABASE_URL."
            )

        return self

    def validate_jwt_security(self) -> None:
        """Validate JWT and session authentication configuration.

        Ensures secure algorithms, positive expiry durations, non-empty issuer/audience,
        and strictly enforces explicit, non-placeholder secrets of >=32 characters in production.
        """
        # Universal validations (all environments)
        if self.JWT_ALGORITHM not in ALLOWED_JWT_ALGORITHMS:
            raise ValueError(
                f"Invalid JWT_ALGORITHM '{self.JWT_ALGORITHM}'. "
                f"Supported algorithms are: {', '.join(sorted(ALLOWED_JWT_ALGORITHMS))}."
            )

        if (
            not isinstance(self.ACCESS_TOKEN_EXPIRE_MINUTES, int)
            or self.ACCESS_TOKEN_EXPIRE_MINUTES <= 0
        ):
            raise ValueError(
                f"ACCESS_TOKEN_EXPIRE_MINUTES must be a positive integer, got {self.ACCESS_TOKEN_EXPIRE_MINUTES}."
            )

        if (
            not isinstance(self.REFRESH_TOKEN_EXPIRE_DAYS, int)
            or self.REFRESH_TOKEN_EXPIRE_DAYS <= 0
        ):
            raise ValueError(
                f"REFRESH_TOKEN_EXPIRE_DAYS must be a positive integer, got {self.REFRESH_TOKEN_EXPIRE_DAYS}."
            )

        if not self.JWT_ISSUER or not self.JWT_ISSUER.strip():
            raise ValueError("JWT_ISSUER must be a non-empty string.")

        if not self.JWT_AUDIENCE or not self.JWT_AUDIENCE.strip():
            raise ValueError("JWT_AUDIENCE must be a non-empty string.")

        # Production & Staging strict security checks
        if self.is_production:
            if "JWT_SECRET_KEY" not in self.model_fields_set:
                raise ValueError(
                    "Production configuration error: JWT_SECRET_KEY must be explicitly configured "
                    "in production when deployed."
                )

            if not self.JWT_SECRET_KEY or not self.JWT_SECRET_KEY.strip():
                raise ValueError(
                    "Production configuration error: JWT_SECRET_KEY cannot be empty in production."
                )

            clean_secret = self.JWT_SECRET_KEY.strip()
            if clean_secret.lower() in INSECURE_OR_PLACEHOLDER_SECRETS:
                raise ValueError(
                    "Production configuration error: Insecure, default, or placeholder JWT_SECRET_KEY "
                    "cannot be used in production. Configure a cryptographically secure random secret."
                )

            if len(clean_secret) < 32:
                raise ValueError(
                    f"Production configuration error: JWT_SECRET_KEY must be at least 32 characters long, "
                    f"got {len(clean_secret)} characters."
                )

    @field_validator(
        "PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS",
        "PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS",
        "PLATFORM_OIDC_CLOCK_SKEW_SECONDS",
        mode="before",
    )
    @classmethod
    def reject_boolean_platform_oidc_numeric_settings(
        cls,
        value: Any,
        info: ValidationInfo,
    ) -> Any:
        """Reject Boolean values for numeric OIDC configuration."""
        if isinstance(value, bool):
            raise ValueError(f"{info.field_name} must be numeric, not a Boolean.")  # noqa: TRY004

        return value

    @model_validator(mode="after")
    def validate_platform_oidc_security(self) -> "Settings":
        """Validate the isolated platform-operator OIDC configuration."""

        issuer = self.PLATFORM_OIDC_ISSUER
        audience = self.PLATFORM_OIDC_AUDIENCE
        algorithms = self.PLATFORM_OIDC_ALLOWED_ALGORITHMS

        # A trusted issuer must be an absolute HTTPS URL.
        if issuer is not None:
            # Reject whitespace and URL delimiters that should not appear
            # in a configured issuer.
            if (
                not isinstance(issuer, str)
                or not issuer
                or issuer != issuer.strip()
                or any(character.isspace() for character in issuer)
                or "?" in issuer
                or "#" in issuer
                or "\\" in issuer
            ):
                raise ValueError(
                    "PLATFORM_OIDC_ISSUER must be a non-empty absolute URL "
                    "without whitespace, query parameters, or fragments."
                )

            try:
                parsed_issuer = urlsplit(issuer)
                hostname = parsed_issuer.hostname
                port = parsed_issuer.port
            except ValueError as exc:
                raise ValueError(
                    "PLATFORM_OIDC_ISSUER must be a valid HTTPS URL."
                ) from exc

            if (
                parsed_issuer.scheme != "https"
                or not parsed_issuer.netloc
                or not hostname
                or port == 0
                or parsed_issuer.username is not None
                or parsed_issuer.password is not None
            ):
                raise ValueError(
                    "PLATFORM_OIDC_ISSUER must be an absolute HTTPS URL "
                    "without credentials, query parameters, or fragments."
                )

        # Require the issuer and API audience when OIDC is enabled.
        if self.PLATFORM_OIDC_ENABLED:
            if not issuer:
                raise ValueError(
                    "PLATFORM_OIDC_ISSUER is required when PLATFORM_OIDC_ENABLED is true."
                )

            if (
                not isinstance(audience, str)
                or not audience
                or audience != audience.strip()
            ):
                raise ValueError(
                    "PLATFORM_OIDC_AUDIENCE must be explicitly configured "
                    "when PLATFORM_OIDC_ENABLED is true."
                )
            client_id = self.PLATFORM_OIDC_CLIENT_ID

            if (
                not isinstance(client_id, str)
                or not client_id
                or client_id != client_id.strip()
            ):
                raise ValueError(
                    "PLATFORM_OIDC_CLIENT_ID is required "
                    "when PLATFORM_OIDC_ENABLED is true."
                )
        elif audience is not None and (
            not isinstance(audience, str)
            or not audience
            or audience != audience.strip()
        ):
            raise ValueError(
                "PLATFORM_OIDC_AUDIENCE must be a non-empty value "
                "without surrounding whitespace."
            )
        elif self.PLATFORM_OIDC_CLIENT_ID is not None and (
            not isinstance(self.PLATFORM_OIDC_CLIENT_ID, str)
            or not self.PLATFORM_OIDC_CLIENT_ID
            or self.PLATFORM_OIDC_CLIENT_ID != self.PLATFORM_OIDC_CLIENT_ID.strip()
        ):
            raise ValueError(
                "PLATFORM_OIDC_CLIENT_ID must be a non-empty value "
                "without surrounding whitespace."
            )
        # Never permit an empty, duplicated, or unsafe algorithm allow-list.
        if (
            not algorithms
            or len(set(algorithms)) != len(algorithms)
            or any(
                not isinstance(algorithm, str)
                or algorithm not in ALLOWED_PLATFORM_OIDC_ALGORITHMS
                for algorithm in algorithms
            )
        ):
            raise ValueError(
                "PLATFORM_OIDC_ALLOWED_ALGORITHMS must contain unique "
                "supported asymmetric signing algorithms."
            )
        timeout = self.PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS
        if not 0 < timeout <= 30:
            raise ValueError(
                "PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS must be greater than 0 and at most 30."
            )
        cache_ttl = self.PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS
        if not 1 <= cache_ttl <= 86400:
            raise ValueError(
                "PLATFORM_OIDC_JWKS_CACHE_TTL_SECONDS must be between 1 and 86400."
            )
        clock_skew = self.PLATFORM_OIDC_CLOCK_SKEW_SECONDS
        if not 0 <= clock_skew <= 120:
            raise ValueError(
                "PLATFORM_OIDC_CLOCK_SKEW_SECONDS must be between 0 and 120."
            )
        return self

    def get_database_url(self) -> URL:
        """Construct safe SQLAlchemy URL object for postgresql+asyncpg."""
        if self.is_production:
            self.validate_production_database_security()
        if self.DATABASE_URL:
            return self._normalize_database_url(self.DATABASE_URL)
        query_params: dict[str, str] = {}
        if self.POSTGRES_SSL_MODE and self.POSTGRES_SSL_MODE != "disable":
            query_params["ssl"] = self.POSTGRES_SSL_MODE
        return URL.create(
            drivername="postgresql+asyncpg",
            username=self.POSTGRES_USER,
            password=self.POSTGRES_PASSWORD,
            host=self.POSTGRES_SERVER,
            port=self.POSTGRES_PORT,
            database=self.POSTGRES_DB,
            query=query_params if query_params else None,
        )

    @property
    def async_database_url(self) -> str:
        """Return full async database URL string."""
        return self.get_database_url().render_as_string(hide_password=False)

    @property
    def safe_database_url(self) -> str:
        """Return masked async database URL safe for logging."""
        return self.get_database_url().render_as_string(hide_password=True)

    def get_migration_database_url(self) -> URL:
        """Construct safe SQLAlchemy URL object for standalone Alembic migrations.

        Strictly requires explicit MIGRATION_DATABASE_URL without falling back
        to runtime DATABASE_URL or discrete credentials.
        """
        if not self.MIGRATION_DATABASE_URL or not self.MIGRATION_DATABASE_URL.strip():
            raise ValueError(
                "MIGRATION_DATABASE_URL must be explicitly configured for database migrations."
            )
        raw_url = self.MIGRATION_DATABASE_URL.strip()
        try:
            url = self._normalize_database_url(raw_url)
        except ValueError:
            raise
        except Exception:  # noqa: BLE001
            raise ValueError(
                "Failed to parse MIGRATION_DATABASE_URL as a valid SQLAlchemy database URL."
            ) from None
        if url.drivername != "postgresql+asyncpg":
            raise ValueError(
                f"MIGRATION_DATABASE_URL must use a PostgreSQL driver, got '{url.drivername}'."
            )
        if not url.host or not url.host.strip():
            raise ValueError(
                "MIGRATION_DATABASE_URL must include a non-empty database host."
            )
        if not url.database or not url.database.strip():
            raise ValueError("MIGRATION_DATABASE_URL must specify a target database.")
        if not url.username or not url.username.strip():
            raise ValueError("MIGRATION_DATABASE_URL must include a username.")
        if not url.password or not url.password.strip():
            raise ValueError(
                "MIGRATION_DATABASE_URL must include a non-empty password."
            )
        if self.is_production:
            clean_db = url.database.strip().lower()
            if clean_db in DISALLOWED_PRODUCTION_DATABASES:
                raise ValueError(
                    f"Production configuration error: Development/system database '{url.database}' "
                    "cannot be targeted in production. Explicitly configure a production database."
                )
            clean_pass = url.password.strip().lower()
            if clean_pass in INSECURE_OR_PLACEHOLDER_PASSWORDS:
                raise ValueError(
                    "Production configuration error: Insecure or placeholder password detected in "
                    "MIGRATION_DATABASE_URL. A secure production credential is required."
                )
        return url

    @property
    def safe_migration_database_url(self) -> str:
        """Return masked migration database URL safe for logging."""
        return self.get_migration_database_url().render_as_string(hide_password=True)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    @field_validator(
        "UPLOAD_ARCHIVE_SELECTION_BATCH_SIZE",
        "UPLOAD_ARCHIVE_WORKER_POLL_INTERVAL_SECONDS",
        "UPLOAD_ARCHIVE_PURGE_BATCH_SIZE",
    )
    @classmethod
    def validate_archive_worker_positive_integers(
        cls,
        value: int,
        info: ValidationInfo,
    ) -> int:
        if isinstance(value, bool) or value <= 0:
            raise ValueError(f"{info.field_name} must be a positive integer.")
        if (
            info.field_name
            in {
                "UPLOAD_ARCHIVE_SELECTION_BATCH_SIZE",
                "UPLOAD_ARCHIVE_PURGE_BATCH_SIZE",
            }
            and value > 500
        ):
            raise ValueError(f"{info.field_name} must not exceed 500.")
        return value

    @field_validator(
        "UPLOAD_ARCHIVE_RETENTION_DAYS",
        "UPLOAD_ARCHIVE_PURGE_RETENTION_DAYS",
    )
    @classmethod
    def validate_archive_retention_days(
        cls,
        value: int | None,
        info: ValidationInfo,
    ) -> int | None:
        if value is not None and (isinstance(value, bool) or value <= 0):
            raise ValueError(f"{info.field_name} must be a positive integer.")

        return value

    @field_validator("PLATFORM_OPERATOR_BOOTSTRAP_SECRET")
    @classmethod
    def validate_platform_operator_bootstrap_secret(
        cls,
        value: SecretStr | None,
    ) -> SecretStr | None:
        """Require a strong, non-placeholder bootstrap authorization secret."""

        if value is None:
            return None

        raw_secret = value.get_secret_value()

        if (
            len(raw_secret) < 32
            or raw_secret != raw_secret.strip()
            or raw_secret.lower() in INSECURE_OR_PLACEHOLDER_SECRETS
        ):
            raise ValueError(
                "PLATFORM_OPERATOR_BOOTSTRAP_SECRET must contain "
                "at least 32 characters and must not be a placeholder."
            )

        return value


@lru_cache
def get_settings() -> Settings:
    """Return cached instance of application settings."""
    return Settings()


settings = get_settings()
