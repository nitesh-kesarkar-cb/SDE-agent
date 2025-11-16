"""Workflow state models and enums."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional


class WorkflowState(str, Enum):
    """Workflow state enumeration."""

    IDLE = "idle"
    MONITORING = "monitoring"
    SETTING_UP = "setting_up"
    FIXING = "fixing"
    VERIFYING = "verifying"
    CREATING_PR = "creating_pr"
    COMPLETED = "completed"
    FAILED = "failed"
    PAUSED = "paused"


@dataclass
class WorkflowContext:
    """Workflow context for state tracking."""

    workflow_id: str
    state: WorkflowState = WorkflowState.IDLE
    bug_info: Optional[Dict[str, Any]] = None
    repository_url: Optional[str] = None
    branch_name: Optional[str] = None
    pr_number: Optional[int] = None
    container_id: Optional[str] = None
    fix_summary: Optional[str] = None
    test_results: Optional[Dict[str, Any]] = None
    error_message: Optional[str] = None
    retry_count: int = 0
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        """Convert context to dictionary for Redis storage."""
        return {
            "workflow_id": self.workflow_id,
            "state": self.state.value,
            "bug_info": self.bug_info,
            "repository_url": self.repository_url,
            "branch_name": self.branch_name,
            "pr_number": self.pr_number,
            "container_id": self.container_id,
            "fix_summary": self.fix_summary,
            "test_results": self.test_results,
            "error_message": self.error_message,
            "retry_count": self.retry_count,
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat(),
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "WorkflowContext":
        """Create context from dictionary."""
        return cls(
            workflow_id=data["workflow_id"],
            state=WorkflowState(data["state"]),
            bug_info=data.get("bug_info"),
            repository_url=data.get("repository_url"),
            branch_name=data.get("branch_name"),
            pr_number=data.get("pr_number"),
            container_id=data.get("container_id"),
            fix_summary=data.get("fix_summary"),
            test_results=data.get("test_results"),
            error_message=data.get("error_message"),
            retry_count=data.get("retry_count", 0),
            created_at=datetime.fromisoformat(data.get("created_at", datetime.utcnow().isoformat())),
            updated_at=datetime.fromisoformat(data.get("updated_at", datetime.utcnow().isoformat())),
            metadata=data.get("metadata", {}),
        )

    def update_state(self, new_state: WorkflowState, error_message: Optional[str] = None) -> None:
        """Update workflow state."""
        self.state = new_state
        self.updated_at = datetime.utcnow()
        if error_message:
            self.error_message = error_message

