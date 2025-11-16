"""REST API endpoints for workflow management."""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agents.manager import ManagerAgent
from models.events import BugEvent, EventType
from models.workflow import WorkflowState
from utils.logger import get_logger

router = APIRouter()
logger = get_logger("api")

# Global manager instance (would be injected via dependency in production)
_manager: Optional[ManagerAgent] = None


def set_manager(manager: ManagerAgent) -> None:
    """Set manager instance."""
    global _manager
    _manager = manager


def get_manager() -> ManagerAgent:
    """Get manager instance."""
    if _manager is None:
        raise HTTPException(status_code=503, detail="Manager agent not initialized")
    return _manager


class WorkflowStartRequest(BaseModel):
    """Request model for starting a workflow."""

    bug_key: str
    repository_url: str
    bug_summary: str
    bug_description: str
    priority: str = "Medium"
    components: List[str] = []


class WorkflowResponse(BaseModel):
    """Response model for workflow."""

    workflow_id: str
    state: str
    bug_info: Optional[Dict[str, Any]] = None
    repository_url: Optional[str] = None
    branch_name: Optional[str] = None
    pr_number: Optional[int] = None
    error_message: Optional[str] = None


@router.get("/health")
async def health_check() -> Dict[str, Any]:
    """System health check."""
    try:
        manager = get_manager()
        health = await manager.health_check()
        return {
            "status": "healthy" if health.get("status") == "healthy" else "unhealthy",
            "manager": health,
        }
    except Exception as e:
        logger.error("Health check failed", error=str(e))
        return {"status": "unhealthy", "error": str(e)}


@router.get("/docker/status")
async def docker_status() -> Dict[str, Any]:
    """Check Docker availability."""
    try:
        manager = get_manager()
        docker_manager = manager.docker_manager
        
        # Try to access Docker client
        try:
            client = docker_manager.client
            client.ping()
            return {
                "available": True,
                "status": "running",
                "message": "Docker is running and accessible",
            }
        except RuntimeError as e:
            return {
                "available": False,
                "status": "not_available",
                "message": str(e),
                "instructions": "Please start Docker Desktop to enable workflow execution",
            }
        except Exception as e:
            return {
                "available": False,
                "status": "error",
                "message": f"Docker connection error: {str(e)}",
                "instructions": "Please ensure Docker Desktop is running",
            }
    except Exception as e:
        logger.error("Docker status check failed", error=str(e))
        return {
            "available": False,
            "status": "error",
            "message": str(e),
        }


@router.post("/workflows/start", response_model=WorkflowResponse)
async def start_workflow(request: WorkflowStartRequest) -> WorkflowResponse:
    """Start a new workflow."""
    try:
        manager = get_manager()

        # Optional: Check Docker availability (warn but don't fail)
        docker_warning = None
        try:
            docker_manager = manager.docker_manager
            docker_manager.client.ping()
        except Exception:
            docker_warning = "Docker is not available. Workflow will fail during environment setup. Please start Docker Desktop."

        # Create bug event
        from datetime import datetime

        bug_event = BugEvent(
            event_type=EventType.BUG_DETECTED,
            agent_name="api",
            timestamp=datetime.utcnow(),
            data={},
            bug_key=request.bug_key,
            bug_summary=request.bug_summary,
            bug_description=request.bug_description,
            priority=request.priority,
            components=request.components,
            affected_files=[],
            repository_url=request.repository_url,
        )

        # Publish to queue
        await manager.redis_client.push_queue("jira:events", bug_event.to_json())

        # Wait a bit for workflow to be created
        import asyncio
        await asyncio.sleep(1)

        # Find workflow (simplified - in production would track workflow_id)
        # For MVP, return a placeholder
        response = WorkflowResponse(
            workflow_id="pending",
            state=WorkflowState.SETTING_UP.value,
            bug_info={
                "bug_key": request.bug_key,
                "bug_summary": request.bug_summary,
                "bug_description": request.bug_description,
            },
            repository_url=request.repository_url,
        )
        
        # Add warning to response if Docker not available
        if docker_warning:
            logger.warning("Workflow started but Docker not available", warning=docker_warning)
            # Note: We can't add warning to WorkflowResponse model easily, 
            # but it will be logged and the workflow will fail with a clear error
        
        return response
    except Exception as e:
        logger.error("Failed to start workflow", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/workflows/{workflow_id}", response_model=WorkflowResponse)
async def get_workflow(workflow_id: str) -> WorkflowResponse:
    """Get workflow status."""
    try:
        manager = get_manager()
        context = await manager.get_workflow(workflow_id)

        if not context:
            raise HTTPException(status_code=404, detail="Workflow not found")

        return WorkflowResponse(
            workflow_id=context.workflow_id,
            state=context.state.value,
            bug_info=context.bug_info,
            repository_url=context.repository_url,
            branch_name=context.branch_name,
            pr_number=context.pr_number,
            error_message=context.error_message,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error("Failed to get workflow", workflow_id=workflow_id, error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/workflows/{workflow_id}/pause")
async def pause_workflow(workflow_id: str) -> Dict[str, Any]:
    """Pause a workflow."""
    try:
        manager = get_manager()
        await manager.pause_workflow(workflow_id)
        return {"status": "paused", "workflow_id": workflow_id}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Failed to pause workflow", workflow_id=workflow_id, error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/workflows/{workflow_id}/resume")
async def resume_workflow(workflow_id: str) -> Dict[str, Any]:
    """Resume a paused workflow."""
    try:
        manager = get_manager()
        await manager.resume_workflow(workflow_id)
        return {"status": "resumed", "workflow_id": workflow_id}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        logger.error("Failed to resume workflow", workflow_id=workflow_id, error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/workflows/{workflow_id}/stop")
async def stop_workflow(workflow_id: str) -> Dict[str, Any]:
    """Stop a workflow."""
    try:
        manager = get_manager()
        await manager.stop_workflow(workflow_id)
        return {"status": "stopped", "workflow_id": workflow_id}
    except Exception as e:
        logger.error("Failed to stop workflow", workflow_id=workflow_id, error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/workflows")
async def list_workflows() -> Dict[str, Any]:
    """List all workflows."""
    try:
        manager = get_manager()
        metrics = await manager.get_workflow_metrics()

        # Get all workflow contexts
        workflows = []
        for workflow_id, context in manager.workflows.items():
            workflows.append({
                "workflow_id": context.workflow_id,
                "state": context.state.value,
                "created_at": context.created_at.isoformat(),
                "updated_at": context.updated_at.isoformat(),
            })

        return {
            "workflows": workflows,
            "metrics": metrics,
        }
    except Exception as e:
        logger.error("Failed to list workflows", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/agents/health")
async def get_agents_health() -> Dict[str, Any]:
    """Get health status of all agents."""
    try:
        manager = get_manager()
        agent_health = {}

        for agent_name, agent in manager.agents.items():
            health = await agent.health_check()
            agent_health[agent_name] = health

        # Manager health
        manager_health = await manager.health_check()
        agent_health["manager"] = manager_health

        return {"agents": agent_health}
    except Exception as e:
        logger.error("Failed to get agent health", error=str(e))
        raise HTTPException(status_code=500, detail=str(e))

