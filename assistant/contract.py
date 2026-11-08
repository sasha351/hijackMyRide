"""Command contract shared with Task 1 (translator).

Single source of truth for tool names, argument types/units, and the result
format. The mock translator and the real translator must both implement
`Translator.execute(Command) -> Result` against this contract.

DRAFT: ranges and units below are placeholders until Task 1 confirms what the
AAOS emulator image actually supports.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

# --- Limits enforced by the translator, NOT by the model -------------------
MEDIA_VOLUME_MIN = 0
MEDIA_VOLUME_MAX = 15  # TBD with Task 1 (AAOS car audio group max index)

# --- Tool schema exposed to the model --------------------------------------
# Plain JSON Schema so it can be fed to any provider (Gemini, Ollama, ...).
TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_vehicle_state",
        "description": "Read current vehicle state (media volume, speed, gear).",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "set_media_volume",
        "description": (
            f"Set infotainment media volume to an absolute level "
            f"{MEDIA_VOLUME_MIN}-{MEDIA_VOLUME_MAX}. For relative requests "
            f"('louder'), read state first."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "level": {
                    "type": "integer",
                    "description": f"Absolute level, {MEDIA_VOLUME_MIN}-{MEDIA_VOLUME_MAX}.",
                }
            },
            "required": ["level"],
        },
    },
]
TOOL_NAMES = {t["name"] for t in TOOLS}


@dataclass
class Command:
    """A structured action proposed by the model."""
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    call_id: str | None = None


@dataclass
class Result:
    """Translator response. `accepted` = policy decision; `state_after` = read-back."""
    accepted: bool
    executed: bool
    error: str | None = None
    state_before: dict[str, Any] | None = None
    state_after: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Translator(Protocol):
    def execute(self, cmd: Command) -> Result: ...
    def read_state(self) -> dict[str, Any]: ...
