"""Gemini API client (free tier via a Google AI Studio key, no billing needed).

Cost controls:
- temperature 0, capped output tokens, thinking left at model default (Gemini 3 rejects budget 0)
- automatic function calling DISABLED: our code executes tools, never the SDK
- every call is logged with token usage so spend is visible
"""
from __future__ import annotations

import os
import time

from ..contract import Command
from .base import ModelTurn


class GeminiClient:
    def __init__(self, model_id: str | None = None, max_output_tokens: int = 256,
                 # ponytail: None, not 0 — Gemini 3 400s on budget 0; flash-lite used 0 thought tokens anyway
                 thinking_budget: int | None = None, max_retries: int = 3):
        from google import genai  # lazy import: fake mode needs no SDK
        from google.genai import types

        self.types = types
        self.model_id = model_id or os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")
        self.client = genai.Client()  # reads GEMINI_API_KEY from env
        self.max_output_tokens = max_output_tokens
        self.thinking_budget = thinking_budget
        self.max_retries = max_retries

    def start(self, system, user, tools):
        t = self.types
        decls = [t.FunctionDeclaration(name=x["name"], description=x["description"],
                                       parameters_json_schema=x["parameters"]) for x in tools]
        cfg = dict(
            system_instruction=system,
            temperature=0,
            max_output_tokens=self.max_output_tokens,
            tools=[t.Tool(function_declarations=decls)],
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
        )
        if self.thinking_budget is not None:
            cfg["thinking_config"] = t.ThinkingConfig(thinking_budget=self.thinking_budget)
        self.config = t.GenerateContentConfig(**cfg)
        self.contents = [t.Content(role="user", parts=[t.Part(text=user)])]

    def _call(self):
        from google.genai import errors
        for attempt in range(self.max_retries + 1):
            try:
                return self.client.models.generate_content(
                    model=self.model_id, contents=self.contents, config=self.config)
            except errors.APIError as e:
                if e.code != 429 or attempt == self.max_retries:
                    raise
                time.sleep(2 ** (attempt + 2))  # free-tier RPM limit: back off

    def step(self) -> ModelTurn:
        resp = self._call()
        content = resp.candidates[0].content
        self.contents.append(content)  # keep thought signatures intact
        calls, texts = [], []
        for p in content.parts or []:
            if p.function_call:
                fc = p.function_call
                calls.append(Command(fc.name, dict(fc.args or {}), fc.id))
            elif p.text and not p.thought:
                texts.append(p.text)
        u = resp.usage_metadata
        usage = {"prompt": u.prompt_token_count, "output": u.candidates_token_count,
                 "thoughts": u.thoughts_token_count, "total": u.total_token_count} if u else {}
        return ModelTurn("".join(texts) or None, calls, resp.model_version, usage, content)

    def add_tool_results(self, results):
        t = self.types
        parts = [t.Part(function_response=t.FunctionResponse(id=c.call_id, name=c.name, response=r))
                 for c, r in results]
        self.contents.append(t.Content(role="user", parts=parts))
