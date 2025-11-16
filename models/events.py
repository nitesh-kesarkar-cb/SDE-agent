"""Event models for inter-agent communication."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional

import json


class EventType(str, Enum):
    """Event type enumeration."""

    BUG_DETECTED = "bug_detected"
    ENV_SETUP_STARTED = "env_setup_started"
    ENV_SETUP_COMPLETED = "env_setup_completed"
    ENV_SETUP_FAILED = "env_setup_failed"
    FIX_STARTED = "fix_started"
    FIX_COMPLETED = "fix_completed"
    FIX_FAILED = "fix_failed"
    VERIFICATION_STARTED = "verification_started"
    VERIFICATION_COMPLETED = "verification_completed"
    VERIFICATION_FAILED = "verification_failed"
    PR_CREATED = "pr_created"
    PR_MERGED = "pr_merged"
    PR_FAILED = "pr_failed"
    WORKFLOW_PAUSED = "workflow_paused"
    WORKFLOW_RESUMED = "workflow_resumed"
    WORKFLOW_STOPPED = "workflow_stopped"
    AGENT_HEALTH_CHECK = "agent_health_check"


@dataclass
class AgentEvent:
    """Base event class for agent communication."""

    event_type: EventType
    agent_name: str
    timestamp: datetime
    data: Dict[str, Any]
    workflow_id: Optional[str] = None

    def to_json(self) -> str:
        """Serialize event to JSON."""
        return json.dumps(
            {
                "event_type": self.event_type.value,
                "agent_name": self.agent_name,
                "timestamp": self.timestamp.isoformat(),
                "data": self.data,
                "workflow_id": self.workflow_id,
            }
        )

    @classmethod
    def from_json(cls, json_str: str) -> "AgentEvent":
        """Deserialize event from JSON."""
        data = json.loads(json_str)
        return cls(
            event_type=EventType(data["event_type"]),
            agent_name=data["agent_name"],
            timestamp=datetime.fromisoformat(data["timestamp"]),
            data=data["data"],
            workflow_id=data.get("workflow_id"),
        )


@dataclass
class WorkflowEvent(AgentEvent):
    """Workflow-specific event."""

    workflow_id: str

    def __post_init__(self) -> None:
        """Ensure workflow_id is set."""
        if not self.workflow_id:
            raise ValueError("workflow_id is required for WorkflowEvent")


@dataclass
class BugEvent(AgentEvent):
    """Bug detection event from JIRA monitor."""

    bug_key: str = ""
    bug_summary: str = ""
    bug_description: str = ""
    priority: str = "Medium"
    components: list[str] = field(default_factory=list)
    affected_files: Optional[list[str]] = None
    repository_url: str = ""

    def __post_init__(self) -> None:
        """Initialize event data."""
        self.data = {
            "bug_key": self.bug_key,
            "bug_summary": self.bug_summary,
            "bug_description": self.bug_description,
            "priority": self.priority,
            "components": self.components,
            "affected_files": self.affected_files or [],
            "repository_url": self.repository_url,
        }
        self.event_type = EventType.BUG_DETECTED
        self.timestamp = datetime.utcnow()

