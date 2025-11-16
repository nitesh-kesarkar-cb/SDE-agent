"""Application entry point and startup orchestration."""

import asyncio
import signal
import sys
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI

from agents.manager import ManagerAgent
from api.routes import router, set_manager
from config.settings import get_settings
from utils.logger import setup_logging, get_logger

logger = get_logger("main")
manager_agent: ManagerAgent | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager for FastAPI."""
    global manager_agent
    
    settings = get_settings()
    setup_logging(settings.logging.level, settings.logging.format)
    
    logger.info("Starting SDE Agent system")
    
    # Initialize manager agent
    manager_agent = ManagerAgent()
    await manager_agent.initialize()
    await manager_agent.start()
    
    # Set manager in routes
    set_manager(manager_agent)
    
    logger.info("SDE Agent system started")
    
    # Yield control to FastAPI
    yield
    
    # Shutdown
    logger.info("Shutting down SDE Agent system")
    if manager_agent:
        await manager_agent.stop()
    logger.info("SDE Agent system stopped")


# Create FastAPI app at module level for uvicorn compatibility
app = FastAPI(
    title="SDE Agent API",
    description="Multi-agent AI system for automated bug fixing",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(router, prefix="/api/v1")


async def startup() -> None:
    """Application startup (for direct execution)."""
    # This is handled by lifespan now, but kept for compatibility
    pass


async def shutdown() -> None:
    """Application shutdown (for direct execution)."""
    # This is handled by lifespan now, but kept for compatibility
    pass


def setup_signal_handlers() -> None:
    """Setup signal handlers for graceful shutdown."""

    def signal_handler(sig: int, frame: Any) -> None:
        logger.info("Received shutdown signal", signal=sig)
        asyncio.create_task(shutdown())
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)


async def main() -> None:
    """Main entry point (for direct execution via python main.py)."""
    settings = get_settings()

    # Setup signal handlers
    setup_signal_handlers()

    # Start FastAPI server (lifespan will handle startup/shutdown)
    config = uvicorn.Config(
        app,  # Use module-level app
        host=settings.manager.host,
        port=settings.manager.port,
        log_level=settings.logging.level.lower(),
    )
    server = uvicorn.Server(config)

    try:
        await server.serve()
    except KeyboardInterrupt:
        logger.info("Received keyboard interrupt")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Application interrupted")
    except Exception as e:
        logger.error("Application error", error=str(e))
        sys.exit(1)

