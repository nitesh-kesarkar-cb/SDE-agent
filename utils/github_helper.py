"""GitHub API operations with error handling."""

import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

from github import Github
from github.GithubException import GithubException
from git import Repo

from config.settings import get_settings
from utils.logger import get_logger


class GitHubHelper:
    """GitHub operations helper."""

    def __init__(self) -> None:
        """Initialize GitHub helper."""
        self.settings = get_settings()
        self.github = Github(self.settings.github.token)
        self.logger = get_logger("github_helper")

    def parse_repo_url(self, repo_url: str) -> tuple[str, str]:
        """Parse repository URL into owner and repo name."""
        # Handle various URL formats
        repo_url = repo_url.replace("https://github.com/", "").replace("git@github.com:", "")
        repo_url = repo_url.replace(".git", "")
        parts = repo_url.split("/")
        if len(parts) != 2:
            raise ValueError(f"Invalid repository URL: {repo_url}")
        return parts[0], parts[1]

    async def clone_repository(self, repo_url: str, target_dir: str) -> str:
        """Clone repository to target directory."""
        try:
            owner, repo_name = self.parse_repo_url(repo_url)
            repo = self.github.get_repo(f"{owner}/{repo_name}")

            # Clone using git
            repo_path = Path(target_dir) / repo_name
            repo_path.parent.mkdir(parents=True, exist_ok=True)

            # Use token for authentication
            auth_url = repo_url.replace("https://", f"https://{self.settings.github.token}@")
            Repo.clone_from(auth_url, str(repo_path))

            self.logger.info("Repository cloned", repo=repo_url, path=str(repo_path))
            return str(repo_path)
        except Exception as e:
            self.logger.error("Failed to clone repository", repo=repo_url, error=str(e))
            raise

    async def create_branch(self, repo_path: str, branch_name: str, base_branch: str = "main") -> None:
        """Create a new branch, or checkout existing branch if it already exists."""
        try:
            repo = Repo(repo_path)
            
            # Check if branch already exists locally
            local_branches = [head.name for head in repo.heads]
            
            # Check if branch exists remotely
            remote_branches = []
            try:
                repo.remotes.origin.fetch()
                remote_branches = [ref.name.replace("origin/", "") for ref in repo.remotes.origin.refs]
            except Exception:
                pass
            
            # If branch exists locally, checkout to it
            if branch_name in local_branches:
                self.logger.info("Branch already exists locally, checking out", branch=branch_name)
                repo.git.checkout(branch_name)
                # Pull latest changes if it exists remotely too
                if branch_name in remote_branches:
                    try:
                        repo.git.pull()
                    except Exception:
                        self.logger.warning("Could not pull remote changes", branch=branch_name)
            elif branch_name in remote_branches:
                # Branch exists remotely but not locally, checkout from remote
                self.logger.info("Branch exists remotely, checking out", branch=branch_name)
                repo.git.checkout("-b", branch_name, f"origin/{branch_name}")
            else:
                # Branch doesn't exist, create it from base branch
                repo.git.checkout(base_branch)
                try:
                    repo.git.pull()
                except Exception:
                    self.logger.warning("Could not pull base branch", branch=base_branch)
                repo.git.checkout("-b", branch_name)
                self.logger.info("Branch created", branch=branch_name, repo=repo_path)
        except Exception as e:
            self.logger.error("Failed to create branch", branch=branch_name, error=str(e))
            raise

    async def commit_changes(
        self, repo_path: str, files: List[str], message: str, author_name: Optional[str] = None, author_email: Optional[str] = None
    ) -> str:
        """Commit changes to repository."""
        try:
            repo = Repo(repo_path)
            repo_path_obj = Path(repo_path)
            
            # Filter and normalize file paths
            valid_files = []
            for file_path in files:
                if not file_path or not file_path.strip():
                    continue
                
                # Clean and normalize the path
                file_path_clean = file_path.strip().strip('"\'')  # Remove quotes if present
                
                # Handle paths relative to repo root
                try:
                    # Try as relative path first
                    full_path = repo_path_obj / file_path_clean
                    if full_path.exists():
                        rel_path = full_path.relative_to(repo_path_obj)
                        # Normalize path separators and ensure it's a string
                        normalized_path = str(rel_path).replace("\\", "/")
                        valid_files.append(normalized_path)
                    else:
                        # Try as absolute path
                        abs_path = Path(file_path_clean)
                        if abs_path.exists():
                            try:
                                rel_path = abs_path.relative_to(repo_path_obj)
                                normalized_path = str(rel_path).replace("\\", "/")
                                valid_files.append(normalized_path)
                            except ValueError:
                                # Path is not relative to repo, skip it
                                pass
                except (ValueError, OSError) as e:
                    # Path is outside repo or invalid, skip it
                    self.logger.warning("File path invalid or outside repo, skipping", file=file_path_clean, error=str(e))
                    continue
            
            # Use git commands directly for more reliable file adding
            # This avoids GitPython's internal path handling issues
            if not valid_files:
                self.logger.info("No specific files to add, adding all changes", repo_path=repo_path)
                # Add all changes
                repo.git.add(A=True)
            else:
                # Add specific files using git command (more reliable than index.add)
                # This handles paths with spaces, quotes, and special characters better
                try:
                    # Use git add with individual files to avoid path issues
                    for file_path in valid_files:
                        # Use git command directly to handle paths properly
                        repo.git.add(file_path)
                    self.logger.info("Files added to staging", files=valid_files, count=len(valid_files))
                except Exception as e:
                    # Fallback: try adding all if individual adds fail
                    self.logger.warning("Failed to add specific files, adding all changes", error=str(e))
                    repo.git.add(A=True)
            
            # Check if there are staged changes to commit
            # Use git diff --cached to check for staged changes
            # This includes both modified tracked files and newly added untracked files
            staged_changes = repo.git.diff("--cached", "--name-only")
            has_staged = bool(staged_changes.strip())
            
            if has_staged:
                # Set up git config for author if needed
                if author_name and author_email:
                    # Use git commit with --author flag
                    repo.git.commit(
                        "-m", message,
                        author=f"{author_name} <{author_email}>",
                        no_verify=True  # Skip hooks for automated commits
                    )
                else:
                    repo.git.commit("-m", message, no_verify=True)
                
                commit_hash = repo.head.commit.hexsha
                self.logger.info("Changes committed", commit=commit_hash, message=message[:50], files=len(valid_files))
                return commit_hash
            else:
                self.logger.info("No changes to commit", repo_path=repo_path)
                return repo.head.commit.hexsha
        except Exception as e:
            self.logger.error("Failed to commit changes", error=str(e), files=files, repo_path=repo_path)
            raise

    async def push_branch(self, repo_path: str, branch_name: str) -> None:
        """Push branch to remote."""
        try:
            repo = Repo(repo_path)
            origin = repo.remote("origin")
            
            # Check if branch exists remotely
            remote_branches = [ref.name.replace("origin/", "") for ref in origin.refs]
            
            if branch_name not in remote_branches:
                # First push - set upstream using git command
                repo.git.push("--set-upstream", "origin", branch_name)
            else:
                # Branch exists remotely, just push
                origin.push(branch_name)
            
            self.logger.info("Branch pushed", branch=branch_name)
        except Exception as e:
            self.logger.error("Failed to push branch", branch=branch_name, error=str(e))
            raise

    async def create_pull_request(
        self,
        repo_url: str,
        title: str,
        body: str,
        head_branch: str,
        base_branch: str = "main",
        reviewers: Optional[List[str]] = None,
        labels: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Create a pull request."""
        try:
            owner, repo_name = self.parse_repo_url(repo_url)
            repo = self.github.get_repo(f"{owner}/{repo_name}")

            # Check if PR already exists for this branch
            # Try both formats: owner:branch (for forks) and just branch (for same repo)
            existing_prs = repo.get_pulls(state="open", head=head_branch, base=base_branch)
            existing_pr_list = list(existing_prs)
            
            # Also check with owner prefix
            if not existing_pr_list:
                try:
                    existing_prs = repo.get_pulls(state="open", head=f"{owner}:{head_branch}", base=base_branch)
                    existing_pr_list = list(existing_prs)
                except Exception:
                    pass
            
            if existing_pr_list:
                # PR already exists, return it
                pr = existing_pr_list[0]
                self.logger.info("Pull request already exists", pr_number=pr.number, repo=repo_url)
                return {
                    "number": pr.number,
                    "url": pr.html_url,
                    "state": pr.state,
                    "title": pr.title,
                }

            # Create new PR
            # For same-repo branches, use just branch name
            # For fork branches, use owner:branch format
            try:
                pr = repo.create_pull(
                    title=title,
                    body=body,
                    head=head_branch,
                    base=base_branch,
                )
            except GithubException as e:
                # If that fails, try with owner prefix (for forks)
                if "head" in str(e).lower() or "invalid" in str(e).lower():
                    try:
                        pr = repo.create_pull(
                            title=title,
                            body=body,
                            head=f"{owner}:{head_branch}",
                            base=base_branch,
                        )
                    except Exception:
                        raise e
                else:
                    raise

            # Add reviewers if provided
            if reviewers:
                try:
                    pr.create_review_request(reviewers=reviewers)
                except GithubException as e:
                    self.logger.warning("Failed to add reviewers", error=str(e))

            # Add labels if provided
            if labels:
                try:
                    pr.add_to_labels(*labels)
                except GithubException as e:
                    self.logger.warning("Failed to add labels", error=str(e))

            self.logger.info("Pull request created", pr_number=pr.number, repo=repo_url)
            return {
                "number": pr.number,
                "url": pr.html_url,
                "state": pr.state,
                "title": pr.title,
            }
        except Exception as e:
            self.logger.error("Failed to create pull request", error=str(e))
            raise

    async def get_pr_comments(self, repo_url: str, pr_number: int) -> List[Dict[str, Any]]:
        """Get PR review comments."""
        try:
            owner, repo_name = self.parse_repo_url(repo_url)
            repo = self.github.get_repo(f"{owner}/{repo_name}")
            pr = repo.get_pull(pr_number)

            comments = []
            for comment in pr.get_issue_comments():
                comments.append({
                    "id": comment.id,
                    "body": comment.body,
                    "user": comment.user.login,
                    "created_at": comment.created_at.isoformat(),
                })

            return comments
        except Exception as e:
            self.logger.error("Failed to get PR comments", pr_number=pr_number, error=str(e))
            raise

    async def merge_pull_request(
        self, repo_url: str, pr_number: int, merge_method: str = "squash"
    ) -> Dict[str, Any]:
        """Merge pull request."""
        try:
            owner, repo_name = self.parse_repo_url(repo_url)
            repo = self.github.get_repo(f"{owner}/{repo_name}")
            pr = repo.get_pull(pr_number)

            if not pr.mergeable:
                raise ValueError(f"PR {pr_number} is not mergeable")

            pr.merge(merge_method=merge_method)
            self.logger.info("Pull request merged", pr_number=pr_number)
            return {"merged": True, "sha": pr.merge_commit_sha}
        except Exception as e:
            self.logger.error("Failed to merge pull request", pr_number=pr_number, error=str(e))
            raise

