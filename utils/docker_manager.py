"""Docker container lifecycle management."""

import asyncio
import os
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

import docker
from docker.errors import DockerException

from config.settings import get_settings
from utils.logger import get_logger


class DockerManager:
    """Docker container management."""

    def __init__(self) -> None:
        """Initialize Docker manager."""
        self.settings = get_settings()
        self._client: Optional[docker.DockerClient] = None
        self.logger = get_logger("docker_manager")
        self.workspace_base = Path(self.settings.docker.workspace_base)
        self.workspace_base.mkdir(parents=True, exist_ok=True)

    @property
    def client(self) -> docker.DockerClient:
        """Get Docker client, initializing if needed."""
        if self._client is None:
            try:
                # Try to connect to Docker
                # On macOS, Docker Desktop uses ~/.docker/run/docker.sock
                # docker.from_env() should detect this, but we'll try multiple approaches
                import os
                from pathlib import Path
                
                # Check common Docker socket locations
                docker_sockets = [
                    "/var/run/docker.sock",  # Linux default
                    str(Path.home() / ".docker" / "run" / "docker.sock"),  # macOS Docker Desktop
                ]
                
                # Try docker.from_env() first (respects DOCKER_HOST env var)
                try:
                    self._client = docker.from_env()
                    self._client.ping()
                    self.logger.info("Connected to Docker via docker.from_env()")
                except Exception:
                    # If that fails, try explicit socket paths
                    connected = False
                    for socket_path in docker_sockets:
                        if os.path.exists(socket_path):
                            try:
                                self._client = docker.DockerClient(base_url=f"unix://{socket_path}")
                                self._client.ping()
                                self.logger.info("Connected to Docker", socket=socket_path)
                                connected = True
                                break
                            except Exception:
                                continue
                    
                    if not connected:
                        raise RuntimeError(
                            "Could not connect to Docker. Tried: " + ", ".join(docker_sockets)
                        )
            except Exception as e:
                self.logger.error("Failed to connect to Docker", error=str(e))
                raise RuntimeError(
                    "Docker is not running or not accessible. "
                    "Please start Docker Desktop and ensure the Docker daemon is running. "
                    f"Error: {str(e)}"
                ) from e
        return self._client

    async def create_network(self) -> None:
        """Create Docker network if it doesn't exist."""
        try:
            # Access client property which will initialize Docker connection
            client = self.client
            # Try to find network by name (exact match or with docker-compose prefix)
            networks = client.networks.list(names=[self.settings.docker.network_name])
            
            # Also check for docker-compose prefixed network name
            if not networks:
                # Docker Compose prefixes network names with project name
                all_networks = client.networks.list()
                for net in all_networks:
                    if self.settings.docker.network_name in net.name:
                        self.logger.info("Found existing Docker network", network=net.name)
                        return
            
            # Create network if it doesn't exist
            if not networks:
                client.networks.create(
                    self.settings.docker.network_name,
                    driver="bridge",
                )
                self.logger.info("Docker network created", network=self.settings.docker.network_name)
            else:
                self.logger.info("Docker network already exists", network=self.settings.docker.network_name)
        except (DockerException, RuntimeError) as e:
            # Docker not available - log warning but don't fail startup
            # Docker will be required when actually running workflows
            self.logger.warning(
                "Docker not available - network creation skipped. Docker will be required for workflows.",
                error=str(e)
            )
            # Don't raise - allow app to start without Docker

    async def create_workspace(self, workflow_id: str) -> Path:
        """Create isolated workspace directory."""
        workspace_path = self.workspace_base / workflow_id
        workspace_path.mkdir(parents=True, exist_ok=True)
        self.logger.info("Workspace created", workflow_id=workflow_id, path=str(workspace_path))
        return workspace_path

    async def cleanup_workspace(self, workflow_id: str) -> None:
        """Cleanup workspace directory."""
        workspace_path = self.workspace_base / workflow_id
        if workspace_path.exists():
            shutil.rmtree(workspace_path)
            self.logger.info("Workspace cleaned up", workflow_id=workflow_id)

    async def detect_project_type(self, repo_path: str) -> str:
        """Detect project type from repository."""
        repo_path_obj = Path(repo_path)

        # Check for common project files
        if (repo_path_obj / "package.json").exists():
            return "nodejs"
        elif (repo_path_obj / "requirements.txt").exists() or (repo_path_obj / "pyproject.toml").exists():
            return "python"
        elif (repo_path_obj / "pom.xml").exists():
            return "java"
        elif (repo_path_obj / "go.mod").exists():
            return "go"
        elif (repo_path_obj / "Cargo.toml").exists():
            return "rust"
        elif (repo_path_obj / "Gemfile").exists():
            return "ruby"
        else:
            return "unknown"

    async def setup_environment(
        self, workflow_id: str, repo_path: str, project_type: str
    ) -> Dict[str, Any]:
        """Set up development environment based on project type."""
        self.logger.info("=== DOCKER SETUP START ===", workflow_id=workflow_id, project_type=project_type, repo_path=repo_path)
        try:
            repo_path_obj = Path(repo_path)

            setup_commands = {
                "nodejs": ["npm install"],
                "python": ["pip install -r requirements.txt"] if (repo_path_obj / "requirements.txt").exists() else ["pip install -e ."],
                "java": ["mvn clean install -DskipTests"],
                "go": ["go mod download"],
                "rust": ["cargo fetch"],
                "ruby": ["bundle install"],
            }

            commands = setup_commands.get(project_type, [])
            self.logger.info("Setup commands determined", workflow_id=workflow_id, commands=commands)

            if not commands:
                self.logger.warning("No setup commands for project type", project_type=project_type)
                return {"status": "skipped", "project_type": project_type}

            # Run setup commands in container
            self.logger.info("Creating and starting container", workflow_id=workflow_id)
            container = await self._run_setup_container(workflow_id, repo_path, commands, project_type)
            self.logger.info("Container ready", workflow_id=workflow_id, container_id=container.id[:12])

            result = {
                "status": "completed",
                "project_type": project_type,
                "container_id": container.id,
            }
            self.logger.info("=== DOCKER SETUP COMPLETED ===", workflow_id=workflow_id, result=result)
            return result
        except Exception as e:
            self.logger.error("=== DOCKER SETUP FAILED ===", workflow_id=workflow_id, error=str(e), error_type=type(e).__name__)
            raise

    async def _run_setup_container(
        self, workflow_id: str, repo_path: str, commands: list[str], project_type: str
    ) -> Any:
        """Run setup commands in Docker container."""
        # Determine base image
        base_images = {
            "nodejs": "node:18-alpine",
            "python": "python:3.11-slim",
            "java": "maven:3.9-eclipse-temurin-17",
            "go": "golang:1.21-alpine",
            "rust": "rust:1.75-slim",
            "ruby": "ruby:3.2-alpine",
        }

        image = base_images.get(project_type, "ubuntu:22.04")

        # Pull image if it doesn't exist
        try:
            self.client.images.get(image)
            self.logger.debug("Docker image exists", image=image)
        except DockerException:
            self.logger.info("Pulling Docker image", image=image)
            # Pull image - this is a blocking operation, so run in executor
            loop = asyncio.get_event_loop()
            # Pull image and wait for completion
            def pull_image():
                self.client.images.pull(image)
            await loop.run_in_executor(None, pull_image)
            self.logger.info("Docker image pulled successfully", image=image)

        # Get network (handle docker-compose prefixed networks)
        network_name = self.settings.docker.network_name
        network_obj = None
        
        try:
            # Try to find the actual network
            networks = self.client.networks.list(names=[network_name])
            if networks:
                network_obj = networks[0]
                self.logger.info("Found network by exact name", network=network_name)
            else:
                # Check for docker-compose prefixed network
                all_networks = self.client.networks.list()
                for net in all_networks:
                    if network_name in net.name:
                        network_obj = net
                        network_name = net.name
                        self.logger.info("Found network with prefix", network=net.name, original=network_name)
                        break
                
                if not network_obj:
                    # Try to create the network
                    self.logger.warning("Network not found, attempting to create", network=network_name)
                    network_obj = self.client.networks.create(network_name, driver="bridge")
                    self.logger.info("Created new network", network=network_name)
        except Exception as e:
            self.logger.error("Network lookup failed", network=network_name, error=str(e))
            raise

        if not network_obj:
            raise RuntimeError(f"Could not find or create network: {network_name}")

        self.logger.info("Using network for container", network=network_obj.name, network_id=network_obj.id[:12])

        # Verify repo_path exists and contains expected files
        repo_path_obj = Path(repo_path)
        if not repo_path_obj.exists():
            raise RuntimeError(f"Repository path does not exist: {repo_path}")
        
        # Log what's in the repo path for debugging
        repo_contents = list(repo_path_obj.iterdir())
        self.logger.info("Repository path contents", repo_path=str(repo_path_obj), file_count=len(repo_contents), files=[f.name for f in repo_contents[:10]])
        
        # Check for common project files to verify it's the right directory
        has_package_json = (repo_path_obj / "package.json").exists()
        has_requirements_txt = (repo_path_obj / "requirements.txt").exists()
        self.logger.info("Project file check", has_package_json=has_package_json, has_requirements_txt=has_requirements_txt)

        # Convert container path to host path for Docker volume mount
        # When running in Docker, the workspace is mounted from host, so we need the host path
        import os
        container_workspace_base = self.settings.docker.workspace_base
        host_workspace_base = self.settings.docker.workspace_base_host
        
        if host_workspace_base:
            # Use configured host path - convert container path to host path
            if str(repo_path_obj).startswith(container_workspace_base):
                # Extract relative path from container workspace base
                relative_path = str(repo_path_obj)[len(container_workspace_base):].lstrip("/")
                # Build host path
                mount_path = str(Path(host_workspace_base).expanduser().resolve() / relative_path)
                self.logger.info("Converted container path to host path", 
                               container_path=str(repo_path_obj),
                               host_path=mount_path,
                               relative_path=relative_path)
            else:
                mount_path = str(repo_path_obj.absolute())
        else:
            # No host path configured - check if we're in Docker
            if os.path.exists("/.dockerenv"):
                # We're in Docker but no host path configured
                # This will likely fail, but try the container path anyway
                mount_path = str(repo_path_obj.absolute())
                self.logger.error(
                    "Running in Docker without DOCKER_WORKSPACE_BASE_HOST configured",
                    container_path=str(repo_path_obj),
                    error="Volume mount will likely fail. Set DOCKER_WORKSPACE_BASE_HOST environment variable in docker-compose.yml"
                )
            else:
                # Running on host, use path as-is
                mount_path = str(repo_path_obj.absolute())
        
        self.logger.info("Mounting repository", container_path=str(repo_path_obj), host_path=mount_path, container_mount="/workspace")
        
        container = self.client.containers.create(
            image=image,
            command="/bin/sh -c 'while true; do sleep 3600; done'",  # Keep container running
            volumes={mount_path: {"bind": "/workspace", "mode": "rw"}},
            working_dir="/workspace",
            network=network_obj.name,  # Use the actual network name found
            detach=True,
            name=f"sde-agent-{workflow_id}",
        )

        self.logger.info("Container created", container_id=container.id[:12], workflow_id=workflow_id, network=network_obj.name)
        
        # Start container
        try:
            container.start()
            self.logger.info("Container started successfully", container_id=container.id[:12])
        except Exception as e:
            self.logger.error("Failed to start container", container_id=container.id[:12], error=str(e), error_type=type(e).__name__)
            # Try to remove the container
            try:
                container.remove(force=True)
                self.logger.info("Failed container removed", container_id=container.id[:12])
            except Exception as cleanup_error:
                self.logger.warning("Failed to remove container", container_id=container.id[:12], error=str(cleanup_error))
            raise

        # Verify container can see the workspace
        self.logger.info("Verifying container workspace", workflow_id=workflow_id, container_id=container.id[:12])
        verify_result = container.exec_run("ls -la /workspace", workdir="/workspace")
        verify_output = verify_result.output.decode() if verify_result.output else ""
        self.logger.info("Container workspace contents", workflow_id=workflow_id, output=verify_output[:500])
        
        # Check if package.json exists (for nodejs projects)
        if project_type == "nodejs":
            check_result = container.exec_run("test -f /workspace/package.json", workdir="/workspace")
            if check_result.exit_code != 0:
                self.logger.error("package.json not found in container", workflow_id=workflow_id, container_id=container.id[:12])
                # List what's actually there
                list_result = container.exec_run("ls -la /workspace", workdir="/workspace")
                list_output = list_result.output.decode() if list_result.output else ""
                self.logger.error("Container directory listing", workflow_id=workflow_id, output=list_output)
                container.stop()
                container.remove()
                raise RuntimeError(f"package.json not found in /workspace. Container contents: {list_output}")

        # Execute setup commands
        self.logger.info("Executing setup commands", workflow_id=workflow_id, commands=commands, container_id=container.id[:12])
        for idx, command in enumerate(commands, 1):
            self.logger.info("Running command", workflow_id=workflow_id, command_num=idx, total=len(commands), command=command)
            exec_result = container.exec_run(
                command,
                workdir="/workspace",
            )
            
            output = exec_result.output.decode() if exec_result.output else ""
            self.logger.info(
                "Command completed",
                workflow_id=workflow_id,
                command=command,
                exit_code=exec_result.exit_code,
                output_length=len(output),
            )
            
            if exec_result.exit_code != 0:
                self.logger.error(
                    "Setup command failed",
                    workflow_id=workflow_id,
                    command=command,
                    exit_code=exec_result.exit_code,
                    output=output[:500],  # Limit output length
                )
                try:
                    container.stop()
                    container.remove()
                except:
                    pass
                raise RuntimeError(f"Setup command failed: {command}")

        self.logger.info("=== ALL SETUP COMMANDS COMPLETED ===", workflow_id=workflow_id, container_id=container.id[:12])
        return container

    async def run_command(
        self, container_id: str, command: list[str], workspace_path: str | None = None
    ) -> Dict[str, Any]:
        """Run a command in container."""
        try:
            container = self.client.containers.get(container_id)
            workdir = workspace_path if workspace_path else "/workspace"

            # Convert command list to string if needed
            if isinstance(command, list):
                cmd_str = " ".join(command)
            else:
                cmd_str = command

            exec_result = container.exec_run(
                cmd_str,
                workdir=workdir,
            )

            return {
                "success": exec_result.exit_code == 0,
                "exit_code": exec_result.exit_code,
                "output": exec_result.output.decode() if exec_result.output else "",
            }
        except Exception as e:
            self.logger.error("Failed to run command", container_id=container_id, command=command, error=str(e))
            raise

    async def run_tests(self, container_id: str, project_type: str) -> Dict[str, Any]:
        """Run tests in container."""
        try:
            container = self.client.containers.get(container_id)

            test_commands = {
                "nodejs": ["npm", "test"],
                "typescript": ["npm", "test"],
                "react": ["npm", "test"],
                "python": ["pytest"],
                "java": ["mvn", "test"],
                "go": ["go", "test", "./..."],
                "rust": ["cargo", "test"],
                "ruby": ["bundle", "exec", "rspec"],
            }

            command = test_commands.get(project_type.lower(), ["echo", "'No test command defined'"])

            return await self.run_command(container_id, command, "/workspace")
        except Exception as e:
            self.logger.error("Failed to run tests", container_id=container_id, error=str(e))
            raise

    async def stop_container(self, container_id: str) -> None:
        """Stop and remove container."""
        try:
            container = self.client.containers.get(container_id)
            container.stop()
            container.remove()
            self.logger.info("Container stopped", container_id=container_id)
        except DockerException as e:
            self.logger.warning("Container not found or already stopped", container_id=container_id, error=str(e))

    async def cleanup_containers(self, workflow_id: str) -> None:
        """Cleanup all containers for a workflow."""
        try:
            container_name = f"sde-agent-{workflow_id}"
            containers = self.client.containers.list(
                all=True,
                filters={"name": container_name},
            )
            for container in containers:
                await self.stop_container(container.id)
        except Exception as e:
            self.logger.error("Failed to cleanup containers", workflow_id=workflow_id, error=str(e))

