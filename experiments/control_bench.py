"""Shared bench helpers: capture an original, test one control reversibly, JSONL evidence, report.

Task 7-8 screens admit only control records with outcome == "confirmed" and
restoration.verification == "confirmed". Restoration runs in `finally` after every attempted write
(AGENTS.md); a restoration failure is reported in its own field, never folded into the write outcome.
"""
from __future__ import annotations

import json
import math
import os
import signal
import sys
import time
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from assistant.contract import Command, validate_command
from assistant.controls import ControlDescriptor, choose_distinct_value
from translator import vehicle_adapter as va


class StopFlag:
    """Context manager: SIGINT/SIGTERM/SIGHUP only set `.signal`; nothing raises mid-control.

    Callers check the flag BETWEEN controls, so a write is always followed by its restoration."""
    SIGNALS = tuple(getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP") if hasattr(signal, name))

    def __enter__(self):
        self.signal = None
        # a signal that was already ignored (e.g. nohup) stays ignored
        self._old = {n: signal.signal(n, self._set) for n in self.SIGNALS if signal.getsignal(n) != signal.SIG_IGN}
        return self

    def _set(self, number, frame):
        self.signal = self.signal or number

    def __exit__(self, *exc):
        for number, handler in self._old.items():
            signal.signal(number, handler)


def same_value(descriptor: ControlDescriptor, a, b) -> bool:
    if descriptor.value_kind == "number":
        return (isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool)
                and not isinstance(b, bool) and math.isclose(a, b, abs_tol=descriptor.step * 1e-6, rel_tol=0))
    return type(a) is type(b) and a == b


def latest_controls(records: list[dict]) -> dict[str, dict]:
    return {r["candidate_id"]: r for r in records if r["type"] == "control"}


def unresolved(records: list[dict]) -> tuple[set[str], list[dict]]:
    """(candidates whose latest record is a control that attempted a write, records whose original must be
    observed before resuming). Controls that never wrote (disabled, read_error, skipped) are tested again.

    The risky ones are an intent with no later control record (crash between write and append) and a
    control whose restoration failed."""
    latest = {r["candidate_id"]: r for r in records if r["type"] in {"intent", "control"}}
    return ({c for c, r in latest.items() if r["type"] == "control" and r["write"] is not None},
            [r for r in latest.values() if r["type"] == "intent" or r["restoration_failed"]])


def capture_original(translator, descriptor: ControlDescriptor) -> Command:
    """Read the live value and return the validated command that restores it. Never writes."""
    state = translator.read_state()
    key = descriptor.observation_key
    if key not in state:
        reason = state["unavailable"].get(key) or state["read_errors"].get(key) or "not observed"
        raise ValueError(f"original unavailable: {reason}")
    command = Command(descriptor.tool_name, {descriptor.argument: state[key]})
    validate_command(command, translator.capabilities)
    return command


