from __future__ import annotations

from fastapi import FastAPI

from app.api.routes import accounts, deployments, github, hosting, monitoring, platform, projects
from app.core.config import get_settings
from app.core.errors import register_error_handlers
from app.core.logs import configure_logging
from app.core.middleware import PlatformMiddleware


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings)
    docs_on = settings.environment != "production"
    app = FastAPI(
        title="PWeb Deployment API",
        version=settings.version,
        docs_url="/api/docs" if docs_on else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs_on else None,
    )
    app.add_middleware(PlatformMiddleware, settings=settings)
    register_error_handlers(app)
    for module in (accounts, projects, deployments, hosting, github, platform, monitoring):
        app.include_router(module.router, prefix="/api")
    return app


app = create_app()
