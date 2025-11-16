"""JIRA monitoring agent."""

import asyncio
from datetime import datetime
from typing import Set

from agents.base_agent import BaseAgent
from config.settings import get_settings
from models.events import BugEvent, EventType
from utils.jira_helper import JIRAHelper
from utils.logger import get_logger


class JIRAMonitorAgent(BaseAgent):
    """Monitors JIRA for new bugs and publishes events."""

    def __init__(self) -> None:
        """Initialize JIRA monitor agent."""
        super().__init__("jira_monitor")
        self.settings = get_settings()
        self.jira_helper = JIRAHelper()
        self.processed_bugs: Set[str] = set()
        self._monitoring_task: asyncio.Task | None = None

    async def _agent_health_check(self) -> None:
        """Check JIRA connection health."""
        try:
            # Try to fetch one issue to verify connection
            issues = await self.jira_helper.get_issues(max_results=1)
            self.logger.debug("JIRA health check passed", issues_found=len(issues))
        except Exception as e:
            raise RuntimeError(f"JIRA connection failed: {str(e)}")

    async def start(self) -> None:
        """Start monitoring JIRA."""
        self._running = True
        self._monitoring_task = asyncio.create_task(self._monitor_loop())
        self.logger.info("JIRA monitor started")

    async def stop(self) -> None:
        """Stop monitoring JIRA."""
        self._running = False
        if self._monitoring_task:
            self._monitoring_task.cancel()
            try:
                await self._monitoring_task
            except asyncio.CancelledError:
                pass
        self.logger.info("JIRA monitor stopped")

    async def _monitor_loop(self) -> None:
        """Main monitoring loop."""
        while self._running:
            try:
                await self._check_for_new_bugs()
                await asyncio.sleep(self.settings.jira.poll_interval)
            except asyncio.CancelledError:
                break
            except Exception as e:
                self.logger.error("Error in monitoring loop", error=str(e))
                await asyncio.sleep(60)  # Wait before retrying on error

    async def _check_for_new_bugs(self) -> None:
        """Check for new bugs and publish events."""
        try:
            issues = await self.jira_helper.get_issues(
                issue_type="Bug",
                status="Open",
                max_results=50,
            )

            new_bugs = [issue for issue in issues if issue["key"] not in self.processed_bugs]

            if new_bugs:
                self.logger.info("New bugs detected", count=len(new_bugs))

            for bug in new_bugs:
                await self._process_bug(bug)
                self.processed_bugs.add(bug["key"])

        except Exception as e:
            self.logger.error("Failed to check for bugs", error=str(e))

    async def _process_bug(self, bug: dict) -> None:
        """Process a bug and publish event."""
        try:
            # Extract affected files from description (simple heuristic)
            affected_files = self._extract_affected_files(bug.get("description", ""))

            event = BugEvent(
                event_type=EventType.BUG_DETECTED,  # Will be set by BugEvent.__post_init__
                agent_name=self.name,
                timestamp=datetime.utcnow(),
                data={},  # Will be set by BugEvent.__post_init__
                bug_key=bug["key"],
                bug_summary=bug["summary"],
                bug_description=bug.get("description", ""),
                priority=bug.get("priority", "Medium"),
                components=bug.get("components", []),
                affected_files=affected_files,
            )

            # Publish to JIRA events queue
            await self.redis_client.push_queue("jira:events", event.to_json())

            self.logger.info("Bug event published", bug_key=bug["key"])

        except Exception as e:
            self.logger.error("Failed to process bug", bug_key=bug.get("key"), error=str(e))

    def _extract_affected_files(self, description: str) -> list[str]:
        """Extract affected files from bug description (simple heuristic)."""
        # Look for common patterns like file paths, imports, etc.
        files = []
        lines = description.split("\n")

        for line in lines:
            line = line.strip()
            # Look for file paths
            if any(ext in line for ext in [".py", ".js", ".java", ".go", ".rs", ".ts", ".tsx"]):
                # Extract potential file paths
                parts = line.split()
                for part in parts:
                    if any(ext in part for ext in [".py", ".js", ".java", ".go", ".rs", ".ts", ".tsx"]):
                        # Clean up the path
                        file_path = part.split(":")[0].strip("`\"'()[]")
                        if "/" in file_path or file_path.endswith((".py", ".js", ".java", ".go", ".rs", ".ts", ".tsx")):
                            files.append(file_path)

        return list(set(files))  # Remove duplicates