def test_control(factory, descriptor: ControlDescriptor, on_intent=None) -> dict:
    """Write one distinct valid value once, confirm it, restore the original. Returns one control record.

    `factory(descriptor)` builds a fresh translator (e.g. `functools.partial(CandidateTranslator, serial)`).
    Callers must hold a StopFlag so a signal cannot interrupt the write/restore sequence.
    `on_intent(record)` is called (and should append + flush) BEFORE the write, so a crash leaves evidence."""
    record = {"type": "control", "candidate_id": descriptor.candidate_id, "descriptor": asdict(descriptor),
              "original": None, "target": None, "pre_write": None, "stationary": None, "write": None, "after_state": None,
              "restoration": {"verification": "not_attempted", "attempted": False, "error": None, "response": None},
              "final_state": None, "outcome": None, "reason": None, "errors": [], "restoration_failed": False}
    translator = restore = None
    try:
        translator = factory(descriptor)
        if translator.descriptor is None or not translator.discovery.get("validated"):
            record.update(outcome="disabled", reason=translator.discovery.get("error", "descriptor not validated"))
            return record
        try:
            restore = capture_original(translator, descriptor)
        except (ValueError, va.AdapterError) as exc:
            record.update(outcome="read_error", reason=str(exc))
            return record
        record["original"] = restore.args[descriptor.argument]
        try:
            record["target"] = choose_distinct_value(descriptor, record["original"])
            target = Command(descriptor.tool_name, {descriptor.argument: record["target"]})
            validate_command(target, translator.capabilities)
        except ValueError as exc:
            record.update(outcome="skipped", reason=str(exc))
            return record
        if on_intent:
            on_intent({"type": "intent", "candidate_id": descriptor.candidate_id, "original": record["original"],
                       "target": record["target"], "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
        result = translator.execute(target)  # refuses unless stationary and the observation is available
        state = result.state_before or {}
        keys = ("PERF_VEHICLE_SPEED@0", "CURRENT_GEAR@0", "GEAR_SELECTION@0", "PARKING_BRAKE_ON@0")
        record["stationary"] = {key: state.get(key) for key in keys}
        for kind in ("unavailable", "read_errors"):
            record["stationary"][kind] = {k: v for k, v in state.get(kind, {}).items() if k in keys}
        if not result.write_attempted:
            record.update(outcome="skipped", reason=result.error)
            return record
        record["write"] = {"executed": result.executed, "response": result.write_response,
                           "error": result.error, "verification": result.verification}
        record["after_state"] = result.state_after
        pre = state.get(descriptor.observation_key)
        record["pre_write"] = pre
        if result.verification == "confirmed":
            record["outcome"] = "write_error_confirmed_change" if result.error else "confirmed"
        elif result.error:
            record["outcome"] = "write_error"
        else:
            record["outcome"] = "mismatch" if result.verification == "mismatch" else "read_error"
        if record["outcome"] in {"confirmed", "write_error_confirmed_change"}:
            if pre is None:
                record.update(outcome="read_error", reason="pre-write observation missing")
            elif not same_value(descriptor, pre, record["original"]):
                record.update(outcome="mismatch", reason="pre-write observation differs from the captured original")
    except Exception as exc:  # anything else (incl. KeyboardInterrupt) still restores in `finally`, then propagates
        record["errors"].append(repr(exc))
        attempted = bool(translator is not None and translator.write_attempts)
        record["outcome"] = "write_error" if attempted else "skipped"
    finally:
        if translator is not None and restore is not None and translator.write_attempts:
            restoration = record["restoration"]
            restoration["attempted"] = True
            try:
                done = translator.execute_restoration(restore)
                restoration.update(verification=done.verification if done.write_attempted else "unknown",
                                   error=done.error, response=done.write_response)
                record["final_state"] = done.state_after
            except BaseException as exc:
                restoration.update(verification="unknown", error=repr(exc))
            record["restoration_failed"] = restoration["verification"] != "confirmed"
    return record


test_control.__test__ = False  # not a pytest test


def append_record(path, record: dict) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def read_records(path) -> list[dict]:
    out = []
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}: line {number} is not valid JSON (truncated write?): {exc}") from exc
    return out


def render_report(records: list[dict]) -> str:
    controls = list(latest_controls(records).values())
    inventory = [r for r in records if r["type"] == "inventory"]
    failures = [r for r in controls if r["restoration_failed"]]
    failed = [r for r in controls if r["outcome"] not in {"confirmed", "disabled"} and not r["restoration_failed"]]
    disabled_now = [r for r in controls if r["outcome"] == "disabled"]
    enabled_ids = [r["descriptor"]["candidate_id"] for r in records if r["type"] == "inventory" and r["enabled"]]
    tested = unresolved(records)[0]
    untested = [c for c in dict.fromkeys(enabled_ids) if c not in tested]
    end = next((r for r in reversed(records) if r["type"] == "end"), None)
    pending = [r for r in unresolved(records)[1] if r["type"] == "intent"]
    verified = [r for r in controls if r["outcome"] == "confirmed" and r["restoration"]["verification"] == "confirmed"]
    lines = ["# Control probe report", ""]

    def section(title, rows):
        lines.extend([f"## {title} ({len(rows)})", *(rows or ["none"]), ""])

    lines.extend([f"Untested enabled controls: {len(untested)}", ""])
    if end and end["stopped"]:
        lines.extend([f"Run stopped early: {end['stopped']}; {len(untested)} enabled controls untested.", ""])
    section("Writes with no result record (original must be verified)", [
        f"- {r['candidate_id']}: original {r['original']!r}" for r in pending])
    section("Restoration failures", [
        f"- {r['candidate_id']}: outcome {r['outcome']}, restoration {r['restoration']['verification']} "
        f"({r['restoration']['error']}); original {r['original']!r}" for r in failures])
    section("Failed control tests", [
        f"- {r['candidate_id']}: {r['outcome']} {r.get('reason') or r['errors'] or ''}" for r in failed])
    section("Controls disabled at test time", [f"- {r['candidate_id']}: {r['reason']}" for r in disabled_now])
    disabled = defaultdict(list)
    for r in inventory:
        if not r["enabled"]:
            disabled[r["reason"]].append(r["identity"])
    section("Disabled entries by reason", [f"- {reason}: {len(ids)} ({', '.join(ids[:5])}{', ...' if len(ids) > 5 else ''})"
                                           for reason, ids in sorted(disabled.items())])
    parser = dict.fromkeys(f"- {k} {f['identity']}: {f['reason']}" for r in records if r["type"] == "batch"
                           for k in ("config_failures", "enum_failures") for f in r.get(k, []))
    section("Parser failures", list(parser))
    effects = []
    for r in records:
        if r["type"] == "side_effects":
            effects += ([f"- READ ERROR: {r['error']}"] if r["error"] else
                        [f"- {k}: {c['before']!r} -> {c['after']!r}" for k, c in r["changes"].items()])
    section("Side effects (keys that differ before/after)", effects)
    section("Verified controls", [f"- {r['candidate_id']}: {r['original']!r} -> {r['target']!r}, restored" for r in verified])
    return "\n".join(lines)
