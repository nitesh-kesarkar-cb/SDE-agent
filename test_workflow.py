"""
Test script to dry-run a workflow with the provided input.
This simulates the workflow execution and logs all steps.
"""

import asyncio
import json
import sys
from datetime import datetime

from agents.manager import ManagerAgent
from config.settings import get_settings
from models.events import BugEvent, EventType
from utils.logger import setup_logging, get_logger


async def test_workflow():
    """Test workflow with provided input."""
    settings = get_settings()
    setup_logging(settings.logging.level, settings.logging.format)
    logger = get_logger("test_workflow")

    # Test input
    test_input = {
        "bug_key": "SCRUM-5",
        "repository_url": "https://github.com/niteshpk/vite-react-ts-example",
        "bug_summary": "Update the heading on the main page",
        "bug_description": "Issue - \nCurrently the main page shows the heading as - Vite + React.\n\nHow to replicate - \n1. Run the application \n2. When the main page is shown observe the text shown on the page.\n3. It shows Vite + React instead of Vite + React + Typescript Example\n\nExpected behaviour - \nThe text should be actually Vite + React + Typescript Example\n",
        "priority": "High",
        "components": ["main", "frontend"]
    }

    logger.info("=" * 80)
    logger.info("WORKFLOW DRY-RUN TEST STARTING")
    logger.info("=" * 80)
    logger.info("Test Input:", test_input=json.dumps(test_input, indent=2))

    try:
        # Initialize manager
        logger.info("Step 1: Initializing Manager Agent")
        manager = ManagerAgent()
        await manager.initialize()
        logger.info("✓ Manager initialized")

        # Create bug event
        logger.info("Step 2: Creating Bug Event")
        bug_event = BugEvent(
            event_type=EventType.BUG_DETECTED,
            agent_name="test",
            timestamp=datetime.utcnow(),
            data={},
            bug_key=test_input["bug_key"],
            bug_summary=test_input["bug_summary"],
            bug_description=test_input["bug_description"],
            priority=test_input["priority"],
            components=test_input["components"],
            affected_files=[],
            repository_url=test_input["repository_url"],
        )
        logger.info("✓ Bug event created", bug_key=bug_event.bug_key, repo_url=bug_event.repository_url)

        # Simulate workflow handling
        logger.info("Step 3: Processing Bug Event")
        await manager._handle_bug_detected(bug_event)

        # Wait a bit for async operations
        logger.info("Step 4: Waiting for workflow to process...")
        await asyncio.sleep(5)

        # Check workflow status
        workflow_ids = list(manager.workflows.keys())
        if workflow_ids:
            workflow_id = workflow_ids[-1]
            context = manager.workflows[workflow_id]
            logger.info("=" * 80)
            logger.info("WORKFLOW STATUS")
            logger.info("=" * 80)
            logger.info("Workflow ID:", workflow_id=workflow_id)
            logger.info("State:", state=context.state.value)
            logger.info("Repository URL:", repository_url=context.repository_url)
            logger.info("Container ID:", container_id=context.container_id)
            logger.info("Error Message:", error_message=context.error_message)
            logger.info("=" * 80)

            if context.state.value == "failed":
                logger.error("❌ WORKFLOW FAILED", error=context.error_message)
                return False
            elif context.state.value == "completed":
                logger.info("✅ WORKFLOW COMPLETED")
                return True
            else:
                logger.info("⏳ WORKFLOW IN PROGRESS", state=context.state.value)
                return None
        else:
            logger.error("❌ No workflow created")
            return False

    except Exception as e:
        logger.error("❌ TEST FAILED", error=str(e), error_type=type(e).__name__)
        import traceback
        logger.error("Traceback:", traceback=traceback.format_exc())
        return False
    finally:
        # Cleanup
        try:
            await manager.stop()
        except:
            pass


if __name__ == "__main__":
    result = asyncio.run(test_workflow())
    sys.exit(0 if result else 1)

