"""PR manager agent for creating and managing pull requests."""

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from agents.base_agent import BaseAgent
from models.events import AgentEvent, EventType
from utils.github_helper import GitHubHelper
from utils.logger import get_logger


class PRManagerAgent(BaseAgent):
    """Manages pull request creation and lifecycle."""

    def __init__(self) -> None:
        """Initialize PR manager agent."""
        super().__init__("pr_manager")
        self.github_helper = GitHubHelper()
        self._processing_tasks: dict[str, asyncio.Task] = {}

    async def _agent_health_check(self) -> None:
        """Check GitHub connectivity."""
        try:
            if not self.github_helper.settings.github.token:
                raise RuntimeError("GitHub token not configured")
        except Exception as e:
            raise RuntimeError(f"PR manager health check failed: {str(e)}")

    async def start(self) -> None:
        """Start PR manager agent."""
        self._running = True
        asyncio.create_task(self._event_loop())
        self.logger.info("PR manager agent started")

    async def stop(self) -> None:
        """Stop PR manager agent."""
        self._running = False
        for task in self._processing_tasks.values():
            task.cancel()
        await asyncio.gather(*self._processing_tasks.values(), return_exceptions=True)
        self._processing_tasks.clear()
        self.logger.info("PR manager agent stopped")

    async def _event_loop(self) -> None:
        """Event processing loop."""
        while self._running:
            try:
                # Check for PR creation events
                await asyncio.sleep(5)
            except Exception as e:
                self.logger.error("Error in event loop", error=str(e))
                await asyncio.sleep(10)

    async def create_pull_request(
        self,
        workflow_id: str,
        repository_url: str,
        fix_summary: str,
        test_results: Dict[str, Any],
        branch_name: str | None = None,
        modified_files: List[str] | None = None,
        test_files: List[str] | None = None,
        bug_info: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        """Create a pull request for the bug fix."""
        try:
            # Generate branch name if not provided
            if not branch_name:
                branch_name = f"fix/bug-{workflow_id[:8]}"

            # Parse repository
            owner, repo_name = self.github_helper.parse_repo_url(repository_url)
            # Convert workspace_base string to Path object for path joining
            workspace_base = Path(self.github_helper.settings.docker.workspace_base)
            repo_path = workspace_base / workflow_id / repo_name

            # Create branch
            await self.github_helper.create_branch(str(repo_path), branch_name)

            # Determine which files to commit
            # Priority: Use files from bug fixer if provided, otherwise detect from git status
            files_to_commit = []
            
            if modified_files:
                # Use files that were actually modified by the bug fixer
                files_to_commit.extend(modified_files)
                self.logger.info("Using bug fixer modified files", files=modified_files, count=len(modified_files))
            
            # Add test files if they exist
            if test_files:
                files_to_commit.extend(test_files)
                self.logger.info("Including test files", files=test_files, count=len(test_files))
            
            # If no files provided, detect from git status (fallback)
            if not files_to_commit:
                import subprocess
                result = subprocess.run(
                    ["git", "status", "--porcelain", "--untracked-files=all"],
                    cwd=str(repo_path),
                    capture_output=True,
                    text=True,
                )
                
                # Parse git status output
                detected_files = []
                for line in result.stdout.split("\n"):
                    if not line.strip():
                        continue
                    line = line.strip()
                    if len(line) < 3:
                        continue
                    
                    status_code = line[:2]
                    rest = line[2:].strip()
                    
                    # Handle renamed files
                    if " -> " in rest:
                        parts = rest.split(" -> ", 1)
                        if len(parts) == 2:
                            filename = parts[1].strip().strip('"\'')
                            detected_files.append(filename)
                        else:
                            filename = rest.strip().strip('"\'')
                            detected_files.append(filename)
                    else:
                        filename = rest.strip().strip('"\'')
                        if filename:
                            detected_files.append(filename)
                
                files_to_commit = detected_files
                self.logger.info("Detected files from git status", files=files_to_commit, count=len(files_to_commit))
            
            # Filter out unrelated files unless they're part of the fix
            # These files are typically auto-generated and shouldn't be committed unless explicitly modified
            auto_generated_patterns = [
                "package-lock.json",
                "yarn.lock",
                "pnpm-lock.yaml",
                "node_modules/",
                ".next/",
                "dist/",
                "build/",
                "__pycache__/",
                "*.pyc",
                ".pytest_cache/",
                ".coverage",
                "coverage/",
            ]
            
            filtered_files = []
            for file_path in files_to_commit:
                # Check if file matches auto-generated patterns
                is_auto_generated = any(
                    pattern in file_path or file_path.endswith(pattern.replace("*", ""))
                    for pattern in auto_generated_patterns
                )
                
                # Include file if:
                # 1. It's not auto-generated, OR
                # 2. It was explicitly modified by the bug fixer (in modified_files list)
                if not is_auto_generated or (modified_files and file_path in modified_files):
                    filtered_files.append(file_path)
                else:
                    self.logger.info("Filtering out auto-generated file", file=file_path)
            
            # Remove duplicates while preserving order
            seen = set()
            unique_files = []
            for f in filtered_files:
                if f and f not in seen:
                    seen.add(f)
                    unique_files.append(f)
            
            files_to_commit = unique_files
            
            self.logger.info("Files to commit", files=files_to_commit, count=len(files_to_commit))

            # Commit changes
            commit_message = self._generate_commit_message(fix_summary, test_results, bug_info)
            await self.github_helper.commit_changes(
                str(repo_path),
                files_to_commit,
                commit_message,
                author_name="SDE Agent",
                author_email="sde-agent@example.com",
            )

            # Push branch
            await self.github_helper.push_branch(str(repo_path), branch_name)

            # Create PR
            pr_title = self._generate_pr_title(fix_summary, bug_info)
            # Get verification results from bug_info if available
            verification_results = bug_info.get("verification_results") if bug_info else None
            pr_body = self._generate_pr_description(fix_summary, test_results, files_to_commit, bug_info, verification_results)
            pr_result = await self.github_helper.create_pull_request(
                repository_url,
                title=pr_title,
                body=pr_body,
                head_branch=branch_name,
                base_branch="main",
                reviewers=None,  # Can be configured
                labels=["bug-fix", "automated"],
            )

            return {
                "pr_number": pr_result["number"],
                "pr_url": pr_result["url"],
                "branch_name": branch_name,
                "success": True,
            }

        except Exception as e:
            self.logger.error("PR creation failed", workflow_id=workflow_id, error=str(e))
            raise

    def _generate_commit_message(self, fix_summary: str, test_results: Dict[str, Any], bug_info: Dict[str, Any] | None = None) -> str:
        """Generate conventional commit message."""
        # Extract meaningful subject from fix summary or bug summary
        bug_key = bug_info.get("bug_key", "") if bug_info else ""
        bug_summary = bug_info.get("bug_summary", "") if bug_info else ""
        
        # Try to get a concise subject
        if bug_summary:
            subject = bug_summary.split("\n")[0].strip()[:72]
        else:
            # Extract from fix summary
            lines = [line.strip() for line in fix_summary.split("\n") if line.strip()]
            subject = lines[0][:72] if lines else "Bug fix"
        
        # Build commit message body
        body_parts = []
        
        if bug_key:
            body_parts.append(f"Fixes {bug_key}")
        
        if bug_summary and bug_summary != subject:
            body_parts.append(f"\n{bug_summary}")
        
        if fix_summary:
            body_parts.append(f"\n{fix_summary}")
        
        body_parts.append("")
        
        # Add test results
        if test_results.get("success"):
            body_parts.append("Tests: ✅ All tests passing")
        else:
            test_output = test_results.get("output", "N/A")
            if len(test_output) > 200:
                test_output = test_output[:200] + "..."
            body_parts.append(f"Tests: ⚠️ {test_output}")
        
        body = "\n".join(body_parts)
        return f"fix: {subject}{body}"

    def _generate_pr_title(self, fix_summary: str, bug_info: Dict[str, Any] | None = None) -> str:
        """Generate PR title."""
        bug_key = bug_info.get("bug_key", "") if bug_info else ""
        bug_summary = bug_info.get("bug_summary", "") if bug_info else ""
        
        # Create a concise, descriptive title
        if bug_key and bug_summary:
            # Format: "fix(JIRA-123): Brief description"
            bug_summary_first_line = bug_summary.split("\n")[0].strip()
            title = f"fix({bug_key}): {bug_summary_first_line}"
        elif bug_key:
            # Format: "fix(JIRA-123): Brief from fix summary"
            title_part = fix_summary.split("\n")[0].strip()[:60]
            title = f"fix({bug_key}): {title_part}"
        elif bug_summary:
            # Format: "fix: Brief description"
            bug_summary_first_line = bug_summary.split("\n")[0].strip()
            title = f"fix: {bug_summary_first_line}"
        else:
            # Fallback: Extract from fix summary
            title_part = fix_summary.split("\n")[0].strip()[:60]
            title = f"fix: {title_part}"
        
        # Limit to 100 chars (GitHub PR title limit)
        return title[:100]
    
    def _generate_pr_description(self, fix_summary: str, test_results: Dict[str, Any], files_changed: List[str], bug_info: Dict[str, Any] | None = None, verification_results: Dict[str, Any] | None = None) -> str:
        """Generate PR description."""
        bug_key = bug_info.get("bug_key", "") if bug_info else ""
        bug_summary = bug_info.get("bug_summary", "") if bug_info else ""
        bug_description = bug_info.get("bug_description", "") if bug_info else ""
        
        description_parts = []
        
        # Header
        if bug_key:
            description_parts.append(f"## Fixes {bug_key}")
        else:
            description_parts.append("## Bug Fix")
        
        description_parts.append("")
        
        # Bug summary/description
        if bug_summary:
            description_parts.append(f"### Issue")
            description_parts.append(bug_summary)
            description_parts.append("")
        
        if bug_description and bug_description != bug_summary:
            description_parts.append(f"### Description")
            # Limit description length
            desc = bug_description[:1000] + "..." if len(bug_description) > 1000 else bug_description
            description_parts.append(desc)
            description_parts.append("")
        
        # Solution
        description_parts.append("### Solution")
        description_parts.append(fix_summary)
        description_parts.append("")
        
        # Files changed
        if files_changed:
            description_parts.append("### Files Changed")
            # Group files by type
            source_files = [f for f in files_changed if not f.endswith((".test.", ".spec.", "_test.", "_spec."))]
            test_files_list = [f for f in files_changed if f.endswith((".test.", ".spec.", "_test.", "_spec."))]
            
            if source_files:
                description_parts.append("**Source files:**")
                for f in source_files[:10]:  # Limit to 10 files
                    description_parts.append(f"- `{f}`")
                if len(source_files) > 10:
                    description_parts.append(f"- ... and {len(source_files) - 10} more")
                description_parts.append("")
            
            if test_files_list:
                description_parts.append("**Test files:**")
                for f in test_files_list[:10]:
                    description_parts.append(f"- `{f}`")
                if len(test_files_list) > 10:
                    description_parts.append(f"- ... and {len(test_files_list) - 10} more")
                description_parts.append("")
        
        # Verification results
        if verification_results:
            description_parts.append("### Verification Results")
            if verification_results.get("overall_success"):
                description_parts.append("✅ **All checks passed**")
                if verification_results.get("build_success"):
                    description_parts.append("- ✅ Build successful")
                if verification_results.get("lint_success"):
                    description_parts.append("- ✅ Linting passed")
                if verification_results.get("test_success"):
                    description_parts.append("- ✅ Tests passing")
            else:
                description_parts.append("⚠️ **Some checks failed**")
                if not verification_results.get("build_success"):
                    description_parts.append(f"- ❌ Build failed: {verification_results.get('build_output', 'N/A')[:200]}")
                if not verification_results.get("lint_success"):
                    description_parts.append(f"- ❌ Linting failed: {len(verification_results.get('lint_errors', []))} errors")
                if not verification_results.get("test_success"):
                    description_parts.append("- ❌ Tests failed")
            description_parts.append("")
        
        # Test results
        description_parts.append("### Test Results")
        if test_results.get("success"):
            description_parts.append("✅ All tests passing")
        else:
            test_output = test_results.get("output", "N/A")
            if len(test_output) > 500:
                test_output = test_output[:500] + "..."
            description_parts.append(f"⚠️ Test results:\n```\n{test_output}\n```")
        description_parts.append("")
        
        # Footer
        description_parts.append("---")
        description_parts.append("*This PR was automatically generated by the SDE Agent system.*")
        
        return "\n".join(description_parts)

    async def handle_pr_reviews(self, pr_number: int, repository_url: str) -> Dict[str, Any]:
        """Handle PR review comments."""
        try:
            comments = await self.github_helper.get_pr_comments(repository_url, pr_number)

            # In MVP, just log comments
            # In production, would use AI to analyze and respond to comments
            for comment in comments:
                self.logger.info(
                    "PR comment received",
                    pr_number=pr_number,
                    comment_id=comment["id"],
                    user=comment["user"],
                )

            return {"comments_processed": len(comments)}
        except Exception as e:
            self.logger.error("Failed to handle PR reviews", pr_number=pr_number, error=str(e))
            raise

    async def merge_pr(self, pr_number: int, repository_url: str) -> Dict[str, Any]:
        """Merge pull request."""
        try:
            result = await self.github_helper.merge_pull_request(repository_url, pr_number)
            self.logger.info("PR merged", pr_number=pr_number)
            return result
        except Exception as e:
            self.logger.error("Failed to merge PR", pr_number=pr_number, error=str(e))
            raise

