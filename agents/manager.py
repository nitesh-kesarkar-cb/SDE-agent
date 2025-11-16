"""Manager/Orchestrator agent implementation."""

import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

try:
    import redis.exceptions as redis_exceptions
except ImportError:
    redis_exceptions = None

from agents.base_agent import BaseAgent
from config.settings import get_settings
from models.events import AgentEvent, BugEvent, EventType
from models.workflow import WorkflowContext, WorkflowState
from utils.docker_manager import DockerManager
from utils.github_helper import GitHubHelper
from utils.logger import get_logger
from utils.redis_client import RedisClient


class ManagerAgent(BaseAgent):
    """Central orchestrator managing workflow state and agent coordination."""

    def __init__(self) -> None:
        """Initialize Manager agent."""
        super().__init__("manager")
        self.settings = get_settings()
        self.workflows: Dict[str, WorkflowContext] = {}
        self.agents: Dict[str, BaseAgent] = {}
        self.docker_manager = DockerManager()
        self.github_helper = GitHubHelper()
        self._workflow_tasks: Dict[str, asyncio.Task] = {}

    async def initialize(self) -> None:
        """Initialize manager and all agents."""
        await super().initialize()
        # Try to create Docker network, but don't fail if Docker isn't available
        try:
            await self.docker_manager.create_network()
        except Exception as e:
            self.logger.warning("Docker network creation skipped", error=str(e))
        await self.initialize_agents()
        self.logger.info("Manager agent initialized")

    async def initialize_agents(self) -> None:
        """Initialize all specialized agents."""
        from agents.env_setup import EnvSetupAgent
        from agents.jira_monitor import JIRAMonitorAgent

        self.agents["jira_monitor"] = JIRAMonitorAgent()
        self.agents["env_setup"] = EnvSetupAgent()
        # Bug fixer and PR manager will be initialized on demand

        for agent_name, agent in self.agents.items():
            await agent.initialize()
            self.logger.info("Agent initialized", agent=agent_name)

    async def _agent_health_check(self) -> None:
        """Check health of all agents."""
        for agent_name, agent in self.agents.items():
            health = await agent.health_check()
            if not health.get("status") == "healthy":
                self.logger.warning("Agent unhealthy", agent=agent_name, health=health)

    async def start(self) -> None:
        """Start manager and workflow orchestration."""
        self._running = True

        # Start all agents
        for agent in self.agents.values():
            await agent.start()

        # Start workflow orchestration
        asyncio.create_task(self.start_workflow_orchestration())
        asyncio.create_task(self.monitor_agent_health())

        self.logger.info("Manager agent started")

    async def stop(self) -> None:
        """Stop manager and all agents."""
        self._running = False

        # Stop all workflows
        for workflow_id in list(self.workflows.keys()):
            await self.stop_workflow(workflow_id)

        # Stop all agents
        for agent in self.agents.values():
            await agent.stop()

        await super().cleanup()
        self.logger.info("Manager agent stopped")

    async def start_workflow_orchestration(self) -> None:
        """Start monitoring Redis queue for workflow events."""
        while self._running:
            try:
                # Monitor JIRA events queue (non-blocking with short timeout)
                try:
                    event_data = await self.redis_client.pop_queue("jira:events", timeout=1)
                    if event_data:
                        await self.handle_workflow_event(event_data)
                except (TimeoutError, asyncio.TimeoutError) as e:
                    # Expected timeout when queue is empty - silently ignore
                    pass
                except Exception as e:
                    # Check if it's a Redis timeout exception or timeout-related error
                    is_timeout = (
                        isinstance(e, (TimeoutError, asyncio.TimeoutError))
                        or (redis_exceptions and isinstance(e, redis_exceptions.TimeoutError))
                        or "timeout" in str(e).lower()
                        or "timed out" in str(e).lower()
                    )
                    if not is_timeout:
                        self.logger.warning("Error reading jira:events queue", error=str(e))

                # Monitor workflow-specific event queues for active workflows (non-blocking)
                for workflow_id in list(self.workflows.keys()):
                    try:
                        # Use very short timeout to avoid blocking
                        event_data = await self.redis_client.pop_queue(f"workflow:{workflow_id}:events", timeout=0.1)
                        if event_data:
                            await self.handle_workflow_event(event_data)
                    except (TimeoutError, asyncio.TimeoutError) as e:
                        # Expected timeout when queue is empty - silently ignore
                        pass
                    except Exception as e:
                        # Check if it's a Redis timeout exception or timeout-related error
                        is_timeout = (
                            isinstance(e, (TimeoutError, asyncio.TimeoutError))
                            or (redis_exceptions and isinstance(e, redis_exceptions.TimeoutError))
                            or "timeout" in str(e).lower()
                            or "timed out" in str(e).lower()
                        )
                        if not is_timeout:
                            self.logger.warning("Error reading workflow event queue", workflow_id=workflow_id, error=str(e))

                # Check for workflow timeouts
                await self._check_workflow_timeouts()

                await asyncio.sleep(0.5)
            except (TimeoutError, asyncio.TimeoutError) as e:
                # Redis timeout errors are expected when queues are empty - don't log as errors
                pass
            except Exception as e:
                # Check if it's a Redis timeout exception or timeout-related error
                is_timeout = (
                    isinstance(e, (TimeoutError, asyncio.TimeoutError))
                    or (redis_exceptions and isinstance(e, redis_exceptions.TimeoutError))
                    or "timeout" in str(e).lower()
                    or "timed out" in str(e).lower()
                )
                if not is_timeout:
                    self.logger.error("Error in workflow orchestration", error=str(e))
                await asyncio.sleep(5)

    async def handle_workflow_event(self, event_data: str) -> None:
        """Handle workflow event from queue."""
        try:
            event = AgentEvent.from_json(event_data)

            if event.event_type == EventType.BUG_DETECTED:
                await self._handle_bug_detected(event)
            elif event.event_type == EventType.ENV_SETUP_COMPLETED:
                await self._handle_env_setup_completed(event)
            elif event.event_type == EventType.FIX_COMPLETED:
                await self._handle_fix_completed(event)
            elif event.event_type == EventType.PR_CREATED:
                await self._handle_pr_created(event)
            elif event.event_type == EventType.ENV_SETUP_FAILED:
                await self._handle_workflow_error(event.workflow_id, "Environment setup failed")
            elif event.event_type == EventType.FIX_FAILED:
                await self._handle_workflow_error(event.workflow_id, "Bug fix failed")
            elif event.event_type == EventType.PR_FAILED:
                await self._handle_workflow_error(event.workflow_id, "PR creation failed")

        except Exception as e:
            self.logger.error("Failed to handle workflow event", error=str(e), event_data=event_data)

    async def _handle_bug_detected(self, event: AgentEvent) -> None:
        """Handle bug detection event."""
        workflow_id = str(uuid.uuid4())
        bug_info = event.data

        self.logger.info("=== WORKFLOW START ===", workflow_id=workflow_id, bug_key=bug_info.get("bug_key"))

        context = WorkflowContext(
            workflow_id=workflow_id,
            state=WorkflowState.SETTING_UP,
            bug_info=bug_info,
        )

        self.workflows[workflow_id] = context
        await self._save_workflow_state(context)

        # Extract repository URL from bug info (assuming it's in metadata)
        repo_url = bug_info.get("repository_url")
        if not repo_url:
            self.logger.error("No repository URL in bug info", workflow_id=workflow_id, bug_info_keys=list(bug_info.keys()))
            await self._handle_workflow_error(workflow_id, "No repository URL specified")
            return

        context.repository_url = repo_url
        self.logger.info("Repository URL extracted", workflow_id=workflow_id, repository_url=repo_url)

        # Start environment setup
        self.logger.info("Starting environment setup step", workflow_id=workflow_id)
        await self.execute_workflow_step(workflow_id, "env_setup")

    async def _handle_env_setup_completed(self, event: AgentEvent) -> None:
        """Handle environment setup completion."""
        workflow_id = event.workflow_id
        if workflow_id not in self.workflows:
            return

        context = self.workflows[workflow_id]
        context.update_state(WorkflowState.FIXING)
        context.container_id = event.data.get("container_id")
        await self._save_workflow_state(context)

        # Start bug fixing
        await self.execute_workflow_step(workflow_id, "bug_fix")

    async def _handle_fix_completed(self, event: AgentEvent) -> None:
        """Handle bug fix completion."""
        workflow_id = event.workflow_id
        if workflow_id not in self.workflows:
            return

        context = self.workflows[workflow_id]
        context.update_state(WorkflowState.VERIFYING)
        context.fix_summary = event.data.get("fix_summary")
        context.test_results = event.data.get("test_results")
        await self._save_workflow_state(context)

        # Start verification
        await self.execute_workflow_step(workflow_id, "verify")

    async def _handle_pr_created(self, event: AgentEvent) -> None:
        """Handle PR creation."""
        workflow_id = event.workflow_id
        if workflow_id not in self.workflows:
            return

        context = self.workflows[workflow_id]
        context.update_state(WorkflowState.COMPLETED)
        context.pr_number = event.data.get("pr_number")
        await self._save_workflow_state(context)

        self.logger.info("Workflow completed", workflow_id=workflow_id)

    async def _handle_workflow_error(self, workflow_id: str, error_message: str) -> None:
        """Handle workflow error."""
        if workflow_id not in self.workflows:
            return

        context = self.workflows[workflow_id]
        context.update_state(WorkflowState.FAILED, error_message=error_message)
        await self._save_workflow_state(context)

        # Send to dead letter queue
        await self.redis_client.push_queue("dlq:failed", context.to_dict())

        self.logger.error("Workflow failed", workflow_id=workflow_id, error=error_message)

    async def execute_workflow_step(self, workflow_id: str, step: str) -> None:
        """Execute a workflow step."""
        if workflow_id not in self.workflows:
            self.logger.warning("Workflow not found", workflow_id=workflow_id, step=step)
            return

        context = self.workflows[workflow_id]
        self.logger.info("Executing workflow step", workflow_id=workflow_id, step=step, current_state=context.state.value)

        try:
            if step == "env_setup":
                await self._execute_env_setup(context)
            elif step == "bug_fix":
                await self._execute_bug_fix(context)
            elif step == "verify":
                await self._execute_verification(context)
            elif step == "create_pr":
                await self._execute_create_pr(context)
            self.logger.info("Workflow step completed", workflow_id=workflow_id, step=step)
        except Exception as e:
            self.logger.error("Workflow step failed", workflow_id=workflow_id, step=step, error=str(e), error_type=type(e).__name__)
            await self._handle_workflow_error(workflow_id, f"Step {step} failed: {str(e)}")

    async def _execute_env_setup(self, context: WorkflowContext) -> None:
        """Execute environment setup step."""
        self.logger.info("=== ENVIRONMENT SETUP START ===", workflow_id=context.workflow_id, repo_url=context.repository_url)
        
        from agents.env_setup import EnvSetupAgent

        env_agent = self.agents.get("env_setup")
        if not env_agent:
            self.logger.info("Initializing environment setup agent", workflow_id=context.workflow_id)
            env_agent = EnvSetupAgent()
            await env_agent.initialize()
            self.agents["env_setup"] = env_agent

        # Call environment setup directly
        try:
            self.logger.info("Calling setup_environment", workflow_id=context.workflow_id)
            setup_result = await env_agent.setup_environment(context.workflow_id, context.repository_url or "")
            self.logger.info("=== ENVIRONMENT SETUP COMPLETED ===", workflow_id=context.workflow_id)
            
            # Update workflow state and move to next step
            # Since we're calling setup_environment directly, handle state transition here
            context.update_state(WorkflowState.FIXING)
            context.container_id = setup_result.get("container_id")
            await self._save_workflow_state(context)
            
            # Start bug fixing step
            self.logger.info("Environment setup completed, starting bug fix step", workflow_id=context.workflow_id)
            await self.execute_workflow_step(context.workflow_id, "bug_fix")
        except Exception as e:
            self.logger.error("=== ENVIRONMENT SETUP FAILED ===", workflow_id=context.workflow_id, error=str(e), error_type=type(e).__name__)
            await self._handle_workflow_error(context.workflow_id, f"Environment setup failed: {str(e)}")

    async def _execute_bug_fix(self, context: WorkflowContext) -> None:
        """Execute bug fix step."""
        self.logger.info("=== BUG FIX START ===", workflow_id=context.workflow_id, bug_key=context.bug_info.get("bug_key") if context.bug_info else None)
        
        from agents.bug_fixer import BugFixerAgent

        self.logger.info("Initializing bug fixer agent", workflow_id=context.workflow_id)
        agent = BugFixerAgent()
        await agent.initialize()

        # Get workspace path from workflow context
        workspace_path = self.docker_manager.workspace_base / context.workflow_id
        self.logger.info("Workspace path determined", workflow_id=context.workflow_id, workspace_path=str(workspace_path), container_id=context.container_id)

        try:
            self.logger.info("Calling fix_bug", workflow_id=context.workflow_id)
            fix_result = await agent.fix_bug(
                context.workflow_id,
                context.bug_info or {},
                context.container_id or "",
                str(workspace_path),
            )
            self.logger.info("Bug fix completed", workflow_id=context.workflow_id, fix_summary=fix_result.get("fix_summary", "")[:100] if fix_result.get("fix_summary") else None)

            # Store modified files in context metadata for PR creation
            context.metadata["modified_files"] = fix_result.get("modified_files", [])
            context.metadata["test_files"] = fix_result.get("test_files", [])
            context.fix_summary = fix_result.get("fix_summary")
            context.test_results = fix_result.get("test_results")
            await self._save_workflow_state(context)

            # Publish completion event
            completion_event = AgentEvent(
                event_type=EventType.FIX_COMPLETED,
                agent_name="manager",
                timestamp=datetime.utcnow(),
                data={
                    "workflow_id": context.workflow_id,
                    "fix_summary": fix_result.get("fix_summary"),
                    "test_results": fix_result.get("test_results"),
                    "modified_files": fix_result.get("modified_files", []),
                    "test_files": fix_result.get("test_files", []),
                },
                workflow_id=context.workflow_id,
            )

            await self.redis_client.push_queue(f"workflow:{context.workflow_id}:events", completion_event.to_json())
            await self._handle_fix_completed(completion_event)

        except Exception as e:
            self.logger.error("=== BUG FIX FAILED ===", workflow_id=context.workflow_id, error=str(e), error_type=type(e).__name__)
            await self._handle_workflow_error(context.workflow_id, f"Bug fix failed: {str(e)}")

    async def _execute_verification(self, context: WorkflowContext) -> None:
        """Execute verification step."""
        self.logger.info("=== VERIFICATION START ===", workflow_id=context.workflow_id)
        
        from agents.verification_agent import VerificationAgent

        self.logger.info("Initializing verification agent", workflow_id=context.workflow_id)
        agent = VerificationAgent()
        await agent.initialize()

        try:
            # Get workspace path
            workspace_path = self.docker_manager.workspace_base / context.workflow_id
            modified_files = context.metadata.get("modified_files", [])
            
            # Detect project type
            if context.repository_url:
                from utils.github_helper import GitHubHelper
                github_helper = GitHubHelper()
                _, repo_name = github_helper.parse_repo_url(context.repository_url)
                repo_path = workspace_path / repo_name
            else:
                repo_path = workspace_path
            
            project_type = await self.docker_manager.detect_project_type(str(repo_path))
            
            self.logger.info("Running verification", workflow_id=context.workflow_id, modified_files=modified_files, project_type=project_type)
            
            verification_result = await agent.verify_fix(
                context.workflow_id,
                context.container_id or "",
                str(workspace_path),
                modified_files,
                project_type,
            )
            
            # Store verification results
            context.metadata["verification_results"] = verification_result
            await self._save_workflow_state(context)
            
            if verification_result.get("overall_success"):
                self.logger.info("Verification passed", workflow_id=context.workflow_id)
                
                # Publish verification completed event
                verification_event = AgentEvent(
                    event_type=EventType.VERIFICATION_COMPLETED,
                    agent_name="manager",
                    timestamp=datetime.utcnow(),
                    data={
                        "workflow_id": context.workflow_id,
                        "verification_results": verification_result,
                    },
                    workflow_id=context.workflow_id,
                )
                
                await self.redis_client.push_queue(f"workflow:{context.workflow_id}:events", verification_event.to_json())
                await self._handle_verification_completed(verification_event)
            else:
                # Verification failed - need to fix issues
                issues = verification_result.get("issues_found", [])
                self.logger.warning("Verification failed, issues found", workflow_id=context.workflow_id, issues=issues)
                
                # Check retry count
                max_retries = 3
                if context.metadata.get("verification_retry_count", 0) >= max_retries:
                    self.logger.error("Max verification retries reached", workflow_id=context.workflow_id)
                    await self._handle_workflow_error(
                        context.workflow_id,
                        f"Verification failed after {max_retries} retries. Issues: {', '.join(issues[:5])}"
                    )
                    return
                
                # Increment retry count
                context.metadata["verification_retry_count"] = context.metadata.get("verification_retry_count", 0) + 1
                await self._save_workflow_state(context)
                
                # Publish verification failed event - will trigger bug fix retry
                verification_event = AgentEvent(
                    event_type=EventType.VERIFICATION_FAILED,
                    agent_name="manager",
                    timestamp=datetime.utcnow(),
                    data={
                        "workflow_id": context.workflow_id,
                        "verification_results": verification_result,
                        "issues": issues,
                    },
                    workflow_id=context.workflow_id,
                )
                
                await self.redis_client.push_queue(f"workflow:{context.workflow_id}:events", verification_event.to_json())
                await self._handle_verification_failed(verification_event)

        except Exception as e:
            self.logger.error("=== VERIFICATION FAILED ===", workflow_id=context.workflow_id, error=str(e), error_type=type(e).__name__)
            await self._handle_workflow_error(context.workflow_id, f"Verification failed: {str(e)}")

    async def _handle_verification_completed(self, event: AgentEvent) -> None:
        """Handle verification completion - proceed to PR creation."""
        workflow_id = event.workflow_id
        if workflow_id not in self.workflows:
            return

        context = self.workflows[workflow_id]
        context.update_state(WorkflowState.CREATING_PR)
        context.metadata["verification_results"] = event.data.get("verification_results", {})
        await self._save_workflow_state(context)

        # Start PR creation
        await self.execute_workflow_step(workflow_id, "create_pr")

    async def _handle_verification_failed(self, event: AgentEvent) -> None:
        """Handle verification failure - retry bug fix with issues."""
        workflow_id = event.workflow_id
        if workflow_id not in self.workflows:
            return

        context = self.workflows[workflow_id]
        issues = event.data.get("issues", [])
        verification_results = event.data.get("verification_results", {})
        
        # Update bug info with verification issues for better context
        if context.bug_info:
            context.bug_info["verification_issues"] = issues
            context.bug_info["verification_results"] = verification_results
        
        context.update_state(WorkflowState.FIXING)
        await self._save_workflow_state(context)

        self.logger.info("Retrying bug fix with verification issues", workflow_id=workflow_id, issues=issues)
        
        # Retry bug fix with verification issues as context
        await self.execute_workflow_step(workflow_id, "bug_fix")

    async def _execute_create_pr(self, context: WorkflowContext) -> None:
        """Execute PR creation step."""
        self.logger.info("=== PR CREATION START ===", workflow_id=context.workflow_id, repository_url=context.repository_url)
        
        from agents.pr_manager import PRManagerAgent

        self.logger.info("Initializing PR manager agent", workflow_id=context.workflow_id)
        agent = PRManagerAgent()
        await agent.initialize()

        try:
            self.logger.info("Creating pull request", workflow_id=context.workflow_id)
            # Get modified files from metadata
            modified_files = context.metadata.get("modified_files", [])
            test_files = context.metadata.get("test_files", [])
            bug_info = context.bug_info or {}
            verification_results = context.metadata.get("verification_results")
            
            # Pass verification results to PR manager via bug_info
            if verification_results:
                bug_info = bug_info.copy() if bug_info else {}
                bug_info["verification_results"] = verification_results
            
            pr_result = await agent.create_pull_request(
                context.workflow_id,
                context.repository_url or "",
                context.fix_summary or "",
                context.test_results or {},
                modified_files=modified_files,
                test_files=test_files,
                bug_info=bug_info,
            )
            self.logger.info("PR created successfully", workflow_id=context.workflow_id, pr_number=pr_result.get("pr_number"), pr_url=pr_result.get("pr_url"))

            # Publish completion event
            pr_event = AgentEvent(
                event_type=EventType.PR_CREATED,
                agent_name="manager",
                timestamp=datetime.utcnow(),
                data={
                    "workflow_id": context.workflow_id,
                    "pr_number": pr_result.get("pr_number"),
                    "pr_url": pr_result.get("pr_url"),
                },
                workflow_id=context.workflow_id,
            )

            await self.redis_client.push_queue(f"workflow:{context.workflow_id}:events", pr_event.to_json())
            await self._handle_pr_created(pr_event)

        except Exception as e:
            self.logger.error("=== PR CREATION FAILED ===", workflow_id=context.workflow_id, error=str(e), error_type=type(e).__name__)
            await self._handle_workflow_error(context.workflow_id, f"PR creation failed: {str(e)}")

    async def monitor_agent_health(self) -> None:
        """Monitor health of all agents."""
        while self._running:
            await self.health_check()
            await asyncio.sleep(self.settings.manager.health_check_interval)

    async def pause_workflow(self, workflow_id: str) -> None:
        """Pause a workflow."""
        if workflow_id not in self.workflows:
            raise ValueError(f"Workflow {workflow_id} not found")

        context = self.workflows[workflow_id]
        context.update_state(WorkflowState.PAUSED)
        await self._save_workflow_state(context)

        # Cancel workflow task if running
        if workflow_id in self._workflow_tasks:
            self._workflow_tasks[workflow_id].cancel()

        self.logger.info("Workflow paused", workflow_id=workflow_id)

    async def resume_workflow(self, workflow_id: str) -> None:
        """Resume a paused workflow."""
        if workflow_id not in self.workflows:
            raise ValueError(f"Workflow {workflow_id} not found")

        context = self.workflows[workflow_id]
        if context.state != WorkflowState.PAUSED:
            raise ValueError(f"Workflow {workflow_id} is not paused")

        # Determine next state based on current progress
        if context.container_id:
            if context.fix_summary:
                context.update_state(WorkflowState.CREATING_PR)
                await self.execute_workflow_step(workflow_id, "create_pr")
            else:
                context.update_state(WorkflowState.FIXING)
                await self.execute_workflow_step(workflow_id, "bug_fix")
        else:
            context.update_state(WorkflowState.SETTING_UP)
            await self.execute_workflow_step(workflow_id, "env_setup")

        await self._save_workflow_state(context)
        self.logger.info("Workflow resumed", workflow_id=workflow_id)

    async def stop_workflow(self, workflow_id: str) -> None:
        """Stop a workflow."""
        if workflow_id not in self.workflows:
            return

        context = self.workflows[workflow_id]

        # Cleanup resources
        if context.container_id:
            await self.docker_manager.stop_container(context.container_id)

        await self.docker_manager.cleanup_workspace(workflow_id)

        # Cancel task if running
        if workflow_id in self._workflow_tasks:
            self._workflow_tasks[workflow_id].cancel()
            del self._workflow_tasks[workflow_id]

        del self.workflows[workflow_id]
        await self.redis_client.delete(f"workflow:{workflow_id}:state")

        self.logger.info("Workflow stopped", workflow_id=workflow_id)

    async def retry_with_backoff(
        self, func: Any, max_retries: Optional[int] = None, *args: Any, **kwargs: Any
    ) -> Any:
        """Retry function with exponential backoff."""
        max_retries = max_retries or self.settings.manager.max_retries
        base_delay = self.settings.manager.retry_backoff_base
        max_delay = self.settings.manager.retry_max_delay

        for attempt in range(max_retries):
            try:
                return await func(*args, **kwargs)
            except Exception as e:
                if attempt == max_retries - 1:
                    raise

                delay = min(base_delay ** attempt, max_delay)
                self.logger.warning(
                    "Retrying after error",
                    attempt=attempt + 1,
                    max_retries=max_retries,
                    delay=delay,
                    error=str(e),
                )
                await asyncio.sleep(delay)

    async def _save_workflow_state(self, context: WorkflowContext) -> None:
        """Save workflow state to Redis."""
        await self.redis_client.set(
            f"workflow:{context.workflow_id}:state",
            context.to_dict(),
            ttl=self.settings.manager.workflow_timeout,
        )

    async def get_workflow(self, workflow_id: str) -> Optional[WorkflowContext]:
        """Get workflow context."""
        if workflow_id in self.workflows:
            return self.workflows[workflow_id]

        # Try to load from Redis
        state_data = await self.redis_client.get(f"workflow:{workflow_id}:state")
        if state_data:
            import json
            data = json.loads(state_data) if isinstance(state_data, str) else state_data
            context = WorkflowContext.from_dict(data)
            self.workflows[workflow_id] = context
            return context

        return None

    async def get_workflow_metrics(self) -> Dict[str, Any]:
        """Get workflow metrics."""
        total = len(self.workflows)
        by_state = {}
        for context in self.workflows.values():
            state = context.state.value
            by_state[state] = by_state.get(state, 0) + 1

        return {
            "total_workflows": total,
            "by_state": by_state,
            "active_workflows": total - by_state.get(WorkflowState.COMPLETED.value, 0) - by_state.get(WorkflowState.FAILED.value, 0),
        }

    async def _check_workflow_timeouts(self) -> None:
        """Check for timed-out workflows."""
        current_time = datetime.utcnow()
        timeout_delta = timedelta(seconds=self.settings.manager.workflow_timeout)

        for workflow_id, context in list(self.workflows.items()):
            if current_time - context.created_at > timeout_delta:
                await self._handle_workflow_error(workflow_id, "Workflow timeout")

    async def cleanup_completed_workflows(self, max_age_hours: int = 24) -> None:
        """Cleanup completed workflows older than max_age_hours."""
        current_time = datetime.utcnow()
        max_age = timedelta(hours=max_age_hours)

        for workflow_id, context in list(self.workflows.items()):
            if context.state in (WorkflowState.COMPLETED, WorkflowState.FAILED):
                if current_time - context.updated_at > max_age:
                    await self.stop_workflow(workflow_id)

