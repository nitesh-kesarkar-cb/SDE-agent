"""AI client wrapper supporting both OpenAI and Anthropic (Claude)."""

import asyncio
import json
from typing import Any, Dict, List, Optional, Union

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam
from openai import RateLimitError
from anthropic import AsyncAnthropic
from anthropic.types import MessageParam

from config.settings import get_settings
from utils.logger import get_logger


class AIClient:
    """AI client wrapper supporting OpenAI and Anthropic (Claude)."""

    def __init__(self) -> None:
        """Initialize AI client."""
        self.settings = get_settings()
        self.provider = self.settings.ai.provider.lower()
        
        # Initialize provider-specific clients
        if self.provider == "anthropic":
            # Use Claude as primary
            self.anthropic_client = AsyncAnthropic(
                api_key=self.settings.anthropic.api_key,
                timeout=self.settings.anthropic.timeout,
            )
            self.openai_client = None
            self.logger = get_logger("ai_client")
            self.logger.info("Using Anthropic (Claude) as primary AI provider")
            # Claude has larger context windows
            self.max_input_tokens = 200000  # Claude 3.5 Sonnet supports up to 200K tokens
        elif self.provider == "openai":
            # Fallback to OpenAI
            client_kwargs: Dict[str, Any] = {
                "api_key": self.settings.openai.api_key,
            }
            if self.settings.openai.timeout:
                client_kwargs["timeout"] = self.settings.openai.timeout
            self.openai_client = AsyncOpenAI(**client_kwargs)
            self.anthropic_client = None
            self.logger = get_logger("ai_client")
            self.logger.info("Using OpenAI as AI provider")
            self.max_input_tokens = 8000  # Conservative limit for OpenAI
        else:
            raise ValueError(f"Unknown AI provider: {self.provider}. Use 'anthropic' or 'openai'")

    def _estimate_tokens(self, text: str) -> int:
        """Estimate token count (rough approximation: ~4 chars per token)."""
        return len(text) // 4

    def _truncate_code(self, code: str, max_tokens: int) -> str:
        """Truncate code to fit within token limit."""
        estimated_tokens = self._estimate_tokens(code)
        if estimated_tokens <= max_tokens:
            return code
        
        # Truncate to fit
        max_chars = max_tokens * 4
        truncated = code[:max_chars]
        self.logger.warning(
            "Code truncated to fit token limit",
            original_tokens=estimated_tokens,
            max_tokens=max_tokens,
            truncated_to=len(truncated) // 4
        )
        return truncated + "\n\n[... code truncated ...]"

    def _convert_messages_to_anthropic(self, messages: List[Dict[str, Any]]) -> tuple[List[MessageParam], Optional[str]]:
        """Convert OpenAI-style messages to Anthropic format."""
        anthropic_messages: List[MessageParam] = []
        system_message: Optional[str] = None
        
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            
            if role == "system":
                system_message = content if isinstance(content, str) else str(content)
            elif role == "user":
                anthropic_messages.append({
                    "role": "user",
                    "content": content if isinstance(content, str) else str(content),
                })
            elif role == "assistant":
                anthropic_messages.append({
                    "role": "assistant",
                    "content": content if isinstance(content, str) else str(content),
                })
        
        return anthropic_messages, system_message

    async def chat_completion(
        self,
        messages: Union[List[ChatCompletionMessageParam], List[Dict[str, Any]]],
        functions: Optional[List[Dict[str, Any]]] = None,
        function_call: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        max_retries: int = 3,
    ) -> Dict[str, Any]:
        """Make chat completion request with rate limit handling."""
        # Convert messages to dict format if needed
        if messages and isinstance(messages[0], dict):
            messages_dict = messages
        else:
            messages_dict = [{"role": m.get("role"), "content": m.get("content")} for m in messages]
        
        # Estimate total tokens in request
        total_text = " ".join([str(msg.get("content", "")) for msg in messages_dict if isinstance(msg.get("content"), str)])
        estimated_tokens = self._estimate_tokens(total_text)
        
        if estimated_tokens > self.max_input_tokens:
            self.logger.warning(
                "Request exceeds token limit, truncating",
                estimated_tokens=estimated_tokens,
                max_tokens=self.max_input_tokens
            )
            # Truncate the last user message (usually contains the code)
            for msg in reversed(messages_dict):
                if msg.get("role") == "user" and isinstance(msg.get("content"), str):
                    content = msg["content"]
                    # Reserve tokens for system message and prompt structure
                    reserved_tokens = 500
                    available_tokens = self.max_input_tokens - reserved_tokens - self._estimate_tokens(
                        " ".join([str(m.get("content", "")) for m in messages_dict if m != msg])
                    )
                    if available_tokens > 0:
                        msg["content"] = self._truncate_code(content, available_tokens)
                    break
        
        for attempt in range(max_retries):
            try:
                if self.provider == "anthropic":
                    # Use Claude
                    anthropic_messages, system_message = self._convert_messages_to_anthropic(messages_dict)
                    
                    kwargs: Dict[str, Any] = {
                        "model": self.settings.anthropic.model,
                        "messages": anthropic_messages,
                        "temperature": temperature or self.settings.anthropic.temperature,
                        "max_tokens": max_tokens or self.settings.anthropic.max_tokens,
                    }
                    
                    if system_message:
                        kwargs["system"] = system_message
                    
                    # Anthropic doesn't support function calling in the same way, skip for now
                    # TODO: Implement Anthropic tool use if needed
                    
                    response = await self.anthropic_client.messages.create(**kwargs)
                    
                    # Extract text content from Anthropic response
                    # Anthropic returns content as a list of content blocks
                    content_text = ""
                    if response.content:
                        for content_block in response.content:
                            if hasattr(content_block, 'text'):
                                content_text += content_block.text
                            elif isinstance(content_block, dict) and 'text' in content_block:
                                content_text += content_block['text']
                            elif isinstance(content_block, str):
                                content_text += content_block
                    
                    result = {
                        "content": content_text,
                        "role": "assistant",
                        "finish_reason": response.stop_reason or "stop",
                    }
                    
                    return result
                    
                else:
                    # Use OpenAI
                    kwargs: Dict[str, Any] = {
                        "model": self.settings.openai.model,
                        "messages": messages_dict,
                        "temperature": temperature or self.settings.openai.temperature,
                        "max_tokens": max_tokens or self.settings.openai.max_tokens,
                    }

                    if functions:
                        kwargs["tools"] = [{"type": "function", "function": func} for func in functions]
                        if function_call:
                            kwargs["tool_choice"] = "required" if function_call == "auto" else {"type": "function", "function": {"name": function_call}}

                    response = await self.openai_client.chat.completions.create(**kwargs)

                    result = {
                        "content": response.choices[0].message.content,
                        "role": response.choices[0].message.role,
                        "finish_reason": response.choices[0].finish_reason,
                    }

                    # Handle function calling
                    if response.choices[0].message.tool_calls:
                        result["tool_calls"] = [
                            {
                                "id": tc.id,
                                "type": tc.type,
                                "function": {
                                    "name": tc.function.name,
                                    "arguments": json.loads(tc.function.arguments),
                                },
                            }
                            for tc in response.choices[0].message.tool_calls
                        ]

                    return result
                    
            except (RateLimitError, Exception) as e:
                # Handle rate limits for both providers
                is_rate_limit = (
                    isinstance(e, RateLimitError) or
                    "rate_limit" in str(e).lower() or
                    "429" in str(e) or
                    "quota" in str(e).lower()
                )
                
                if is_rate_limit and attempt < max_retries - 1:
                    # Exponential backoff: wait longer for rate limits
                    wait_time = (2 ** attempt) * 10  # 10s, 20s, 40s
                    self.logger.warning(
                        "Rate limit hit, retrying",
                        attempt=attempt + 1,
                        wait_seconds=wait_time,
                        error=str(e),
                        provider=self.provider
                    )
                    await asyncio.sleep(wait_time)
                elif attempt < max_retries - 1:
                    self.logger.warning(
                        "AI API call failed, retrying",
                        attempt=attempt + 1,
                        error=str(e),
                        provider=self.provider
                    )
                    await asyncio.sleep(2 ** attempt)  # Exponential backoff
                else:
                    self.logger.error("AI API call failed after retries", error=str(e), provider=self.provider)
                    raise

    async def analyze_code(
        self, code: str, context: str, task: str
    ) -> Dict[str, Any]:
        """Analyze code with AI."""
        messages: List[ChatCompletionMessageParam] = [
            {
                "role": "system",
                "content": "You are an expert code reviewer and bug fixer. Analyze code carefully and provide detailed feedback.",
            },
            {
                "role": "user",
                "content": f"Context: {context}\n\nTask: {task}\n\nCode:\n```\n{code}\n```\n\nAnalyze this code and provide your findings.",
            },
        ]

        response = await self.chat_completion(messages)
        return {"analysis": response["content"], "raw_response": response}

    async def generate_fix(
        self, bug_description: str, code_context: str, affected_code: str
    ) -> Dict[str, Any]:
        """Generate bug fix using AI."""
        # Truncate inputs to fit token limits
        # Reserve: ~200 tokens for system message + prompt structure
        # Reserve: ~1000 tokens for response
        available_tokens = self.max_input_tokens - 1200
        
        # Estimate and truncate each component
        bug_desc_tokens = self._estimate_tokens(bug_description)
        context_tokens = self._estimate_tokens(code_context)
        code_tokens = self._estimate_tokens(affected_code)
        
        # Allocate tokens proportionally, but prioritize code
        # Code gets 50%, bug description 20%, context 30%
        code_limit = int(available_tokens * 0.5)
        bug_limit = int(available_tokens * 0.2)
        context_limit = int(available_tokens * 0.3)
        
        bug_description = self._truncate_code(bug_description, bug_limit)
        code_context = self._truncate_code(code_context, context_limit)
        affected_code = self._truncate_code(affected_code, code_limit)
        
        messages: List[Dict[str, Any]] = [
            {
                "role": "system",
                "content": """You are an expert software engineer. Generate precise, minimal bug fixes.

CRITICAL INSTRUCTIONS:
1. Provide ONLY the specific code changes needed to fix the bug
2. Include ONLY the lines that need to be changed, with clear context
3. Use this format for changes:
   - Show the OLD code (with line numbers or context markers)
   - Show the NEW code (what it should be replaced with)
   - If multiple changes, number them clearly

4. DO NOT include:
   - File paths or metadata comments
   - Entire file rewrites unless absolutely necessary
   - Unchanged code sections
   - Explanations outside code blocks

5. Format your response as:
   ```typescript
   // OLD CODE (lines X-Y or context):
   [old code here]
   
   // NEW CODE:
   [new code here]
   ```

OR if the change is minimal:
   ```typescript
   // Change line X from:
   old_line
   // To:
   new_line
   ```

Provide ONLY the minimal changes required to fix the bug.""",
            },
            {
                "role": "user",
                "content": f"""Bug Description:
{bug_description}

Code Context:
{code_context}

Current Code:
```typescript
{affected_code}
```

Analyze the bug and provide ONLY the minimal code changes needed to fix it. Show what needs to be changed and what it should be changed to. Do not rewrite the entire file unless the bug requires it.""",
            },
        ]

        response = await self.chat_completion(messages, temperature=0.3, max_tokens=2000)
        return {"fix": response["content"], "raw_response": response}

    async def generate_tests(
        self, code: str, bug_description: str, fix_description: str
    ) -> Dict[str, Any]:
        """Generate test cases using AI."""
        # Limit inputs to reduce token usage
        available_tokens = self.max_input_tokens - 800  # Reserve for response
        
        code_limit = int(available_tokens * 0.6)
        bug_limit = int(available_tokens * 0.2)
        fix_limit = int(available_tokens * 0.2)
        
        code = self._truncate_code(code, code_limit)
        bug_description = self._truncate_code(bug_description, bug_limit)
        fix_description = self._truncate_code(fix_description, fix_limit)
        
        messages: List[Dict[str, Any]] = [
            {
                "role": "system",
                "content": "You are an expert test engineer. Generate concise test cases.",
            },
            {
                "role": "user",
                "content": f"""Bug: {bug_description[:200]}

Fix: {fix_description[:200]}

Code:
```typescript
{code}
```

Generate unit tests for this fix. Keep it concise.""",
            },
        ]

        response = await self.chat_completion(messages, max_tokens=1500)
        return {"tests": response["content"], "raw_response": response}

