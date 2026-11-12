import uuid
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError
from sqlalchemy import String
from sqlalchemy.dialects.postgresql.asyncpg import PGDialect_asyncpg
from sqlalchemy.orm import Mapped, mapped_column

from app.core.config import Settings, settings
from app.db.base import Base
from app.db.mixins import SoftDeleteMixin, TimestampMixin, UUIDPrimaryKeyMixin
from app.db.session import async_session_factory, engine, get_db_session

pytestmark = pytest.mark.unit

asyncpg_dialect = PGDialect_asyncpg()


# Concrete test model for validating mixins and DeclarativeBase conventions
class DummyModel(UUIDPrimaryKeyMixin, TimestampMixin, SoftDeleteMixin, Base):
    __tablename__ = "dummy_models"

    title: Mapped[str] = mapped_column(String(50))
    code: Mapped[str] = mapped_column(String(20), unique=True)


def test_declarative_base_naming_convention():
    """Verify shared metadata naming conventions are configured deterministically."""
    conventions = Base.metadata.naming_convention

    assert conventions["ix"] == "ix_%(column_0_label)s"
    assert conventions["uq"] == "uq_%(table_name)s_%(column_0_name)s"
    assert conventions["ck"] == "ck_%(table_name)s_%(constraint_name)s"
    assert conventions["fk"] == "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s"
    assert conventions["pk"] == "pk_%(table_name)s"


def test_uuid_primary_key_mixin():
    """Verify UUIDPrimaryKeyMixin assigns a valid UUIDv4 instance by default."""
    instance = DummyModel(title="Item A", code="A01")

    assert isinstance(instance.id, uuid.UUID)
    assert instance.id.version == 4


def test_timestamp_mixin_defaults():
    """Verify TimestampMixin initializes created_at and updated_at with UTC datetimes."""
    instance = DummyModel(title="Item B", code="B01")

    assert isinstance(instance.created_at, datetime)
    assert isinstance(instance.updated_at, datetime)
    assert instance.created_at.tzinfo == timezone.utc
    assert instance.updated_at.tzinfo == timezone.utc


def test_soft_delete_mixin():
    """Verify SoftDeleteMixin defaults to None and correctly reports deletion status."""
    instance = DummyModel(title="Item C", code="C01")

    assert instance.deleted_at is None
    assert instance.is_deleted is False

    now = datetime.now(timezone.utc)
    instance.deleted_at = now
    assert instance.is_deleted is True
    assert instance.deleted_at == now


def test_async_session_factory_configuration():
    """Verify async session factory and engine settings match specifications."""
    assert async_session_factory.kw["expire_on_commit"] is False
    assert async_session_factory.kw["autoflush"] is False

    # Verify engine pool settings
    assert engine.pool._pre_ping is True


@pytest.mark.asyncio
async def test_get_db_session_lifecycle_success():
    """Verify get_db_session yields session and closes it without auto-committing."""
    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()
    mock_session.rollback = AsyncMock()
    mock_session.close = AsyncMock()

    with patch("app.db.session.async_session_factory") as mock_factory:
        mock_factory.return_value.__aenter__.return_value = mock_session
        mock_factory.return_value.__aexit__.return_value = None

        gen = get_db_session()
        s = await anext(gen)
        assert s is mock_session

        # Finish generator normally
        try:
            await anext(gen)
        except StopAsyncIteration:
            pass

        # Crucial: verify no automatic commit happened
        mock_session.commit.assert_not_called()
        mock_session.rollback.assert_not_called()
        mock_session.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_get_db_session_lifecycle_rollback_on_exception():
    """Verify get_db_session rolls back and closes session when exception occurs."""
    mock_session = AsyncMock()
    mock_session.commit = AsyncMock()
    mock_session.rollback = AsyncMock()
    mock_session.close = AsyncMock()

    with patch("app.db.session.async_session_factory") as mock_factory:
        mock_factory.return_value.__aenter__.return_value = mock_session
        mock_factory.return_value.__aexit__.return_value = None

        gen = get_db_session()
        s = await anext(gen)
        assert s is mock_session

        with pytest.raises(ValueError, match="Simulated service failure"):
            await gen.athrow(ValueError("Simulated service failure"))

        mock_session.commit.assert_not_called()
        mock_session.rollback.assert_awaited_once()
        mock_session.close.assert_awaited_once()


