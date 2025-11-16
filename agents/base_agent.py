"""Base agent class with common functionality."""

import asyncio
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any, Dict, Optional

from utils.logger import get_logger
from utils.redis_client import RedisClient, get_redis_client


class BaseAgent(ABC):
    """Base class for all agents with common functionality."""

    def __init__(self, name: str) -> None:
        """Initialize base agent."""
        self.name = name
        self.logger = get_logger(f"agent.{name}")
        self.redis_client: Optional[RedisClient] = None
        self._running = False
        self._health_status: Dict[str, Any] = {
            "status": "unknown",
            "last_check": None,
            "error": None,
        }

    async def initialize(self) -> None:
        """Initialize agent resources."""
        self.redis_client = await get_redis_client()
        self.logger.info("Agent initialized", agent=self.name)

    async def cleanup(self) -> None:
        """Cleanup agent resources."""
        self._running = False
        self.logger.info("Agent cleaned up", agent=self.name)

    async def health_check(self) -> Dict[str, Any]:
        """Perform health check."""
        try:
            # Check Redis connection
            if self.redis_client:
                await self.redis_client.client.ping()
            else:
                raise RuntimeError("Redis client not initialized")

            # Agent-specific health check
            await self._agent_health_check()

            self._health_status = {
                "status": "healthy",
                "last_check": datetime.utcnow().isoformat(),
                "error": None,
            }
        except Exception as e:
            self._health_status = {
                "status": "unhealthy",
                "last_check": datetime.utcnow().isoformat(),
                "error": str(e),
            }
            self.logger.error("Health check failed", agent=self.name, error=str(e))

        # Update health status in Redis
        if self.redis_client:
            await self.redis_client.set(
                f"agent:{self.name}:health",
                self._health_status,
                ttl=60,
            )

        return self._health_status

    @abstractmethod
    async def _agent_health_check(self) -> None:
        """Agent-specific health check implementation."""
        pass

    @abstractmethod
    async def start(self) -> None:
        """Start the agent."""
        pass

    @abstractmethod
    async def stop(self) -> None:
        """Stop the agent."""
        pass

    async def run_periodic_health_check(self, interval: int = 30) -> None:
        """Run periodic health checks."""
        self._running = True
        while self._running:
            await self.health_check()
            await asyncio.sleep(interval)

    def is_healthy(self) -> bool:
        """Check if agent is healthy."""
        return self._health_status.get("status") == "healthy"

