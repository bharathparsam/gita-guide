from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
import secrets

from fastapi import FastAPI

from app.api.config import ApiSettings, load_api_settings
from app.api.errors import register_exception_handlers
from app.api.middleware import RequestBoundaryMiddleware
from app.api.routes import classification, conversation, guidance, health
from app.bootstrap import build_phase_one_service
from app.observability.logging import configure_logging, get_logger
from app.services.guidance_service import PhaseOneService


logger = get_logger("api")


def create_app(
    *,
    service_factory: Callable[[], PhaseOneService] | None = None,
    api_settings: ApiSettings | None = None,
) -> FastAPI:
    resolved_factory = service_factory or build_phase_one_service
    startup_configuration_error: Exception | None = None
    if api_settings is not None:
        resolved_api_settings = api_settings
    else:
        try:
            resolved_api_settings = load_api_settings()
        except Exception as exc:
            # Keep liveness available for deployment diagnosis, but use an
            # unguessable boundary key and never initialize the guidance service.
            startup_configuration_error = exc
            resolved_api_settings = ApiSettings(api_key=secrets.token_urlsafe(32))

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        configure_logging()
        service: PhaseOneService | None = None
        application.state.phase_one_service = None
        application.state.startup_error_stage = None
        application.state.startup_error_type = None
        application.state.startup_error_message = None
        try:
            if startup_configuration_error is not None:
                application.state.startup_error_stage = "load_api_settings"
                application.state.startup_error_type = type(
                    startup_configuration_error
                ).__name__
                application.state.startup_error_message = str(
                    startup_configuration_error
                )
                logger.error(
                    "application.configuration.failed",
                    extra={
                        "stage": "load_api_settings",
                        "error_type": type(startup_configuration_error).__name__,
                    },
                    exc_info=(
                        type(startup_configuration_error),
                        startup_configuration_error,
                        startup_configuration_error.__traceback__,
                    ),
                )
            else:
                try:
                    service = resolved_factory()
                except Exception as exc:
                    application.state.startup_error_stage = (
                        "initialize_phase_one_service"
                    )
                    application.state.startup_error_type = type(exc).__name__
                    if isinstance(exc, ValueError):
                        application.state.startup_error_message = str(exc)
                    logger.exception(
                        "application.startup.failed",
                        extra={
                            "stage": "initialize_phase_one_service",
                            "error_type": type(exc).__name__,
                        },
                    )
                else:
                    application.state.phase_one_service = service
            yield
        finally:
            if service is not None:
                service.close()
            application.state.phase_one_service = None

    application = FastAPI(
        title="Gita Guide API",
        version="1.0.0",
        lifespan=lifespan,
    )
    application.state.api_settings = resolved_api_settings
    application.add_middleware(
        RequestBoundaryMiddleware,
        max_request_body_bytes=resolved_api_settings.max_request_body_bytes,
    )

    register_exception_handlers(application)
    for router in (
        health.router,
        classification.router,
        guidance.router,
        conversation.router,
    ):
        application.include_router(router)
    return application


app = create_app()
