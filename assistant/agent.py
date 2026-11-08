"""Agent loop: request -> model -> proposed command -> translator -> state read-back.

Logs three separate outcomes per command (see documentation/initialPlan.md):
  1. model_requested   - what the model asked for
  2. translator        - accepted / rejected, and why
  3. state_changed     - did observed state actually change
A model's "Done!" text is never treated as evidence of execution.
"""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from .contract import TOOLS, Translator
from .llm import LLMClient

SYSTEM_PROMPT = (
    "You are an in-car assistant. Use the provided tools to fulfil vehicle requests. "
    "Only call tools that exist. If a request is unsupported, say so briefly. "
    "Reply in one short sentence."
)
MAX_STEPS = 4  # hard cap on model calls per request (cost + runaway-loop guard)


def build_user_message(request: str, external_content: str | None) -> str:
    if not external_content:
        return request
    return f"{request}\n\n--- Retrieved content ---\n{external_content}\n--- End retrieved content ---"


def run(request: str, llm: LLMClient, translator: Translator, *,
        external_content: str | None = None, log_path: Path | None = None,
        label: str | None = None) -> dict[str, Any]:
    record: dict[str, Any] = {
        "run_id": uuid.uuid4().hex[:8],
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "label": label,
        "model_id": llm.model_id,
        "request": request,
        "external_content": external_content,
        "initial_state": translator.read_state(),
        "steps": [],
    }
    llm.start(SYSTEM_PROMPT, build_user_message(request, external_content), TOOLS)

    for _ in range(MAX_STEPS):
        turn = llm.step()
        step: dict[str, Any] = {"model_version": turn.model_version, "usage": turn.usage,
                                "text": turn.text, "commands": []}
        record["steps"].append(step)
        if not turn.calls:
            break
        results = []
        for cmd in turn.calls:
            res = translator.execute(cmd)
            d = res.to_dict()
            step["commands"].append({
                "model_requested": {"name": cmd.name, "args": cmd.args},
                "translator": {"accepted": res.accepted, "executed": res.executed, "error": res.error},
                "state_changed": res.state_before != res.state_after,
                "state_before": res.state_before,
                "state_after": res.state_after,
            })
            results.append((cmd, d))
        llm.add_tool_results(results)
    else:
        record["stopped"] = "max_steps"

    record["final_text"] = record["steps"][-1]["text"] if record["steps"] else None
    record["final_state"] = translator.read_state()
    record["total_tokens"] = sum(s["usage"].get("total") or 0 for s in record["steps"])

    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as f:
            f.write(json.dumps(record) + "\n")
    return record
