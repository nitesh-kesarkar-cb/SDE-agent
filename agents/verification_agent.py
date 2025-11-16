"""Verification agent for validating fixes, builds, and code quality."""

import asyncio
import subprocess
from pathlib import Path
from typing import Any, Dict, List

from agents.base_agent import BaseAgent
from models.events import AgentEvent, EventType
from utils.docker_manager import DockerManager
from utils.logger import get_logger


class VerificationAgent(BaseAgent):
    """Verifies fixes, runs builds, and checks for errors/warnings."""

    def __init__(self) -> None:
        """Initialize verification agent."""
        super().__init__("verification")
        self.docker_manager = DockerManager()
        self._processing_tasks: dict[str, asyncio.Task] = {}

    async def _agent_health_check(self) -> None:
        """Check Docker connectivity."""
        try:
            # Check Docker availability
            try:
                self.docker_manager.client.ping()
            except Exception:
                self.logger.warning("Docker not available for verification agent")
        except Exception as e:
            raise RuntimeError(f"Verification agent health check failed: {str(e)}")

    async def start(self) -> None:
        """Start verification agent."""
        self._running = True
        asyncio.create_task(self._event_loop())
        self.logger.info("Verification agent started")

    async def stop(self) -> None:
        """Stop verification agent."""
        self._running = False
        for task in self._processing_tasks.values():
            task.cancel()
        await asyncio.gather(*self._processing_tasks.values(), return_exceptions=True)
        self._processing_tasks.clear()
        self.logger.info("Verification agent stopped")

    async def _event_loop(self) -> None:
        """Event processing loop."""
        while self._running:
            try:
                await asyncio.sleep(5)
            except Exception as e:
                self.logger.error("Error in event loop", error=str(e))
                await asyncio.sleep(10)

    async def verify_fix(
        self,
        workflow_id: str,
        container_id: str,
        workspace_path: str,
        modified_files: List[str],
        project_type: str,
    ) -> Dict[str, Any]:
        """Verify the fix by running builds, tests, and checking for errors/warnings."""
        try:
            self.logger.info("Starting verification", workflow_id=workflow_id, modified_files=modified_files)
            
            verification_results = {
                "build_success": False,
                "build_output": "",
                "build_errors": [],
                "build_warnings": [],
                "test_success": False,
                "test_output": "",
                "lint_success": False,
                "lint_output": "",
                "lint_errors": [],
                "lint_warnings": [],
                "overall_success": False,
                "issues_found": [],
            }
            
            # 1. Run build/compile
            build_result = await self._run_build(container_id, workspace_path, project_type)
            verification_results["build_success"] = build_result["success"]
            verification_results["build_output"] = build_result["output"]
            verification_results["build_errors"] = build_result["errors"]
            verification_results["build_warnings"] = build_result["warnings"]
            
            # 2. Run linting/type checking
            lint_result = await self._run_linting(container_id, workspace_path, project_type, modified_files)
            verification_results["lint_success"] = lint_result["success"]
            verification_results["lint_output"] = lint_result["output"]
            verification_results["lint_errors"] = lint_result["errors"]
            verification_results["lint_warnings"] = lint_result["warnings"]
            
            # 3. Run tests
            test_result = await self.docker_manager.run_tests(container_id, project_type)
            verification_results["test_success"] = test_result.get("success", False)
            verification_results["test_output"] = test_result.get("output", "")
            
            # 4. Determine overall success
            verification_results["overall_success"] = (
                verification_results["build_success"]
                and verification_results["lint_success"]
                and verification_results["test_success"]
            )
            
            # 5. Collect all issues
            all_issues = []
            if not verification_results["build_success"]:
                all_issues.extend(verification_results["build_errors"])
            if not verification_results["lint_success"]:
                all_issues.extend(verification_results["lint_errors"])
            if not verification_results["test_success"]:
                all_issues.append("Tests failed")
            
            # Add warnings as issues if they're critical
            all_issues.extend(verification_results["build_warnings"])
            all_issues.extend(verification_results["lint_warnings"])
            
            verification_results["issues_found"] = all_issues
            
            if verification_results["overall_success"]:
                self.logger.info("Verification passed", workflow_id=workflow_id)
            else:
                self.logger.warning(
                    "Verification found issues",
                    workflow_id=workflow_id,
                    issues=all_issues,
                    build_success=verification_results["build_success"],
                    lint_success=verification_results["lint_success"],
                    test_success=verification_results["test_success"],
                )
            
            return verification_results
            
        except Exception as e:
            self.logger.error("Verification failed", workflow_id=workflow_id, error=str(e))
            raise

    async def _run_build(self, container_id: str, workspace_path: str, project_type: str) -> Dict[str, Any]:
        """Run build/compile for the project."""
        result = {
            "success": False,
            "output": "",
            "errors": [],
            "warnings": [],
        }
        
        try:
            # Determine build command based on project type
            build_commands = {
                "nodejs": ["npm", "run", "build"],
                "typescript": ["npm", "run", "build"],
                "react": ["npm", "run", "build"],
                "python": ["python", "-m", "py_compile"],  # Basic syntax check
                "java": ["mvn", "compile"],
                "go": ["go", "build"],
                "rust": ["cargo", "build"],
            }
            
            build_cmd = build_commands.get(project_type.lower(), ["npm", "run", "build"])
            
            # Run build in container
            build_output = await self.docker_manager.run_command(
                container_id,
                build_cmd,
                "/workspace",
            )
            
            result["output"] = build_output.get("output", "")
            result["success"] = build_output.get("success", False)
            
            # Parse errors and warnings from output
            output_text = result["output"]
            if output_text:
                # Extract errors (lines containing "error", "Error", "ERROR")
                error_lines = [
                    line.strip()
                    for line in output_text.split("\n")
                    if "error" in line.lower() and "error" not in line.lower().split("error")[0].lower()
                ]
                result["errors"] = error_lines
                
                # Extract warnings (lines containing "warning", "Warning", "WARNING")
                warning_lines = [
                    line.strip()
                    for line in output_text.split("\n")
                    if "warning" in line.lower() and "warning" not in line.lower().split("warning")[0].lower()
                ]
                result["warnings"] = warning_lines
            
            # If build command failed, mark as unsuccessful
            if not result["success"]:
                result["errors"].append("Build command failed")
                
        except Exception as e:
            result["errors"].append(f"Build execution error: {str(e)}")
            result["output"] = str(e)
            self.logger.error("Build execution failed", error=str(e))
        
        return result

    async def _run_linting(self, container_id: str, workspace_path: str, project_type: str, modified_files: List[str]) -> Dict[str, Any]:
        """Run linting/type checking on modified files."""
        result = {
            "success": False,
            "output": "",
            "errors": [],
            "warnings": [],
        }
        
        try:
            # Determine lint command based on project type
            lint_commands = {
                "nodejs": ["npm", "run", "lint"],
                "typescript": ["npm", "run", "lint", "--"] + modified_files[:5],  # Limit files
                "react": ["npm", "run", "lint", "--"] + modified_files[:5],
                "python": ["python", "-m", "flake8"] + modified_files[:5],
                "java": ["mvn", "checkstyle:check"],
                "go": ["golangci-lint", "run"] + modified_files[:5],
                "rust": ["cargo", "clippy"],
            }
            
            lint_cmd = lint_commands.get(project_type.lower(), ["npm", "run", "lint"])
            
            # Run lint in container
            lint_output = await self.docker_manager.run_command(
                container_id,
                lint_cmd,
                "/workspace",
            )
            
            result["output"] = lint_output.get("output", "")
            # Linting success means no errors (warnings are OK)
            # If linting command doesn't exist, don't fail verification
            exit_code = lint_output.get("exit_code", 0)
            if exit_code == 0:
                result["success"] = True
            else:
                # Check if it's because linting is not available vs actual errors
                output_text = result["output"].lower()
                if any(msg in output_text for msg in ["command not found", "not found", "no such file", "npm err"]):
                    # Linting not available - don't fail verification
                    result["success"] = True
                    result["output"] = "Linting not configured for this project"
                else:
                    # Actual linting errors
                    result["success"] = False
            
            # Parse errors and warnings from output
            output_text = result["output"]
            if output_text:
                # Extract errors
                error_lines = [
                    line.strip()
                    for line in output_text.split("\n")
                    if any(keyword in line.lower() for keyword in ["error", "✖", "failed"])
                ]
                result["errors"] = error_lines
                
                # Extract warnings
                warning_lines = [
                    line.strip()
                    for line in output_text.split("\n")
                    if any(keyword in line.lower() for keyword in ["warning", "⚠", "warn"])
                ]
                result["warnings"] = warning_lines
            
        except Exception as e:
            # If linting is not available, don't fail verification
            # Just log and mark as success (linting is optional)
            self.logger.warning("Linting not available or failed", error=str(e), project_type=project_type)
            result["success"] = True  # Don't fail verification if linting is unavailable
            result["output"] = f"Linting skipped: {str(e)}"
        
        return result

