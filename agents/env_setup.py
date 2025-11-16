"""Environment setup agent."""

import asyncio
from datetime import datetime
from typing import Any, Dict

from agents.base_agent import BaseAgent
from models.events import AgentEvent, EventType
from utils.docker_manager import DockerManager
from utils.github_helper import GitHubHelper
from utils.logger import get_logger


class EnvSetupAgent(BaseAgent):
    """Sets up development environment for bug fixing."""

    def __init__(self) -> None:
        """Initialize environment setup agent."""
        super().__init__("env_setup")
        self.docker_manager = DockerManager()
        self.github_helper = GitHubHelper()
        self._processing_tasks: dict[str, asyncio.Task] = {}

    async def _agent_health_check(self) -> None:
        """Check Docker and GitHub connectivity."""
        warnings = []
        
        # Check Docker (optional - warn if not available)
        try:
            self.docker_manager.client.ping()
        except Exception as e:
            warnings.append(f"Docker not available: {str(e)}")
            # Don't fail health check - Docker is only needed when running workflows
        
        # Check GitHub (required)
        if not self.github_helper.settings.github.token:
            raise RuntimeError("GitHub token not configured")
        
        # If there are warnings but no critical errors, log them but don't fail
        if warnings:
            self.logger.warning("Health check warnings", warnings=warnings)

    async def start(self) -> None:
        """Start environment setup agent."""
        self._running = True
        asyncio.create_task(self._event_loop())
        self.logger.info("Environment setup agent started")

    async def stop(self) -> None:
        """Stop environment setup agent."""
        self._running = False
        # Cancel all processing tasks
        for task in self._processing_tasks.values():
            task.cancel()
        await asyncio.gather(*self._processing_tasks.values(), return_exceptions=True)
        self._processing_tasks.clear()
        self.logger.info("Environment setup agent stopped")

    async def _event_loop(self) -> None:
        """Event processing loop."""
        while self._running:
            try:
                # Listen for env setup events from manager
                # Check all workflow queues for ENV_SETUP_STARTED events
                # In production, use Redis pub/sub or a dedicated queue
                await asyncio.sleep(2)
            except Exception as e:
                self.logger.error("Error in event loop", error=str(e))
                await asyncio.sleep(10)

    async def setup_environment(self, workflow_id: str, repository_url: str) -> Dict[str, Any]:
        """Setup environment for a workflow."""
        self.logger.info("Setup environment called", workflow_id=workflow_id, repository_url=repository_url)
        try:
            # Create workspace
            self.logger.info("Creating workspace", workflow_id=workflow_id)
            workspace_path = await self.docker_manager.create_workspace(workflow_id)
            self.logger.info("Workspace created", workflow_id=workflow_id, workspace_path=str(workspace_path))

            # Clone repository
            self.logger.info("Cloning repository", workflow_id=workflow_id, repository_url=repository_url)
            repo_path = await self.github_helper.clone_repository(repository_url, str(workspace_path))
            self.logger.info("Repository cloned", workflow_id=workflow_id, repo_path=repo_path)

            # Detect project type
            self.logger.info("Detecting project type", workflow_id=workflow_id, repo_path=repo_path)
            project_type = await self.docker_manager.detect_project_type(repo_path)
            self.logger.info("Project type detected", workflow_id=workflow_id, project_type=project_type)

            # Setup environment
            self.logger.info("Setting up environment", workflow_id=workflow_id, project_type=project_type)
            setup_result = await self.docker_manager.setup_environment(workflow_id, repo_path, project_type)
            self.logger.info("Environment setup result", workflow_id=workflow_id, result=setup_result)

            # Publish completion event
            completion_event = AgentEvent(
                event_type=EventType.ENV_SETUP_COMPLETED,
                agent_name=self.name,
                timestamp=datetime.utcnow(),
                data={
                    "workflow_id": workflow_id,
                    "repository_url": repository_url,
                    "project_type": project_type,
                    "container_id": setup_result.get("container_id"),
                    "workspace_path": str(workspace_path),
                },
                workflow_id=workflow_id,
            )

            await self.redis_client.push_queue(f"workflow:{workflow_id}:events", completion_event.to_json())

            self.logger.info("Environment setup completed", workflow_id=workflow_id, project_type=project_type)
            return setup_result

        except Exception as e:
            self.logger.error("Environment setup failed", workflow_id=workflow_id, error=str(e))

            # Publish failure event
            failure_event = AgentEvent(
                event_type=EventType.ENV_SETUP_FAILED,
                agent_name=self.name,
                timestamp=datetime.utcnow(),
                data={"workflow_id": workflow_id, "error": str(e)},
                workflow_id=workflow_id,
            )

            await self.redis_client.push_queue(f"workflow:{workflow_id}:events", failure_event.to_json())
            raise

