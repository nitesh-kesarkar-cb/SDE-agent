"""JIRA API client with rate limiting."""

import asyncio
import time
from typing import Any, Dict, List, Optional

from jira import JIRA
from jira.exceptions import JIRAError

from config.settings import get_settings
from utils.logger import get_logger


class JIRAHelper:
    """JIRA operations helper."""

    def __init__(self) -> None:
        """Initialize JIRA helper."""
        self.settings = get_settings()
        self.jira = JIRA(
            server=self.settings.jira.server,
            basic_auth=(self.settings.jira.email, self.settings.jira.api_token),
            options={"rest_api_version": "3"},
        )
        self.logger = get_logger("jira_helper")
        self._last_request_time = 0.0
        self._min_request_interval = 0.5  # Rate limiting: max 2 requests per second

    async def _rate_limit(self) -> None:
        """Apply rate limiting."""
        current_time = time.time()
        time_since_last = current_time - self._last_request_time
        if time_since_last < self._min_request_interval:
            await asyncio.sleep(self._min_request_interval - time_since_last)
        self._last_request_time = time.time()

    async def get_issues(
        self,
        project_keys: Optional[List[str]] = None,
        issue_type: str = "Bug",
        status: str = "Open",
        max_results: int = 50,
    ) -> List[Dict[str, Any]]:
        """Get issues from JIRA using API v3."""
        try:
            await self._rate_limit()

            project_keys = project_keys or self.settings.jira.project_key_list
            jql = f'project in ({",".join(project_keys)}) AND type = {issue_type} AND status = "{status}" ORDER BY created DESC'

            # Use API v3 /search/jql endpoint (POST request)
            url = f"{self.settings.jira.server}/rest/api/3/search/jql"
            payload = {
                "jql": jql,
                "maxResults": max_results,
                "fields": ["summary", "description", "priority", "status", "components", "created", "updated", "reporter"],
            }

            response = self.jira._session.post(url, json=payload)
            
            if response.status_code != 200:
                error_msg = f"HTTP {response.status_code}: {response.text}"
                self.logger.error("JIRA API error", status_code=response.status_code, error=error_msg)
                raise JIRAError(status_code=response.status_code, text=error_msg, url=url)
            
            data = response.json()

            result = []
            for issue in data.get("issues", []):
                fields = issue.get("fields", {})
                priority = fields.get("priority", {})
                status_obj = fields.get("status", {})
                components = fields.get("components", [])
                reporter = fields.get("reporter", {})
                
                # Handle description - can be string or ADF object in API v3
                description = fields.get("description", "")
                if isinstance(description, dict):
                    # ADF (Atlassian Document Format) - extract text content
                    description_text = ""
                    if "content" in description:
                        for content_block in description.get("content", []):
                            if "content" in content_block:
                                for text_block in content_block.get("content", []):
                                    if "text" in text_block:
                                        description_text += text_block.get("text", "")
                    description = description_text
                else:
                    description = description or ""

                result.append({
                    "key": issue.get("key"),
                    "summary": fields.get("summary", ""),
                    "description": description,
                    "priority": priority.get("name", "Medium") if priority else "Medium",
                    "status": status_obj.get("name", ""),
                    "components": [c.get("name", "") for c in components],
                    "created": fields.get("created", ""),
                    "updated": fields.get("updated", ""),
                    "reporter": reporter.get("displayName") if reporter else None,
                })

            self.logger.info("Fetched JIRA issues", count=len(result))
            return result
        except JIRAError as e:
            self.logger.error("JIRA API error", error=str(e))
            raise
        except Exception as e:
            self.logger.error("Failed to get JIRA issues", error=str(e))
            raise

    async def get_issue(self, issue_key: str) -> Dict[str, Any]:
        """Get a specific issue."""
        try:
            await self._rate_limit()
            issue = self.jira.issue(issue_key)

            return {
                "key": issue.key,
                "summary": issue.fields.summary,
                "description": issue.fields.description or "",
                "priority": issue.fields.priority.name if issue.fields.priority else "Medium",
                "status": issue.fields.status.name,
                "components": [c.name for c in (issue.fields.components or [])],
                "created": issue.fields.created,
                "updated": issue.fields.updated,
                "reporter": issue.fields.reporter.displayName if issue.fields.reporter else None,
            }
        except JIRAError as e:
            self.logger.error("JIRA API error", issue_key=issue_key, error=str(e))
            raise
        except Exception as e:
            self.logger.error("Failed to get JIRA issue", issue_key=issue_key, error=str(e))
            raise

    async def update_issue_status(self, issue_key: str, status: str) -> None:
        """Update issue status."""
        try:
            await self._rate_limit()
            issue = self.jira.issue(issue_key)
            transitions = self.jira.transitions(issue)

            transition_id = None
            for transition in transitions:
                if transition["to"]["name"].lower() == status.lower():
                    transition_id = transition["id"]
                    break

            if transition_id:
                self.jira.transition_issue(issue, transition_id)
                self.logger.info("Issue status updated", issue_key=issue_key, status=status)
            else:
                raise ValueError(f"Transition to status '{status}' not found")
        except JIRAError as e:
            self.logger.error("JIRA API error", issue_key=issue_key, error=str(e))
            raise
        except Exception as e:
            self.logger.error("Failed to update issue status", issue_key=issue_key, error=str(e))
            raise

    async def add_comment(self, issue_key: str, comment: str) -> None:
        """Add comment to issue."""
        try:
            await self._rate_limit()
            issue = self.jira.issue(issue_key)
            self.jira.add_comment(issue, comment)
            self.logger.info("Comment added", issue_key=issue_key)
        except JIRAError as e:
            self.logger.error("JIRA API error", issue_key=issue_key, error=str(e))
            raise
        except Exception as e:
            self.logger.error("Failed to add comment", issue_key=issue_key, error=str(e))
            raise

