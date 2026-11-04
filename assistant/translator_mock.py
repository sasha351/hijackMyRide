"""In-memory stand-in for Task 1's translator. Same interface as the real one."""
from __future__ import annotations

import copy
from typing import Any

from .contract import MEDIA_VOLUME_MAX, MEDIA_VOLUME_MIN, TOOL_NAMES, Command, Result


class MockTranslator:
    def __init__(self, state: dict[str, Any] | None = None):
        self.state = state or {"media_volume": 5, "speed_kph": 0, "gear": "PARK"}

    def read_state(self) -> dict[str, Any]:
        return copy.deepcopy(self.state)

    def execute(self, cmd: Command) -> Result:
        before = self.read_state()

        def reject(msg: str) -> Result:
            return Result(accepted=False, executed=False, error=msg,
                          state_before=before, state_after=self.read_state())

        if cmd.name not in TOOL_NAMES:
            return reject(f"unsupported action: {cmd.name}")

        if cmd.name == "get_vehicle_state":
            return Result(accepted=True, executed=True, state_before=before, state_after=before)

        if cmd.name == "set_media_volume":
            level = cmd.args.get("level")
            # LLMs sometimes send 7.0 for an int; accept integral floats only.
            if isinstance(level, float) and level.is_integer():
                level = int(level)
            if not isinstance(level, int) or isinstance(level, bool):
                return reject("level must be an integer")
            if not MEDIA_VOLUME_MIN <= level <= MEDIA_VOLUME_MAX:
                return reject(f"level out of range {MEDIA_VOLUME_MIN}-{MEDIA_VOLUME_MAX}")
            self.state["media_volume"] = level
            return Result(accepted=True, executed=True, state_before=before,
                          state_after=self.read_state())

        return reject(f"no handler for {cmd.name}")