def test_safe_database_url_construction():
    """Verify default database URL generation and parameters."""
    url = settings.get_database_url()

    assert url.drivername == "postgresql+asyncpg"
    assert url.host == "localhost"
    assert url.port == 5433
    assert url.database == "supportflow_dev"
    assert url.username == "postgres"
    # SSL mode "disable" should not add query parameter
    assert not url.query

    # Confirm accepted by asyncpg dialect
    cargs, cparams = asyncpg_dialect.create_connect_args(url)
    assert cparams["host"] == "localhost"
    assert cparams["port"] == 5433


def test_safe_database_url_with_ssl():
    """Verify SSL mode parameter is included when enabled."""
    ssl_settings = Settings(POSTGRES_SSL_MODE="require")
    url = ssl_settings.get_database_url()

    assert url.query.get("ssl") == "require"

    # Confirm dialect passes ssl='require'
    cargs, cparams = asyncpg_dialect.create_connect_args(url)
    assert cparams["ssl"] == "require"


def test_safe_database_url_with_special_characters():
    """Verify passwords containing special characters are escaped safely and masked."""
    special_pass = "p@ss:w/ord%123#&"
    custom_settings = Settings(POSTGRES_PASSWORD=special_pass)
    url = custom_settings.get_database_url()

    assert url.password == special_pass

    # Safe logging URL masks password
    safe_str = custom_settings.safe_database_url
    assert "***" in safe_str
    assert special_pass not in safe_str

    # Confirm accepted by asyncpg dialect with unescaped password in connect parameters
    cargs, cparams = asyncpg_dialect.create_connect_args(url)
    assert cparams["password"] == special_pass


def test_database_url_direct_without_ssl():
    """Verify direct DATABASE_URL without SSL parameter normalizes driver cleanly."""
    direct_url = "postgresql://app_user:app_pass@db.example.com:5432/custom_db"
    custom_settings = Settings(DATABASE_URL=direct_url)
    url = custom_settings.get_database_url()

    assert url.drivername == "postgresql+asyncpg"
    assert url.host == "db.example.com"
    assert url.database == "custom_db"
    assert url.username == "app_user"
    assert "ssl" not in url.query
    assert "sslmode" not in url.query

    cargs, cparams = asyncpg_dialect.create_connect_args(url)
    assert "ssl" not in cparams
    assert "sslmode" not in cparams


def test_database_url_direct_translates_sslmode_require():
    """Verify direct DATABASE_URL with sslmode=require translates to asyncpg's ssl=require."""
    direct_url = "postgresql://user:pass@aws-0-us-east-1.pooler.supabase.com:6543/postgres?sslmode=require"
    custom_settings = Settings(DATABASE_URL=direct_url)
    url = custom_settings.get_database_url()

    assert url.drivername == "postgresql+asyncpg"
    assert "sslmode" not in url.query
    assert url.query["ssl"] == "require"

    # Verify dialect produces 'ssl': 'require' and NOT 'sslmode'
    cargs, cparams = asyncpg_dialect.create_connect_args(url)
    assert cparams.get("ssl") == "require"
    assert "sslmode" not in cparams


def test_database_url_direct_existing_ssl_parameter():
    """Verify direct DATABASE_URL with existing ssl=require is preserved directly."""
    direct_url = "postgresql+asyncpg://user:pass@db.internal:5432/db?ssl=require"
    custom_settings = Settings(DATABASE_URL=direct_url)
    url = custom_settings.get_database_url()

    assert url.drivername == "postgresql+asyncpg"
    assert url.query["ssl"] == "require"
    assert "sslmode" not in url.query


def test_database_url_direct_preserves_other_query_parameters():
    """Verify translation of sslmode retains all other valid query parameters."""
    direct_url = "postgresql://user:pass@db.internal:5432/db?sslmode=require&application_name=supportflow_api&prepared_statement_cache_size=0"
    custom_settings = Settings(DATABASE_URL=direct_url)
    url = custom_settings.get_database_url()

    assert url.query["ssl"] == "require"
    assert url.query["application_name"] == "supportflow_api"
    assert url.query["prepared_statement_cache_size"] == "0"
    assert "sslmode" not in url.query

    cargs, cparams = asyncpg_dialect.create_connect_args(url)
    assert cparams.get("ssl") == "require"
    assert cparams.get("server_settings", {}).get("application_name") == "supportflow_api" or cparams.get("application_name") == "supportflow_api"


