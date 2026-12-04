import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api import api_router
from app.core.config import settings
from app.core.redis import redis_manager
from app.db.session import engine
from app.services.storage import create_storage_backend

# Configure logging
logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("supportflow.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI application lifespan managing resource cleanup."""
    # Startup:

    # Initialize storage backend.  Errors propagate unconditionally and abort
    # startup; they must never be swallowed by RATE_LIMIT_FAIL_OPEN handling.
    storage = create_storage_backend(settings)
    app.state.storage = storage
    logger.info("Storage backend initialised: %s", type(storage).__name__)

    try:
        # Initialize shared Redis connection manager and bind client to application state
        client = redis_manager.init_client()
        app.state.redis = client

        # Optional non-blocking healthcheck probe
        if settings.RATE_LIMIT_ENABLED:
            is_alive = await redis_manager.ping()
            if is_alive:
                logger.info("Redis connection established and verified via ping.")
            else:
                if settings.RATE_LIMIT_FAIL_OPEN:
                    logger.warning(
                        "Redis ping failed at startup; proceeding with fail-open rate limiting policy."
                    )
                else:
                    logger.error(
                        "Redis ping failed at startup and RATE_LIMIT_FAIL_OPEN is False."
                    )
                    raise RuntimeError(
                        "Redis connection failed with fail-closed policy."
                    )
    except Exception as exc:
        if not settings.RATE_LIMIT_FAIL_OPEN and settings.RATE_LIMIT_ENABLED:
            raise
        logger.warning("Error during Redis startup initialization: %s", exc)

    try:
        yield
    finally:
        # Shutdown: gracefully dispose Redis client and connection pool
        try:
            await redis_manager.close()
        except Exception as exc:  # noqa: BLE001
            logger.warning("Error during Redis disposal: %s", type(exc).__name__)

        # Shutdown: gracefully dispose database engine and pool even on exceptions
        try:
            await engine.dispose()
            logger.info("Database engine disposed successfully.")
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Error during database engine disposal: %s", type(exc).__name__
            )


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
