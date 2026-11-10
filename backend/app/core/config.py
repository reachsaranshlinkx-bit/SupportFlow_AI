from functools import lru_cache
from typing import Any
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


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

    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 5
    DB_POOL_RECYCLE: int = 1800
    DB_ECHO: bool = False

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

    def get_database_url(self) -> URL:
        """Construct safe SQLAlchemy URL object for postgresql+asyncpg."""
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

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached instance of application settings."""
    return Settings()


settings = get_settings()