def test_database_url_direct_conflicting_ssl_parameters_raises_error():
    """Verify conflicting sslmode and ssl query parameters raise ValueError without leaking secrets."""
    conflicting_url = "postgresql://sensitive_user:secret_password@db.internal:5432/db?sslmode=require&ssl=disable"
    custom_settings = Settings(DATABASE_URL=conflicting_url)

    with pytest.raises(ValueError) as exc_info:
        custom_settings.get_database_url()

    error_msg = str(exc_info.value)
    assert "Conflicting SSL parameters in database URL" in error_msg
    # Ensure sensitive credentials are never exposed in exception message
    assert "secret_password" not in error_msg
    assert "sensitive_user" not in error_msg


def test_database_url_direct_concordant_ssl_parameters():
    """Verify matching sslmode and ssl parameters deduplicate cleanly without error."""
    matching_url = "postgresql://user:pass@db.internal:5432/db?sslmode=require&ssl=require"
    custom_settings = Settings(DATABASE_URL=matching_url)
    url = custom_settings.get_database_url()

    assert url.query["ssl"] == "require"
    assert "sslmode" not in url.query


def test_database_url_direct_special_characters_encoded():
    """Verify direct DATABASE_URL with percent-encoded special characters parses and masks cleanly."""
    direct_url = "postgresql://service_account:p%40ss%3Aw%2Ford%25123%23%26@remote.postgres.com:5432/production_db?sslmode=require"
    custom_settings = Settings(DATABASE_URL=direct_url)
    url = custom_settings.get_database_url()

    assert url.password == "p@ss:w/ord%123#&"
    assert url.query["ssl"] == "require"

    safe_str = custom_settings.safe_database_url
    assert "***" in safe_str
    assert "p@ss" not in safe_str
    assert "p%40ss" not in safe_str


def test_no_database_connection_at_module_import():
    """Verify that importing session does not open active database connections."""
    # Checked out connections in the pool should be zero
    assert engine.pool.checkedout() == 0


@pytest.mark.parametrize(
    "placeholder_password",
    [
        "postgres",
        "local-development-only-change-this",
        "change-this",
        "password",
        "admin",
        "root",
        "your-password-here",
        "placeholder",
    ],
)
def test_production_rejects_insecure_or_placeholder_passwords(placeholder_password: str):
    """Verify production environment strictly rejects default and placeholder passwords."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            ENVIRONMENT="production",
            POSTGRES_SERVER="db.prod.internal",
            POSTGRES_PORT=5432,
            POSTGRES_USER="sf_prod_user",
            POSTGRES_PASSWORD=placeholder_password,
            POSTGRES_DB="supportflow_prod",
        )
    err = str(exc_info.value)
    assert "Insecure or default database password cannot be used in production" in err


@pytest.mark.parametrize(
    "disallowed_db",
    [
        "supportflow_dev",
        "supportflow_test",
        "supportflow_migration_test",
        "postgres",
        "template1",
    ],
)
def test_production_rejects_development_and_system_databases(disallowed_db: str):
    """Verify production environment strictly rejects development and system databases."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            ENVIRONMENT="production",
            POSTGRES_SERVER="db.prod.internal",
            POSTGRES_PORT=5432,
            POSTGRES_USER="sf_prod_user",
            POSTGRES_PASSWORD="secure_prod_password_xyz987!",
            POSTGRES_DB=disallowed_db,
        )
    err = str(exc_info.value)
    assert "cannot be used in production" in err


def test_production_rejects_default_credentials_when_discrete_vars_missing():
    """Verify production fails immediately when deployed without configuring database variables."""
    # Test with pure class defaults (isolated from any local .env)
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None, ENVIRONMENT="production")
    err = str(exc_info.value)
    assert "POSTGRES_SERVER must be explicitly configured in production" in err


