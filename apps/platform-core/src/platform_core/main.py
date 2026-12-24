from collections.abc import Sequence

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from platform_core.config import Settings
from platform_core.container import build_container
from platform_core.lifespan import lifespan
from platform_core.platform.extensions import load_extensions
from platform_core.platform.http.auth import install_authenticator
from platform_core.platform.http.errors import install_error_handlers, merge_error_tables
from platform_core.platform.http.health import create_health_router
from platform_core.platform.logging import configure_logging
from platform_core.platform.messaging.consumer import Subscription


def create_app(settings: Settings | None = None, subscriptions: Sequence[Subscription] = ()) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level)
    container = build_container(settings, subscriptions, load_extensions(settings.extensions))

    app = FastAPI(
        title="Platform Core",
        lifespan=lifespan,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
        openapi_url="/openapi.json" if settings.debug else None,
    )
    app.state.container = container
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(create_health_router(container.readiness_checks(), settings.readiness_timeout_seconds))
    install_authenticator(app, container.identity.authenticator)
    app.include_router(container.identity.router)
    app.include_router(container.workspaces.router)
    app.include_router(container.billing.router)
    app.include_router(container.candidate_profile.router)
    app.include_router(container.notifications.router)
    app.include_router(container.training.router)
    app.include_router(container.assessment.router)
    app.include_router(container.learning.router)
    app.include_router(container.knowledge.router)
    app.include_router(container.text_tasks_router())
    app.include_router(container.data_export.router)
    app.include_router(container.quizzes.router)
    # A module adds its own error table here together with its router.
    install_error_handlers(
        app,
        merge_error_tables(
            container.identity.errors,
            container.workspaces.errors,
            container.billing.errors,
            container.candidate_profile.errors,
            container.training.errors,
            container.assessment.errors,
            container.knowledge.errors,
            container.data_export.errors,
            container.quizzes.errors,
            *(item.errors for item in container.registrations),
        ),
    )
    for registration in container.registrations:
        for router in registration.routers:
            app.include_router(router)
    return app
