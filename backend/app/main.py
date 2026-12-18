import logging
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import api_router
from app.core.config import settings
from app.core.logging_config import configure_logging
from app.core.redis import redis_manager
from app.db.session import engine
from app.security.oidc import (
    OIDCDiscoveryClient,
    OIDCJWKSManager,
)
from app.security.oidc_tokens import PlatformAccessTokenVerifier
from app.services.storage import create_storage_backend

# Configure shared application logging
configure_logging(debug=settings.DEBUG)

logger = logging.getLogger("supportflow.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage shared application resources and their lifecycle."""

    oidc_http_client: httpx.AsyncClient | None = None
    redis_cleanup_required = False

    # Always define the state attribute, including when OIDC is disabled.
    app.state.platform_oidc_verifier = None
    app.state.platform_oidc_metadata = None
    app.state.platform_oidc_http_client = None

    try:
        # Initialize storage.
        storage = create_storage_backend(settings)
        app.state.storage = storage

        logger.info(
            "Storage backend initialised: %s",
            type(storage).__name__,
        )

        # Initialize OIDC only when explicitly enabled.
        if settings.PLATFORM_OIDC_ENABLED:
            oidc_http_client = httpx.AsyncClient(
                timeout=httpx.Timeout(settings.PLATFORM_OIDC_DISCOVERY_TIMEOUT_SECONDS),
                follow_redirects=False,
            )

            app.state.platform_oidc_http_client = oidc_http_client

            # Discover and validate the Auth0 provider.
            discovery_client = OIDCDiscoveryClient(
                settings,
                oidc_http_client,
            )

            metadata = await discovery_client.discover()

            # Initialize the shared JWKS manager.
            jwks_manager = OIDCJWKSManager(
                settings,
                oidc_http_client,
            )

            # Verify the provider's JWKS endpoint and prime its cache.
            await jwks_manager.warm_cache(metadata)

            # Construct the access-token verifier.
            verifier = PlatformAccessTokenVerifier(
                settings,
                jwks_manager,
                metadata,
            )

            app.state.platform_oidc_metadata = metadata
            app.state.platform_oidc_verifier = verifier

            logger.info("Platform OIDC runtime initialized successfully.")

        else:
            logger.info("Platform OIDC disabled; skipping provider initialization.")

        # Existing Redis initialization.
        try:
            redis_cleanup_required = True

            client = redis_manager.init_client()
            app.state.redis = client

            if settings.RATE_LIMIT_ENABLED:
                is_alive = await redis_manager.ping()

                if is_alive:
                    logger.info("Redis connection established and verified via ping.")
                elif settings.RATE_LIMIT_FAIL_OPEN:
                    logger.warning(
                        "Redis ping failed at startup; "
                        "continuing with fail-open rate limiting."
                    )
                else:
                    raise RuntimeError(
                        "Redis connection failed with fail-closed policy."
                    )
        # Best-effort cleanup: continue disposing other resources if this fails.
        except Exception as exc:
            if not settings.RATE_LIMIT_FAIL_OPEN and settings.RATE_LIMIT_ENABLED:
                raise

            logger.warning(
                "Error during Redis startup initialization: %s",
                type(exc).__name__,
            )

        yield

    finally:
        # Close Redis resources.
        if redis_cleanup_required:
            try:
                await redis_manager.close()
            # Best-effort cleanup: continue disposing other resources if this fails.
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Error during Redis disposal: %s",
                    type(exc).__name__,
                )

        # Dispose the database connection pool.
        try:
            await engine.dispose()
            logger.info("Database engine disposed successfully.")
        # Best-effort cleanup: continue disposing other resources if this fails.
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Error during database disposal: %s",
                type(exc).__name__,
            )

        # Close the shared OIDC HTTP client.
        if oidc_http_client is not None:
            try:
                await oidc_http_client.aclose()
                logger.info("Platform OIDC HTTP client closed.")
            # Best-effort cleanup: continue disposing other resources if this fails.
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Error closing OIDC HTTP client: %s",
                    type(exc).__name__,
                )

        app.state.platform_oidc_verifier = None
        app.state.platform_oidc_metadata = None
        app.state.platform_oidc_http_client = None


def create_application() -> FastAPI:
    """FastAPI application factory."""
    app = FastAPI(
        title=settings.PROJECT_NAME,
        version=settings.VERSION,
        description="SupportFlow AI backend REST API foundation.",
        openapi_url=f"{settings.API_V1_STR}/openapi.json",
        docs_url="/docs",
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    # CORS configuration
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.BACKEND_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token"],
    )

    # Consistent Error Handlers
    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
            content={
                "error": {
                    "code": exc.status_code,
                    "message": exc.detail,
                }
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "error": {
                    "code": status.HTTP_422_UNPROCESSABLE_CONTENT,
                    "message": "Validation Error",
                    "details": jsonable_encoder(exc.errors()),
                }
            },
        )

    @app.exception_handler(Exception)
    async def generic_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.exception("Unhandled server exception: %s", exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": {
                    "code": status.HTTP_500_INTERNAL_SERVER_ERROR,
                    "message": "Internal Server Error",
                }
            },
        )

    # Register API v1 routes
    app.include_router(api_router, prefix=settings.API_V1_STR)

    return app


app = create_application()