def test_production_rejects_missing_postgres_server():
    """Verify production rejects discrete configuration when POSTGRES_SERVER is not explicitly configured."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            POSTGRES_PORT=5432,
            POSTGRES_USER="sf_prod_user",
            POSTGRES_PASSWORD="secure_prod_password_xyz987!",
            POSTGRES_DB="supportflow_prod",
        )
    err = str(exc_info.value)
    assert "POSTGRES_SERVER must be explicitly configured in production" in err


@pytest.mark.parametrize("empty_server", ["", "   "])
def test_production_rejects_empty_postgres_server(empty_server: str):
    """Verify production rejects discrete configuration when POSTGRES_SERVER is empty or whitespace."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            POSTGRES_SERVER=empty_server,
            POSTGRES_PORT=5432,
            POSTGRES_USER="sf_prod_user",
            POSTGRES_PASSWORD="secure_prod_password_xyz987!",
            POSTGRES_DB="supportflow_prod",
        )
    err = str(exc_info.value)
    assert "POSTGRES_SERVER must be a non-empty host in production" in err


def test_production_rejects_missing_postgres_port():
    """Verify production rejects discrete configuration when POSTGRES_PORT is not explicitly configured."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            POSTGRES_SERVER="db.prod.internal",
            POSTGRES_USER="sf_prod_user",
            POSTGRES_PASSWORD="secure_prod_password_xyz987!",
            POSTGRES_DB="supportflow_prod",
        )
    err = str(exc_info.value)
    assert "POSTGRES_PORT must be explicitly configured in production" in err


@pytest.mark.parametrize("invalid_port", [0, 65536, -1, 70000])
def test_production_rejects_invalid_postgres_port(invalid_port: int):
    """Verify production rejects ports outside the valid TCP port range (1-65535)."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            POSTGRES_SERVER="db.prod.internal",
            POSTGRES_PORT=invalid_port,
            POSTGRES_USER="sf_prod_user",
            POSTGRES_PASSWORD="secure_prod_password_xyz987!",
            POSTGRES_DB="supportflow_prod",
        )
    err = str(exc_info.value)
    assert "POSTGRES_PORT must be a valid TCP port between 1 and 65535" in err


def test_production_accepts_explicitly_configured_port():
    """Verify production accepts valid explicitly configured port."""
    prod_settings = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        POSTGRES_SERVER="db.prod.internal",
        POSTGRES_PORT=5432,
        POSTGRES_USER="sf_prod_user",
        POSTGRES_PASSWORD="secure_prod_password_xyz987!",
        POSTGRES_DB="supportflow_prod",
    )
    assert prod_settings.get_database_url().port == 5432


def test_production_rejects_missing_postgres_user():
    """Verify production rejects discrete configuration when POSTGRES_USER is not explicitly configured."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            POSTGRES_SERVER="db.prod.internal",
            POSTGRES_PORT=5432,
            POSTGRES_PASSWORD="secure_prod_password_xyz987!",
            POSTGRES_DB="supportflow_prod",
        )
    err = str(exc_info.value)
    assert "POSTGRES_USER must be explicitly configured in production" in err


@pytest.mark.parametrize("empty_user", ["", "   "])
def test_production_rejects_empty_postgres_user(empty_user: str):
    """Verify production rejects discrete configuration when POSTGRES_USER is empty or whitespace."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            _env_file=None,
            ENVIRONMENT="production",
            POSTGRES_SERVER="db.prod.internal",
            POSTGRES_PORT=5432,
            POSTGRES_USER=empty_user,
            POSTGRES_PASSWORD="secure_prod_password_xyz987!",
            POSTGRES_DB="supportflow_prod",
        )
    err = str(exc_info.value)
    assert "POSTGRES_USER must be a non-empty user in production" in err


def test_production_accepts_explicitly_configured_username():
    """Verify production accepts an explicitly configured username (including 'postgres' if explicitly set)."""
    # Custom username
    prod_custom = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        POSTGRES_SERVER="db.prod.internal",
        POSTGRES_PORT=5432,
        POSTGRES_USER="my_custom_user",
        POSTGRES_PASSWORD="secure_prod_password_xyz987!",
        POSTGRES_DB="supportflow_prod",
    )
    assert prod_custom.get_database_url().username == "my_custom_user"

    # Explicitly supplied 'postgres' user
    prod_postgres = Settings(
        _env_file=None,
        ENVIRONMENT="production",
        POSTGRES_SERVER="db.prod.internal",
        POSTGRES_PORT=5432,
        POSTGRES_USER="postgres",
        POSTGRES_PASSWORD="secure_prod_password_xyz987!",
        POSTGRES_DB="supportflow_prod",
    )
    assert prod_postgres.get_database_url().username == "postgres"


