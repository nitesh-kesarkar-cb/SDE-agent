"""FastAPI application setup."""

from fastapi import FastAPI

from api.routes import router


def create_app() -> FastAPI:
    """Create FastAPI application."""
    # Note: This function is kept for backward compatibility
    # The app is now created in main.py to support uvicorn direct execution
    # This function can be used if needed, but main.app is the primary instance
    app = FastAPI(
        title="SDE Agent API",
        description="Multi-agent AI system for automated bug fixing",
        version="0.1.0",
    )
    app.include_router(router, prefix="/api/v1")
    return app

