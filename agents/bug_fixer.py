"""Bug fixer agent with AI-powered fixing."""

import asyncio
from pathlib import Path
from typing import Any, Dict, List

from agents.base_agent import BaseAgent
from models.events import AgentEvent, EventType
from utils.ai_client import AIClient
from utils.docker_manager import DockerManager
from utils.logger import get_logger


class BugFixerAgent(BaseAgent):
    """AI-powered bug fixing agent."""

    def __init__(self) -> None:
        """Initialize bug fixer agent."""
        super().__init__("bug_fixer")
        self.ai_client = AIClient()
        self.docker_manager = DockerManager()
        self._processing_tasks: dict[str, asyncio.Task] = {}

    async def _agent_health_check(self) -> None:
        """Check AI client and Docker connectivity."""
        warnings = []
        
        # Check AI client (required)
        if not self.ai_client.settings.openai.api_key:
            raise RuntimeError("OpenAI API key not configured")
        
        # Check Docker (optional - warn if not available)
        try:
            self.docker_manager.client.ping()
        except Exception as e:
            warnings.append(f"Docker not available: {str(e)}")
            # Don't fail health check - Docker is only needed when running workflows
        
        # If there are warnings but no critical errors, log them but don't fail
        if warnings:
            self.logger.warning("Health check warnings", warnings=warnings)

    async def start(self) -> None:
        """Start bug fixer agent."""
        self._running = True
        asyncio.create_task(self._event_loop())
        self.logger.info("Bug fixer agent started")

    async def stop(self) -> None:
        """Stop bug fixer agent."""
        self._running = False
        for task in self._processing_tasks.values():
            task.cancel()
        await asyncio.gather(*self._processing_tasks.values(), return_exceptions=True)
        self._processing_tasks.clear()
        self.logger.info("Bug fixer agent stopped")

    async def _event_loop(self) -> None:
        """Event processing loop."""
        while self._running:
            try:
                # Check for fix started events
                # In a real implementation, this would listen to Redis queues
                await asyncio.sleep(5)
            except Exception as e:
                self.logger.error("Error in event loop", error=str(e))
                await asyncio.sleep(10)

    async def fix_bug(
        self,
        workflow_id: str,
        bug_info: Dict[str, Any],
        container_id: str,
        workspace_path: str,
    ) -> Dict[str, Any]:
        """Fix a bug using AI."""
        try:
            # Get bug details
            bug_description = bug_info.get("bug_description", "")
            bug_summary = bug_info.get("bug_summary", "")
            affected_files = bug_info.get("affected_files", [])
            components = bug_info.get("components", [])
            
            # Include verification issues if this is a retry after verification failure
            verification_issues = bug_info.get("verification_issues", [])
            if verification_issues:
                bug_description += f"\n\nPrevious verification found issues:\n" + "\n".join(f"- {issue}" for issue in verification_issues[:10])
                self.logger.info("Including verification issues in bug fix context", issues_count=len(verification_issues))
            
            # Extract affected files from components if not explicitly provided
            if not affected_files and components:
                # Filter out non-file components (like "frontend", "backend")
                file_extensions = [".py", ".js", ".jsx", ".ts", ".tsx", ".java", ".go", ".rs", ".tsx"]
                affected_files = [
                    comp for comp in components 
                    if any(comp.endswith(ext) for ext in file_extensions) or "/" in comp or comp.endswith(".tsx")
                ]
                # Also try to find files matching component names
                if not affected_files:
                    # Try to find files matching component names (e.g., "main.tsx" -> "src/main.tsx" or "main.tsx")
                    workspace = Path(workspace_path)
                    for comp in components:
                        # Skip generic component names
                        if comp.lower() in ["frontend", "backend", "main", "api"]:
                            continue
                        # Try to find matching files
                        for ext in [".tsx", ".ts", ".jsx", ".js", ".py"]:
                            # Try exact match first
                            potential_files = list(workspace.rglob(f"*{comp}{ext}")) + list(workspace.rglob(f"{comp}"))
                            for pf in potential_files:
                                if pf.is_file() and str(pf.relative_to(workspace)) not in affected_files:
                                    affected_files.append(str(pf.relative_to(workspace)))
                                    break
                            if potential_files:
                                break
            
            self.logger.info("Determined affected files", affected_files=affected_files, components=components)

            # First, understand the project structure and map components intelligently
            project_structure = await self._understand_project_structure(workspace_path, bug_summary, bug_description)
            
            # Use project understanding to determine actual files to fix
            actual_files_to_fix = await self._determine_files_to_fix(
                workspace_path, 
                affected_files, 
                components, 
                bug_summary, 
                bug_description,
                project_structure
            )
            
            self.logger.info("Determined actual files to fix", files=actual_files_to_fix, project_structure=project_structure)

            # Locate affected code using the intelligently determined files
            code_context = await self._locate_bug_code(
                workspace_path, 
                actual_files_to_fix, 
                bug_description, 
                bug_summary,
                project_structure
            )

            # Generate fix using AI with project structure context
            enhanced_context = self._build_enhanced_context(
                code_context.get("context", ""),
                project_structure,
                actual_files_to_fix
            )
            
            fix_result = await self.ai_client.generate_fix(
                bug_description=f"{bug_summary}\n\n{bug_description}",
                code_context=enhanced_context,
                affected_code=code_context.get("code", ""),
            )

            # Extract and parse fix response
            fix_data = self._extract_code_from_response(fix_result["fix"])
            files_to_modify = code_context.get("files", [])
            
            # Filter out config/build files unless they're explicitly in affected_files
            config_file_patterns = [
                "eslint.config",
                "vite.config",
                "webpack.config",
                "tsconfig",
                "package.json",
                "package-lock.json",
                "yarn.lock",
                "pnpm-lock.yaml",
                ".config.",
                "config.js",
                "config.ts",
            ]
            
            # Only modify files that are:
            # 1. Explicitly in affected_files, OR
            # 2. Not config files
            filtered_files = []
            for file_path in files_to_modify:
                is_config_file = any(pattern in file_path.lower() for pattern in config_file_patterns)
                is_explicitly_affected = file_path in affected_files or any(
                    af in file_path or file_path in af for af in affected_files
                )
                
                if is_explicitly_affected or not is_config_file:
                    filtered_files.append(file_path)
                else:
                    self.logger.info("Skipping config file", file=file_path, reason="not explicitly affected")

            # Apply fixes only to filtered files
            modified_files = []
            for file_path in filtered_files:
                full_path = Path(workspace_path) / file_path
                if full_path.exists():
                    await self._apply_fix(full_path, fix_data)
                    modified_files.append(file_path)
                else:
                    self.logger.warning("File not found, skipping", file=file_path)

            # Skip test generation and writing for now
            # test_result = await self.ai_client.generate_tests(
            #     code=fixed_code,
            #     bug_description=bug_description,
            #     fix_description=fix_result["fix"],
            # )

            # Write test files
            # test_files = await self._write_tests(workspace_path, test_result["tests"])
            test_files = []  # No test files generated

            # Run existing tests (if any)
            test_results = await self.docker_manager.run_tests(container_id, code_context.get("project_type", "python"))

            return {
                "fix_summary": fix_result["fix"],
                "modified_files": modified_files,
                "test_files": test_files,
                "test_results": test_results,
                "success": test_results.get("success", False),
            }

        except Exception as e:
            self.logger.error("Bug fix failed", workflow_id=workflow_id, error=str(e))
            raise

    async def _understand_project_structure(
        self, workspace_path: str, bug_summary: str, bug_description: str
    ) -> Dict[str, Any]:
        """Understand project structure, file relationships, and entry points."""
        workspace = Path(workspace_path)
        structure = {
            "entry_points": [],
            "main_files": [],
            "component_files": {},
            "import_relationships": {},
        }
        
        # Find entry points (main.tsx, index.tsx, App.tsx, etc.)
        entry_point_patterns = ["main.tsx", "index.tsx", "index.jsx", "App.tsx", "App.jsx", "app.tsx"]
        for pattern in entry_point_patterns:
            for file_path in workspace.rglob(pattern):
                if file_path.is_file() and "node_modules" not in str(file_path):
                    rel_path = str(file_path.relative_to(workspace))
                    structure["entry_points"].append(rel_path)
                    
                    # Read entry point to understand imports
                    try:
                        content = file_path.read_text()
                        # Extract imports
                        imports = self._extract_imports(content)
                        structure["import_relationships"][rel_path] = imports
                        
                        # If it's main.tsx or index.tsx, find what it imports (likely App.tsx)
                        if "main" in pattern.lower() or "index" in pattern.lower():
                            for imp in imports:
                                if "App" in imp or "app" in imp.lower():
                                    # Find the actual App file
                                    app_files = list(workspace.rglob("App.tsx")) + list(workspace.rglob("App.jsx"))
                                    if app_files:
                                        app_path = str(app_files[0].relative_to(workspace))
                                        structure["component_files"]["App"] = app_path
                                        structure["main_files"].append(app_path)
                    except Exception as e:
                        self.logger.warning("Failed to analyze entry point", file=rel_path, error=str(e))
        
        # Find common component files
        component_patterns = ["App.tsx", "App.jsx", "app.tsx", "Main.tsx", "Home.tsx"]
        for pattern in component_patterns:
            for file_path in workspace.rglob(pattern):
                if file_path.is_file() and "node_modules" not in str(file_path):
                    rel_path = str(file_path.relative_to(workspace))
                    component_name = file_path.stem
                    structure["component_files"][component_name] = rel_path
                    if rel_path not in structure["main_files"]:
                        structure["main_files"].append(rel_path)
        
        self.logger.info("Project structure understood", 
                        entry_points=structure["entry_points"],
                        main_files=structure["main_files"],
                        components=list(structure["component_files"].keys()))
        
        return structure
    
    def _extract_imports(self, content: str) -> List[str]:
        """Extract import statements from code."""
        imports = []
        lines = content.split("\n")
        for line in lines:
            line = line.strip()
            if line.startswith("import"):
                # Extract import source
                if "from" in line:
                    parts = line.split("from")
                    if len(parts) > 1:
                        source = parts[1].strip().strip("'\"")
                        imports.append(source)
                elif "require" in line:
                    # CommonJS require
                    if "require(" in line:
                        start = line.find("require(") + 8
                        end = line.find(")", start)
                        if end > start:
                            source = line[start:end].strip().strip("'\"")
                            imports.append(source)
        return imports
    
    async def _determine_files_to_fix(
        self,
        workspace_path: str,
        affected_files: List[str],
        components: List[str],
        bug_summary: str,
        bug_description: str,
        project_structure: Dict[str, Any]
    ) -> List[str]:
        """Intelligently determine which files actually need to be fixed based on project understanding."""
        workspace = Path(workspace_path)
        files_to_fix = []
        
        # If bug mentions "main.tsx" or "main page", understand that main.tsx imports App.tsx
        # So the actual fix is likely in App.tsx
        bug_text = (bug_summary + " " + bug_description).lower()
        
        # Check if bug mentions main.tsx or main page
        mentions_main = "main.tsx" in bug_text or "main page" in bug_text or "main.tsx" in [c.lower() for c in components]
        
        if mentions_main:
            # Find main.tsx entry point
            main_files = [f for f in project_structure.get("entry_points", []) if "main" in f.lower()]
            if main_files:
                main_file = main_files[0]
                # Check what main.tsx imports
                imports = project_structure.get("import_relationships", {}).get(main_file, [])
                
                # Look for App component import
                app_file = project_structure.get("component_files", {}).get("App")
                if app_file:
                    files_to_fix.append(app_file)
                    self.logger.info("Mapped main.tsx reference to App component", 
                                   main_file=main_file, app_file=app_file)
                else:
                    # Try to find App.tsx directly
                    app_files = list(workspace.rglob("App.tsx")) + list(workspace.rglob("App.jsx"))
                    if app_files:
                        app_path = str(app_files[0].relative_to(workspace))
                        files_to_fix.append(app_path)
                        self.logger.info("Found App component file", app_file=app_path)
        
        # Process explicitly mentioned files
        for file_path in affected_files:
            # Try to find the file
            possible_paths = [
                file_path.lstrip("/"),
                file_path,
                f"src/{file_path}",
                f"src/{file_path.lstrip('/')}",
            ]
            
            found = False
            for path_variant in possible_paths:
                full_path = workspace / path_variant
                if full_path.exists() and full_path.is_file():
                    rel_path = str(full_path.relative_to(workspace))
                    if rel_path not in files_to_fix:
                        files_to_fix.append(rel_path)
                    found = True
                    break
            
            if not found:
                # Try recursive search
                file_name = Path(file_path).name
                matching_files = list(workspace.rglob(file_name))
                if matching_files:
                    # Prefer src/ directory
                    src_files = [f for f in matching_files if "src" in str(f) and f.is_file()]
                    if src_files:
                        rel_path = str(src_files[0].relative_to(workspace))
                        if rel_path not in files_to_fix:
                            files_to_fix.append(rel_path)
                    else:
                        rel_path = str(matching_files[0].relative_to(workspace))
                        if rel_path not in files_to_fix:
                            files_to_fix.append(rel_path)
        
        # Process components
        for component in components:
            # Skip generic components
            if component.lower() in ["frontend", "backend", "api"]:
                continue
            
            # Check if component maps to a file
            if component in project_structure.get("component_files", {}):
                comp_file = project_structure["component_files"][component]
                if comp_file not in files_to_fix:
                    files_to_fix.append(comp_file)
            else:
                # Try to find component file
                comp_files = list(workspace.rglob(f"{component}.tsx")) + list(workspace.rglob(f"{component}.ts"))
                if comp_files:
                    rel_path = str(comp_files[0].relative_to(workspace))
                    if rel_path not in files_to_fix:
                        files_to_fix.append(rel_path)
        
        # Filter out config files
        config_patterns = ["eslint.config", "vite.config", "webpack.config", "tsconfig", "package.json"]
        files_to_fix = [
            f for f in files_to_fix 
            if not any(pattern in f.lower() for pattern in config_patterns)
        ]
        
        return files_to_fix

    async def _locate_bug_code(
        self, workspace_path: str, affected_files: List[str], bug_description: str, bug_summary: str = "", project_structure: Dict[str, Any] | None = None
    ) -> Dict[str, Any]:
        """Locate code related to the bug."""
        workspace = Path(workspace_path)
        max_file_size = 50000  # Max 50KB per file
        max_files = 3  # Limit to 3 files to reduce token usage
        max_code_length = 15000  # Max ~15K chars per file (~3750 tokens)

        def truncate_file_content(content: str, max_length: int) -> str:
            """Truncate file content if too long."""
            if len(content) <= max_length:
                return content
            # Keep first part and last part
            half = max_length // 2
            return content[:half] + "\n\n[... middle section truncated ...]\n\n" + content[-half:]

        # Filter out config files from affected_files unless explicitly needed
        config_file_patterns = [
            "eslint.config", "vite.config", "webpack.config", "tsconfig",
            "package.json", ".config.", "config.js", "config.ts"
        ]
        
        # If affected files are specified, use them (but filter config files)
        if affected_files:
            code_parts = []
            files_used = []
            
            # Normalize file paths and find actual files
            for file_path in affected_files:
                # Try different path variations
                possible_paths = [
                    file_path.lstrip("/"),
                    file_path,
                    f"src/{file_path}",
                    f"src/{file_path.lstrip('/')}",
                ]
                
                found_file = None
                for path_variant in possible_paths:
                    full_path = workspace / path_variant
                    if full_path.exists() and full_path.is_file():
                        found_file = (path_variant, full_path)
                        break
                
                if not found_file:
                    # Try to find file by name
                    file_name = Path(file_path).name
                    matching_files = list(workspace.rglob(file_name))
                    if matching_files:
                        # Prefer files in src/ directory
                        src_files = [f for f in matching_files if "src" in str(f)]
                        if src_files:
                            found_file = (str(src_files[0].relative_to(workspace)), src_files[0])
                        else:
                            found_file = (str(matching_files[0].relative_to(workspace)), matching_files[0])
                
                if found_file:
                    path_variant, full_path = found_file
                    # Skip config files unless explicitly mentioned
                    is_config = any(pattern in path_variant.lower() for pattern in config_file_patterns)
                    if is_config:
                        self.logger.info("Skipping config file", file=path_variant)
                        continue
                    
                    try:
                        file_size = full_path.stat().st_size
                        if file_size > max_file_size:
                            self.logger.warning("File too large, skipping", file=path_variant, size=file_size)
                            continue
                        
                        content = full_path.read_text()
                        content = truncate_file_content(content, max_code_length)
                        code_parts.append(f"File: {path_variant}\n{content}\n")
                        files_used.append(path_variant)
                    except Exception as e:
                        self.logger.warning("Failed to read file", file=path_variant, error=str(e))
                        continue
                else:
                    self.logger.warning("Could not find file", file=file_path)

            if files_used:
                return {
                    "files": files_used,
                    "code": "\n".join(code_parts),
                    "context": f"Bug: {bug_summary}\n\n{bug_description[:500]}",  # Limit context length
                    "project_type": await self.docker_manager.detect_project_type(str(workspace)),
                }

        # Otherwise, search for relevant files based on bug description
        # But exclude config files
        keywords = self._extract_keywords(bug_description + " " + bug_summary)
        relevant_files = []

        # Search for common source file extensions
        source_extensions = ["*.py", "*.js", "*.jsx", "*.ts", "*.tsx", "*.java", "*.go", "*.rs"]
        
        for ext in source_extensions:
            for file_path in workspace.rglob(ext):
                try:
                    # Skip large files, node_modules, and config files
                    file_str = str(file_path)
                    if ("node_modules" in file_str or 
                        file_path.stat().st_size > max_file_size or
                        any(pattern in file_str.lower() for pattern in config_file_patterns)):
                        continue
                    
                    content = file_path.read_text()
                    if any(keyword.lower() in content.lower() for keyword in keywords):
                        relevant_files.append(str(file_path.relative_to(workspace)))
                        if len(relevant_files) >= max_files:
                            break
                except Exception:
                    continue
            if len(relevant_files) >= max_files:
                break

        code_parts = []
        for file_path in relevant_files[:max_files]:
            full_path = workspace / file_path
            try:
                content = full_path.read_text()
                content = truncate_file_content(content, max_code_length)
                code_parts.append(f"File: {file_path}\n{content}\n")
            except Exception:
                continue

        return {
            "files": relevant_files[:max_files],
            "code": "\n".join(code_parts),
            "context": f"Bug: {bug_summary}\n\n{bug_description[:500]}",  # Limit context length
            "project_type": await self.docker_manager.detect_project_type(str(workspace)),
        }

    def _build_enhanced_context(
        self, 
        base_context: str, 
        project_structure: Dict[str, Any],
        files_to_fix: List[str]
    ) -> str:
        """Build enhanced context with project structure understanding."""
        context_parts = [base_context]
        
        if project_structure:
            context_parts.append("\n## Project Structure:")
            
            if project_structure.get("entry_points"):
                context_parts.append(f"Entry points: {', '.join(project_structure['entry_points'])}")
            
            if project_structure.get("component_files"):
                context_parts.append("Component files:")
                for comp, file_path in project_structure["component_files"].items():
                    context_parts.append(f"  - {comp}: {file_path}")
            
            if project_structure.get("import_relationships"):
                context_parts.append("\n## File Relationships:")
                for file_path, imports in project_structure["import_relationships"].items():
                    if imports:
                        context_parts.append(f"  {file_path} imports: {', '.join(imports[:5])}")
        
        context_parts.append(f"\n## Files to Fix:")
        context_parts.append(f"Based on project analysis, fix should be applied to: {', '.join(files_to_fix)}")
        context_parts.append("\nIMPORTANT: Only modify the files listed above. Do not modify config files or entry points unless explicitly required.")
        
        return "\n".join(context_parts)
    
    def _extract_keywords(self, text: str) -> List[str]:
        """Extract keywords from bug description."""
        # Simple keyword extraction
        words = text.lower().split()
        # Filter out common words
        stop_words = {"the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "of", "with", "by"}
        keywords = [w for w in words if len(w) > 3 and w not in stop_words]
        return keywords[:10]  # Return top 10 keywords

    def _extract_code_from_response(self, response: str) -> Dict[str, Any]:
        """Extract code changes from AI response, parsing structured change format.
        
        Returns:
            Dict with:
            - 'type': 'minimal' (specific changes) or 'complete' (full file)
            - 'changes': List of change dicts with 'old', 'new', 'context'
            - 'code': Full code if type is 'complete'
        """
        import re
        
        # Look for structured change format (OLD CODE / NEW CODE)
        # Match patterns like:
        # OLD CODE: ... NEW CODE: ...
        # or within code blocks with comments
        old_new_pattern = r"(?:OLD CODE|old code).*?:\s*\n(.*?)\n\s*(?:NEW CODE|new code).*?:\s*\n(.*?)(?=\n\s*(?:OLD CODE|NEW CODE|Change|```|$))"
        matches = re.findall(old_new_pattern, response, re.IGNORECASE | re.DOTALL)
        
        if matches:
            # Found structured changes
            changes = []
            for old_code, new_code in matches:
                # Clean both old and new code to remove any instruction comments
                old_code = self._clean_code_block(old_code.strip())
                new_code = self._clean_code_block(new_code.strip())
                
                if old_code and new_code:
                    changes.append({
                        "old": old_code,
                        "new": new_code,
                        "context": None
                    })
            
            if changes:
                self.logger.info("Extracted structured changes", change_count=len(changes))
                return {"type": "minimal", "changes": changes}
        
        # Look for line-based changes (Change line X from: ... To: ...)
        line_change_pattern = r"(?:Change|change).*?line\s+(\d+).*?from:\s*\n(.*?)\n.*?to:\s*\n(.*?)(?=\n|$)"
        line_matches = re.findall(line_change_pattern, response, re.IGNORECASE | re.DOTALL)
        
        if line_matches:
            changes = []
            for line_num, old_line, new_line in line_matches:
                # Clean the lines to remove instruction comments
                old_line_cleaned = self._clean_code_block(old_line.strip())
                new_line_cleaned = self._clean_code_block(new_line.strip())
                
                if old_line_cleaned and new_line_cleaned:
                    changes.append({
                        "old": old_line_cleaned,
                        "new": new_line_cleaned,
                        "line_number": int(line_num),
                        "context": None
                    })
            
            if changes:
                self.logger.info("Extracted line-based changes", change_count=len(changes))
                return {"type": "minimal", "changes": changes}
        
        # Fallback: Extract code blocks (might be complete file or snippets)
        code_blocks = []
        if "```" in response:
            parts = response.split("```")
            for i, part in enumerate(parts):
                if i % 2 == 1:  # Odd indices are code blocks
                    lines = part.split("\n")
                    if lines:
                        lang = lines[0].strip().lower()
                        code_languages = [
                            "python", "javascript", "js", "typescript", "ts", "tsx", "jsx",
                            "java", "go", "rust", "ruby", "php", "c", "cpp", "c++"
                        ]
                        if lang in code_languages:
                            code_blocks.append("\n".join(lines[1:]))
                        else:
                            code_blocks.append(part)
                    else:
                        code_blocks.append(part)
        
        # If no code blocks found, use the whole response
        if not code_blocks:
            code_blocks = [response]
        
        # Clean up each code block
        cleaned_blocks = []
        for code in code_blocks:
            cleaned = self._clean_code_block(code)
            if cleaned.strip():
                cleaned_blocks.append(cleaned)
        
        # Return as complete file (will be checked if it's actually minimal)
        code = cleaned_blocks[0] if cleaned_blocks else response
        return {"type": "complete", "code": code, "changes": []}
    
    def _clean_code_block(self, code: str) -> str:
        """Remove file path metadata, instruction comments, and other non-code content."""
        lines = code.split("\n")
        cleaned_lines = []
        
        import re
        
        # Patterns to remove - instruction comments and metadata
        skip_patterns = [
            r"^File:\s*",  # "File: path/to/file"
            r"^//\s*File:\s*",  # "// File: path/to/file"
            r"^#\s*File:\s*",  # "# File: path/to/file"
            r"^/\*\s*File:\s*",  # "/* File: path/to/file"
            r"^//\s*Path:\s*",  # "// Path: ..."
            r"^#\s*Path:\s*",  # "# Path: ..."
            r"^//\s*OLD CODE",  # "// OLD CODE:"
            r"^//\s*NEW CODE",  # "// NEW CODE:"
            r"^//\s*Change",  # "// Change line X"
            r"^//\s*To:",  # "// To:"
            r"^//\s*From:",  # "// From:"
            r"^#\s*OLD CODE",  # "# OLD CODE:"
            r"^#\s*NEW CODE",  # "# NEW CODE:"
        ]
        
        # Instruction keywords that shouldn't be in code
        instruction_keywords = [
            "old code", "new code", "change line", "lines x-y", "context:",
            "old:", "new:", "from:", "to:", "replace", "update"
        ]
        
        for line in lines:
            stripped = line.strip()
            should_skip = False
            
            # Skip empty lines at start (but keep them later for formatting)
            if not stripped and len(cleaned_lines) == 0:
                continue
            
            # Check skip patterns
            for pattern in skip_patterns:
                if re.match(pattern, stripped, re.IGNORECASE):
                    should_skip = True
                    break
            
            # Skip instruction comments (comments that contain instruction keywords)
            if not should_skip and (stripped.startswith("//") or stripped.startswith("#") or stripped.startswith("/*")):
                # Check if it's an instruction comment
                comment_text = re.sub(r"^//\s*|^#\s*|^/\*\s*|\s*\*/$", "", stripped, flags=re.IGNORECASE)
                if any(keyword in comment_text.lower() for keyword in instruction_keywords):
                    should_skip = True
            
            # Skip lines that are just file paths (contain slashes and file extensions)
            if not should_skip and ("/" in stripped or "\\" in stripped):
                # Check if it looks like a file path comment
                if (stripped.startswith("//") or stripped.startswith("#") or stripped.startswith("/*")) and \
                   any(ext in stripped for ext in [".tsx", ".ts", ".jsx", ".js", ".py", ".java"]):
                    should_skip = True
            
            if not should_skip:
                cleaned_lines.append(line)
        
        cleaned_code = "\n".join(cleaned_lines)
        
        # Remove leading/trailing blank lines
        cleaned_code = cleaned_code.strip()
        
        return cleaned_code

    async def _apply_fix(self, file_path: Path, fix_data: Dict[str, Any]) -> None:
        """Apply fix to a file intelligently, preserving file structure.
        
        Args:
            file_path: Path to the file to fix
            fix_data: Dict with 'type' ('minimal' or 'complete') and either:
                     - 'changes': List of change dicts with 'old' and 'new' code
                     - 'code': Complete file code
        """
        try:
            original_content = file_path.read_text()
            original_lines = original_content.split("\n")
            
            if fix_data.get("type") == "minimal" and fix_data.get("changes"):
                # Apply minimal changes - find and replace specific code sections
                modified_content = original_content
                changes_applied = 0
                
                for change in fix_data["changes"]:
                    old_code = change.get("old", "").strip()
                    new_code = change.get("new", "").strip()
                    line_number = change.get("line_number")
                    
                    if not old_code or not new_code:
                        continue
                    
                    # Try to find and replace the old code with new code
                    if old_code in modified_content:
                        # Simple string replacement
                        modified_content = modified_content.replace(old_code, new_code, 1)
                        changes_applied += 1
                        self.logger.info("Applied change", file=str(file_path), old_preview=old_code[:50])
                    elif line_number:
                        # Line-based replacement
                        if 1 <= line_number <= len(original_lines):
                            # Replace the specific line
                            line_idx = line_number - 1
                            if old_code.strip() in original_lines[line_idx]:
                                original_lines[line_idx] = new_code
                                modified_content = "\n".join(original_lines)
                                changes_applied += 1
                                self.logger.info("Applied line change", file=str(file_path), line=line_number)
                    else:
                        # Try fuzzy matching - find similar code block
                        # Split old_code into lines and try to find matching section
                        old_lines = [l.strip() for l in old_code.split("\n") if l.strip()]
                        if old_lines:
                            # Find first matching line
                            for i, orig_line in enumerate(original_lines):
                                if old_lines[0].strip() in orig_line.strip():
                                    # Found potential match, try to replace block
                                    match_end = min(i + len(old_lines), len(original_lines))
                                    matched_block = "\n".join(original_lines[i:match_end])
                                    if old_code.strip() in matched_block or len(old_lines) == 1:
                                        # Replace the matched section
                                        new_lines = new_code.split("\n")
                                        original_lines[i:match_end] = new_lines
                                        modified_content = "\n".join(original_lines)
                                        changes_applied += 1
                                        self.logger.info("Applied fuzzy match change", file=str(file_path), start_line=i+1)
                                        break
                    
                    if changes_applied == 0:
                        self.logger.warning("Could not apply change", file=str(file_path), old_preview=old_code[:100])
                
                if changes_applied > 0:
                    # Validate before writing
                    if self._validate_code(modified_content, file_path):
                        file_path.write_text(modified_content)
                        self.logger.info("Fix applied (minimal changes)", file=str(file_path), changes_applied=changes_applied)
                    else:
                        self.logger.error("Modified code failed validation, not applying", file=str(file_path))
                        raise ValueError("Modified code failed validation - contains invalid syntax")
                else:
                    # Fallback to complete file if minimal changes couldn't be applied
                    self.logger.warning("No minimal changes applied, falling back to complete file", file=str(file_path))
                    code = fix_data.get("code", "")
                    if code:
                        cleaned_code = self._clean_code_block(code)
                        final_code = self._ensure_clean_file_start(cleaned_code)
                        if self._validate_code(final_code, file_path):
                            file_path.write_text(final_code)
                            self.logger.info("Fix applied (complete file fallback)", file=str(file_path))
                        else:
                            self.logger.error("Fallback code failed validation", file=str(file_path))
                            raise ValueError("Fallback code failed validation")
                    else:
                        raise ValueError("No valid fix data provided")
            else:
                # Complete file replacement
                code = fix_data.get("code", "")
                if not code:
                    raise ValueError("No code provided in fix_data")
                
                cleaned_code = self._clean_code_block(code)
                
                # Check if it's actually a complete file or just a snippet
                is_complete_file = self._is_complete_file(cleaned_code, file_path)
                
                if is_complete_file:
                    final_code = self._ensure_clean_file_start(cleaned_code)
                    # Validate the code before writing
                    if self._validate_code(final_code, file_path):
                        file_path.write_text(final_code)
                        self.logger.info("Fix applied (complete file)", file=str(file_path))
                    else:
                        self.logger.error("Generated code failed validation, not applying", file=str(file_path))
                        raise ValueError("Generated code failed validation - contains invalid syntax or instruction comments")
                else:
                    # Try to merge intelligently
                    merged_code = self._merge_fix_intelligently(original_content, cleaned_code)
                    if self._validate_code(merged_code, file_path):
                        file_path.write_text(merged_code)
                        self.logger.info("Fix applied (merged)", file=str(file_path))
                    else:
                        self.logger.error("Merged code failed validation, not applying", file=str(file_path))
                        raise ValueError("Merged code failed validation")
                
        except Exception as e:
            self.logger.error("Failed to apply fix", file=str(file_path), error=str(e))
            raise
    
    def _is_complete_file(self, code: str, file_path: Path) -> bool:
        """Check if the code looks like a complete file."""
        # Check for common file structure indicators
        has_imports = "import" in code.lower() or "require" in code.lower() or "from" in code.lower()
        has_content = len(code.strip()) > 50  # Has substantial content
        has_structure = "{" in code or "(" in code or "def " in code or "function" in code or "const" in code or "export" in code
        
        # For React/TypeScript files, check for component structure
        if file_path.suffix in [".tsx", ".jsx", ".ts", ".js"]:
            has_component = "function" in code or "const" in code or "export" in code or "return" in code
        
        return has_imports and has_content and (has_structure or (file_path.suffix in [".tsx", ".jsx", ".ts", ".js"] and "return" in code))
    
    def _ensure_clean_file_start(self, code: str) -> str:
        """Ensure the file starts with actual code, not metadata."""
        lines = code.split("\n")
        cleaned_lines = []
        found_code_start = False
        
        for line in lines:
            # Skip metadata lines at the start
            if not found_code_start:
                # Check if this looks like actual code (not a comment with file path)
                stripped = line.strip()
                if not stripped:
                    continue  # Skip blank lines at start
                
                # If it's a comment that looks like metadata, skip it
                if (stripped.startswith("//") or stripped.startswith("#") or stripped.startswith("/*")) and \
                   ("File:" in stripped or "Path:" in stripped or "/" in stripped and any(ext in stripped for ext in [".tsx", ".ts", ".jsx", ".js"])):
                    continue
                
                # If we hit actual code (import, export, function, const, etc.), start including
                if any(stripped.startswith(keyword) for keyword in ["import", "export", "function", "const", "let", "var", "class", "interface", "type"]):
                    found_code_start = True
                    cleaned_lines.append(line)
                elif not (stripped.startswith("//") or stripped.startswith("#") or stripped.startswith("/*") or stripped.startswith("*")):
                    # Not a comment, must be code
                    found_code_start = True
                    cleaned_lines.append(line)
            else:
                cleaned_lines.append(line)
        
        return "\n".join(cleaned_lines)
    
    def _merge_fix_intelligently(self, original: str, fix: str) -> str:
        """Intelligently merge fix into original file."""
        # For now, if fix doesn't look complete, try to find the changed section
        # and replace it. This is a simplified approach.
        
        # If fix is very short, it might be a snippet - try to find where it belongs
        if len(fix.strip()) < 200:
            # Try to find matching context in original
            fix_lines = [l.strip() for l in fix.split("\n") if l.strip()]
            if fix_lines:
                # Look for the first substantial line of fix in original
                for fix_line in fix_lines[:3]:
                    if len(fix_line) > 10 and fix_line in original:
                        # Found context, but merging is complex - for now, use original
                        # In production, use AST-based patching
                        self.logger.warning("Fix appears to be a snippet, using original file", fix_length=len(fix))
                        return original
        
        # If fix looks substantial, use it
        return fix
    
    def _validate_code(self, code: str, file_path: Path) -> bool:
        """Validate that code doesn't contain instruction comments or obvious syntax errors."""
        if not code or not code.strip():
            return False
        
        lines = code.split("\n")
        
        # Check for instruction comments in the first few lines (where they're most likely to appear)
        instruction_keywords = [
            "old code", "new code", "change line", "lines x-y", "context:",
            "old:", "new:", "from:", "to:", "replace", "update"
        ]
        
        # Check first 5 lines for instruction comments
        for i, line in enumerate(lines[:5]):
            stripped = line.strip().lower()
            # If it's a comment line, check if it contains instruction keywords
            if stripped.startswith("//") or stripped.startswith("#") or stripped.startswith("/*"):
                if any(keyword in stripped for keyword in instruction_keywords):
                    self.logger.warning("Found instruction comment in code", line=i+1, content=line[:50])
                    return False
        
        # Check for obvious syntax errors - lines that start with unexpected keywords
        # This is a basic check - full syntax validation would require a parser
        for i, line in enumerate(lines[:10]):  # Check first 10 lines
            stripped = line.strip()
            # Skip empty lines and comments
            if not stripped or stripped.startswith("//") or stripped.startswith("#") or stripped.startswith("/*"):
                continue
            
            # Check for common instruction patterns that might have slipped through
            if any(pattern in stripped.lower() for pattern in ["old code", "new code", "change line", "to:", "from:"]):
                self.logger.warning("Found instruction pattern in code", line=i+1, content=line[:50])
                return False
        
        return True

    async def _write_tests(self, workspace_path: str, test_code: str) -> List[str]:
        """Write test files."""
        workspace = Path(workspace_path)
        test_dir = workspace / "tests"
        test_dir.mkdir(exist_ok=True)

        # Extract and write test files
        test_files = []
        if "```" in test_code:
            parts = test_code.split("```")
            for i, part in enumerate(parts):
                if i % 2 == 1:  # Code blocks
                    lines = part.split("\n")
                    if lines and any(ext in lines[0] for ext in [".py", ".js", ".java"]):
                        lang = "py" if ".py" in lines[0] else "js" if ".js" in lines[0] else "java"
                        test_file = test_dir / f"test_fix_{len(test_files)}.{lang}"
                        test_file.write_text("\n".join(lines[1:]) if len(lines) > 1 else part)
                        test_files.append(str(test_file.relative_to(workspace)))
        else:
            # Write as single test file
            test_file = test_dir / "test_fix.py"
            test_file.write_text(test_code)
            test_files.append(str(test_file.relative_to(workspace)))

        return test_files

