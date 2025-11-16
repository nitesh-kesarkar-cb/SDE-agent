"""Redis client and queue/pubsub helpers."""

import json
from typing import Any, AsyncIterator, Optional

import redis.asyncio as aioredis
from redis.asyncio import Redis

from config.settings import get_settings


class RedisClient:
    """Redis client wrapper with queue and pub/sub support."""

    def __init__(self) -> None:
        """Initialize Redis client."""
        self.settings = get_settings()
        self._client: Optional[Redis] = None
        self._pubsub: Optional[Any] = None

    async def connect(self) -> None:
        """Connect to Redis."""
        if self._client is None:
            self._client = await aioredis.from_url(
                f"redis://{self.settings.redis.host}:{self.settings.redis.port}",
                db=self.settings.redis.db,
                password=self.settings.redis.password if self.settings.redis.password else None,
                decode_responses=True,
                socket_timeout=self.settings.redis.socket_timeout,
                socket_connect_timeout=self.settings.redis.socket_connect_timeout,
            )

    async def disconnect(self) -> None:
        """Disconnect from Redis."""
        if self._pubsub:
            await self._pubsub.unsubscribe()
            await self._pubsub.close()
            self._pubsub = None
        if self._client:
            await self._client.close()
            self._client = None

    @property
    def client(self) -> Redis:
        """Get Redis client."""
        if self._client is None:
            raise RuntimeError("Redis client not connected. Call connect() first.")
        return self._client

    async def set(self, key: str, value: Any, ttl: Optional[int] = None) -> None:
        """Set a key-value pair."""
        if isinstance(value, (dict, list)):
            value = json.dumps(value)
        await self.client.set(key, value, ex=ttl)

    async def get(self, key: str) -> Optional[str]:
        """Get a value by key."""
        return await self.client.get(key)

    async def delete(self, key: str) -> None:
        """Delete a key."""
        await self.client.delete(key)

    async def exists(self, key: str) -> bool:
        """Check if key exists."""
        return bool(await self.client.exists(key))

    async def push_queue(self, queue_name: str, message: Any) -> None:
        """Push message to queue."""
        if isinstance(message, (dict, list)):
            message = json.dumps(message)
        await self.client.lpush(queue_name, message)

    async def pop_queue(self, queue_name: str, timeout: int = 0) -> Optional[str]:
        """Pop message from queue (blocking)."""
        result = await self.client.brpop(queue_name, timeout=timeout)
        if result:
            return result[1]
        return None

    async def publish(self, channel: str, message: Any) -> int:
        """Publish message to channel."""
        if isinstance(message, (dict, list)):
            message = json.dumps(message)
        return await self.client.publish(channel, message)

    async def subscribe(self, channel: str) -> AsyncIterator[str]:
        """Subscribe to channel and yield messages."""
        if self._pubsub is None:
            self._pubsub = self.client.pubsub()
        await self._pubsub.subscribe(channel)
        async for message in self._pubsub.listen():
            if message["type"] == "message":
                yield message["data"]

    async def get_queue_length(self, queue_name: str) -> int:
        """Get queue length."""
        return await self.client.llen(queue_name)


# Global Redis client instance
_redis_client: Optional[RedisClient] = None


async def get_redis_client() -> RedisClient:
    """Get global Redis client instance."""
    global _redis_client
    if _redis_client is None:
        _redis_client = RedisClient()
        await _redis_client.connect()
    return _redis_client