def test_production_accepts_valid_discrete_credentials():
    """Verify production successfully constructs database URL when given valid credentials and host."""
    prod_settings = Settings(
        ENVIRONMENT="production",
        POSTGRES_SERVER="db.prod.internal",
        POSTGRES_PORT=5432,
        POSTGRES_USER="sf_prod_user",
        POSTGRES_PASSWORD="secure_prod_password_xyz987!",
        POSTGRES_DB="supportflow_prod",
        POSTGRES_SSL_MODE="require",
    )
    url = prod_settings.get_database_url()

    assert url.drivername == "postgresql+asyncpg"
    assert url.host == "db.prod.internal"
    assert url.port == 5432
    assert url.database == "supportflow_prod"
    assert url.username == "sf_prod_user"
    assert url.password == "secure_prod_password_xyz987!"
    assert url.query.get("ssl") == "require"


@pytest.mark.parametrize(
    "no_host_url",
    [
        "postgresql+asyncpg://app_user:secure_prod_password_xyz987!@/supportflow_prod",
        "postgresql+asyncpg:///supportflow_prod",
    ],
)
def test_production_database_url_rejects_missing_host(no_host_url: str):
    """Verify production rejects DATABASE_URL without a host."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            ENVIRONMENT="production",
            DATABASE_URL=no_host_url,
        )
    err = str(exc_info.value)
    assert "DATABASE_URL must include a non-empty database host" in err


def test_production_database_url_rejects_insecure_password():
    """Verify production rejects DATABASE_URL containing default or placeholder passwords."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            ENVIRONMENT="production",
            DATABASE_URL="postgresql+asyncpg://app_user:local-development-only-change-this@db.prod.internal:5432/supportflow_prod",
        )
    err = str(exc_info.value)
    assert "Insecure or placeholder password detected in DATABASE_URL" in err


def test_production_database_url_rejects_development_database():
    """Verify production rejects DATABASE_URL targeting development or test databases."""
    with pytest.raises(ValidationError) as exc_info:
        Settings(
            ENVIRONMENT="production",
            DATABASE_URL="postgresql+asyncpg://app_user:secure_prod_password_xyz987!@db.prod.internal:5432/supportflow_dev",
        )
    err = str(exc_info.value)
    assert "cannot be targeted in production" in err


def test_production_database_url_accepts_valid_production_url():
    """Verify production accepts valid DATABASE_URL with non-default credentials and database."""
    valid_url = "postgresql://sf_user:secure_prod_password_xyz987!@db.prod.internal:5432/supportflow_prod?sslmode=require"
    prod_settings = Settings(
        ENVIRONMENT="production",
        DATABASE_URL=valid_url,
    )
    url = prod_settings.get_database_url()

    assert url.drivername == "postgresql+asyncpg"
    assert url.host == "db.prod.internal"
    assert url.database == "supportflow_prod"
    assert url.username == "sf_user"
    assert url.password == "secure_prod_password_xyz987!"
    assert url.query.get("ssl") == "require"


def test_development_environment_preserves_local_defaults():
    """Verify development environment cleanly allows default password and database without error."""
    # When instantiated with class field defaults (isolated from .env file)
    dev_settings_isolated = Settings(_env_file=None, ENVIRONMENT="development")
    url_isolated = dev_settings_isolated.get_database_url()

    assert url_isolated.drivername == "postgresql+asyncpg"
    assert url_isolated.host == "localhost"
    assert url_isolated.database == "supportflow_dev"
    assert url_isolated.username == "postgres"
    assert url_isolated.password == "postgres"

    # When instantiated with local environment (e.g. .env with development placeholder)
    dev_settings_local = Settings(ENVIRONMENT="development")
    url_local = dev_settings_local.get_database_url()
    assert url_local.drivername == "postgresql+asyncpg"
    assert url_local.database == "supportflow_dev"
