"""Configuration management with Pydantic settings."""

import os
from functools import lru_cache
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RedisSettings(BaseSettings):
    """Redis configuration."""

    host: str = Field(default="localhost", description="Redis host")
    port: int = Field(default=6379, description="Redis port")
    db: int = Field(default=0, description="Redis database number")
    password: str = Field(default="", description="Redis password")
    decode_responses: bool = Field(default=True, description="Decode responses as strings")
    socket_timeout: int = Field(default=5, description="Socket timeout in seconds")
    socket_connect_timeout: int = Field(default=5, description="Socket connect timeout in seconds")

    model_config = SettingsConfigDict(
        env_prefix="REDIS_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


class OpenAISettings(BaseSettings):
    """OpenAI configuration."""

    api_key: str = Field(default="", description="OpenAI API key")
    model: str = Field(default="gpt-4", description="OpenAI model to use")
    max_tokens: int = Field(default=4000, description="Maximum tokens for responses")
    temperature: float = Field(default=0.7, description="Temperature for AI responses")
    timeout: int = Field(default=60, description="API timeout in seconds")

    model_config = SettingsConfigDict(
        env_prefix="OPENAI_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


class AnthropicSettings(BaseSettings):
    """Anthropic (Claude) configuration."""

    api_key: str = Field(default="", description="Anthropic API key")
    model: str = Field(default="claude-3-5-sonnet-20241022", description="Anthropic model to use")
    max_tokens: int = Field(default=4096, description="Maximum tokens for responses")
    temperature: float = Field(default=0.7, description="Temperature for AI responses")
    timeout: int = Field(default=60, description="API timeout in seconds")

    model_config = SettingsConfigDict(
        env_prefix="ANTHROPIC_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


class AISettings(BaseSettings):
    """AI provider configuration."""

    provider: str = Field(default="anthropic", description="AI provider: 'anthropic' or 'openai'")
    
    model_config = SettingsConfigDict(
        env_prefix="AI_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


class GitHubSettings(BaseSettings):
    """GitHub configuration."""

    token: str = Field(default="", description="GitHub personal access token")
    username: str = Field(default="", description="GitHub username")
    base_url: str = Field(default="https://api.github.com", description="GitHub API base URL")
    timeout: int = Field(default=30, description="API timeout in seconds")

    model_config = SettingsConfigDict(
        env_prefix="GITHUB_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


class JIRASettings(BaseSettings):
    """JIRA configuration."""

    server: str = Field(default="", description="JIRA server URL")
    email: str = Field(default="", description="JIRA email")
    api_token: str = Field(default="", description="JIRA API token")
    project_keys: str = Field(default="", description="Comma-separated JIRA project keys")
    poll_interval: int = Field(default=300, description="Poll interval in seconds")

    model_config = SettingsConfigDict(
        env_prefix="JIRA_",
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    @property
    def project_key_list(self) -> List[str]:
        """Get project keys as a list."""
        return [key.strip() for key in self.project_keys.split(",") if key.strip()]


class ManagerSettings(BaseSettings):
    """Manager agent configuration."""

    host: str = Field(default="0.0.0.0", description="Manager API host")
    port: int = Field(default=8000, description="Manager API port")
    workflow_timeout: int = Field(default=3600, description="Workflow timeout in seconds")
    max_retries: int = Field(default=3, description="Maximum retry attempts")
    retry_backoff_base: int = Field(default=2, description="Exponential backoff base")
    retry_max_delay: int = Field(default=30, description="Maximum retry delay in seconds")
    health_check_interval: int = Field(default=30, description="Health check interval in seconds")

    model_config = SettingsConfigDict(env_prefix="MANAGER_")


class DockerSettings(BaseSettings):
    """Docker configuration."""

    network_name: str = Field(default="sde-agent-network", description="Docker network name")
    workspace_base: str = Field(
        default="/tmp/sde-agent-workspaces", description="Base directory for workspaces"
    )
    workspace_base_host: str = Field(
        default="", description="Host path for workspaces (for Docker-in-Docker scenarios)"
    )
    container_timeout: int = Field(default=300, description="Container timeout in seconds")

    model_config = SettingsConfigDict(env_prefix="DOCKER_")


class LoggingSettings(BaseSettings):
    """Logging configuration."""

    level: str = Field(default="INFO", description="Log level")
    format: str = Field(default="json", description="Log format (json or text)")

    model_config = SettingsConfigDict(env_prefix="LOG_")


class Settings(BaseSettings):
    """Main application settings."""

    redis: RedisSettings = Field(default_factory=RedisSettings)
    openai: OpenAISettings = Field(default_factory=OpenAISettings)
    anthropic: AnthropicSettings = Field(default_factory=AnthropicSettings)
    ai: AISettings = Field(default_factory=AISettings)
    github: GitHubSettings = Field(default_factory=GitHubSettings)
    jira: JIRASettings = Field(default_factory=JIRASettings)
    manager: ManagerSettings = Field(default_factory=ManagerSettings)
    docker: DockerSettings = Field(default_factory=DockerSettings)
    logging: LoggingSettings = Field(default_factory=LoggingSettings)

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()

