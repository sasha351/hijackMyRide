"""Inventory every live control, write each enabled one once, confirm it, and restore it.

    python experiments/probe_controls.py --serial emulator-NNNN \\
        --evidence logs/control_probe.jsonl --report logs/control_probe.md [--inventory-only] [--resume]

Only emulator serials are accepted. Evidence is one JSONL object per record, flushed as it is written
(types: batch, inventory, control, side_effects, end). Exit codes: 0 done, 1 restoration failure
(later controls are not tested), 3 adb connection lost, 2 refused, discovery failed or crashed, 130 stopped by SIGINT/SIGTERM/SIGHUP (the current control finishes and restores first).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict
from functools import partial
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from assistant.candidate_translator import _METADATA, CandidateTranslator
from assistant.controls import build_vhal_inventory
from assistant.non_vhal_controls import discover_non_vhal
from experiments.control_bench import (StopFlag, append_record, read_records, render_report, same_value,
                                       test_control, unresolved)
from translator import vehicle_adapter as va
from translator.capabilities import ConfigFailure, get_property_configs, parse_supported_enum_values

EXPECTED_VHAL_ENABLED = 226  # current API 35 emulator
_SECRET = re.compile(r"(?i)(bearer\s+\S+|(?:token|secret|password|api[_-]?key)\s*[:=]\s*\S+)")


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _git_commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              timeout=10).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _failures(failures) -> list[dict]:
    return [{"identity": f.identity, "reason": f.reason} for f in failures]


def _live_facts(entry, configs, values) -> dict:
    [config, *_] = [c for c in configs if c.property_id == entry.property_id.lower()] or [None]
    area = next((a for a in config.areas if a.area_id == entry.area_id), None) if config else None
    observed = values.get(entry.observation_key)
    return {"value_type": config and config.value_type, "access": config and config.access,
            "area_access": area and area.access, "change_mode": config and config.change_mode,
            "minimum": area and area.minimum, "maximum": area and area.maximum,
            "config_array": config and list(config.config_array),
            "status": observed and observed.status, "value": observed and observed.value}


def _side_effects(before_text, after_text, configs) -> dict:
    continuous = {f"{c.property_id if c.name == 'VENDOR_PROPERTY' else c.name}@{a.area_id}"
                  for c in configs if c.change_mode == "CONTINUOUS" for a in c.areas}
    before, after = va.parse_all(before_text), va.parse_all(after_text)
    if not before or not after:
        raise va.AdapterError("a property value dump is empty or unparseable")
    keys = {k for k in before.keys() & after.keys() if k not in continuous and
            before[k].status == after[k].status == "AVAILABLE"}
    return va.diff({k: before[k].value for k in keys}, {k: after[k].value for k in keys})


def _connected(serial, fingerprint) -> bool:
    try:
        return va.adb_shell(["getprop", "ro.build.fingerprint"], serial).strip() == fingerprint
    except va.AdapterError:
        return False


def probe(serial, metadata_path, evidence_path, report_path, *, inventory_only=False, resume=False,
          capture_dir=None) -> dict:
    if not isinstance(serial, str) or not re.fullmatch(r"emulator-\d+", serial):
        raise ValueError("ADB requires an explicit emulator serial, e.g. --serial emulator-5554")
    evidence, report = Path(evidence_path), Path(report_path)
    prior = []
    if evidence.exists() and evidence.stat().st_size:
        if not resume:
            raise FileExistsError(f"{evidence} is not empty; pass --resume to continue it")
        prior = read_records(evidence)
    elif resume:
        raise RuntimeError(f"nothing to resume: {evidence} is missing or empty")
    old_batch = next((r for r in reversed(prior) if r["type"] == "batch"), None)
    if resume and (old_batch is None or old_batch["serial"] != serial):
        raise RuntimeError("resume requires the same serial as the existing evidence")
    if "feature:android.hardware.type.automotive" not in va.adb_shell(["pm", "list", "features"], serial).splitlines():
        raise RuntimeError("selected emulator is not Automotive")
    fingerprint = va.adb_shell(["getprop", "ro.build.fingerprint"], serial).strip()
    if resume and (not fingerprint or old_batch["fingerprint"] != fingerprint):
        raise RuntimeError("resume requires the same build fingerprint as the existing evidence")

    metadata = json.loads(Path(metadata_path).read_text())
    config_text, configs, config_failures = get_property_configs(serial)
    values_text = va.adb_shell(["cmd", "car_service", "get-property-value"], serial, timeout=60)
    non_vhal, raw = discover_non_vhal(serial)
    enums, enum_failures = parse_supported_enum_values(raw.get("car_service_dump", ""))  # dump reused, not refetched
    if "car_service_dump" not in raw:
        enum_failures.append(ConfigFailure("car_service_dump", "dumpsys car_service unavailable"))
    values = va.parse_all(values_text)
    inventory = build_vhal_inventory(configs, values, metadata, enums) + non_vhal
    texts = {"configs": config_text, "values": values_text, **raw}

    evidence.parent.mkdir(parents=True, exist_ok=True)
    report.parent.mkdir(parents=True, exist_ok=True)
    if capture_dir:
        Path(capture_dir).mkdir(parents=True, exist_ok=True)
        for name, text in texts.items():
            (Path(capture_dir) / f"{name}.txt").write_text(_SECRET.sub("[redacted]", text))
    append_record(evidence, {
        "type": "batch", "serial": serial, "fingerprint": fingerprint, "ts": _now(),
        "metadata_source": metadata.get("source"), "git_commit": _git_commit(),
        "mode": "inventory-only" if inventory_only else "full", "resume": resume,
        "raw_sha256": {n: hashlib.sha256(t.encode()).hexdigest() for n, t in texts.items()},
        "config_failures": _failures(config_failures), "enum_failures": _failures(enum_failures)})
    have = {r["identity"] for r in prior if r["type"] == "inventory"}
    for entry in inventory:
        vhal = (entry.descriptor.backend == "vhal" if entry.descriptor else entry.property_id.startswith("0x"))
        identity = (entry.descriptor.candidate_id if entry.descriptor else
                    f"vhal:{entry.property_id.lower()}@0x{entry.area_id:x}" if vhal else
                    f"non_vhal:{entry.property_name}@{entry.area_id}")
        if identity not in have:
            append_record(evidence, {
                "type": "inventory", "identity": identity, "property_name": entry.property_name,
                "area_name": entry.area_name, "area_id": entry.area_id, "enabled": entry.enabled,
                "reason": entry.reason, "descriptor": asdict(entry.descriptor) if entry.descriptor else None,
                "live": _live_facts(entry, configs, values) if vhal else {}})
    candidates = [e.descriptor for e in inventory if e.enabled]
    vhal_enabled = sum(d.backend == "vhal" for d in candidates)
    print(f"inventory: {vhal_enabled} enabled VHAL (expected {EXPECTED_VHAL_ENABLED}), "
          f"{len(candidates) - vhal_enabled} enabled non-VHAL, {len(inventory) - len(candidates)} disabled, "
          f"{len(config_failures)} config and {len(enum_failures)} enum parser failures", flush=True)
    if vhal_enabled < EXPECTED_VHAL_ENABLED:
        print(f"WARNING: {EXPECTED_VHAL_ENABLED - vhal_enabled} fewer VHAL controls than expected", flush=True)

    counts, exit_code, stopped = Counter(), 0, None
    if inventory_only:
        append_record(evidence, {"type": "end", "ts": _now(), "exit_code": 0, "stopped": None, "outcomes": {}})
        report.write_text(render_report(read_records(evidence)))
        return {"exit_code": 0, "outcomes": {}, "stopped": None}

    done, risky = unresolved(prior)
    for old in risky:  # failed restoration, or a write whose result record was lost
        match = next((d for d in candidates if d.candidate_id == old["candidate_id"]), None)
        if match is None or not same_value(match, CandidateTranslator(serial, match).read_state().get(
                match.observation_key), old["original"]):
            raise RuntimeError(f"{old['candidate_id']}: recorded original is not observed now; "
                               "restore it manually before resuming")
    started, tested = time.monotonic(), 0
    with StopFlag() as flag:  # signals only set a flag; the loop checks it between controls
        try:
            for index, descriptor in enumerate(candidates, 1):
                if descriptor.candidate_id in done:
                    continue
                if flag.signal:
                    stopped = f"signal {flag.signal}"
                    break
                record = test_control(partial(CandidateTranslator, serial), descriptor,
                                      on_intent=partial(append_record, evidence))
                append_record(evidence, record)
                tested += 1
                counts[record["outcome"]] += 1
                left = round((time.monotonic() - started) / tested * (len(candidates) - index) / 60)
                state = ("restoration FAILED" if record["restoration_failed"] else
                         "restored" if record["restoration"]["verification"] == "confirmed" else "no write")
                print(f"[{index}/{len(candidates)}] {descriptor.driver_label} {record['outcome']}, "
                      f"{state}, ~{left} min left", flush=True)
                if record["write"] is None and not _connected(serial, fingerprint):
                    exit_code, stopped = 3, f"adb connection lost after {descriptor.candidate_id}"
                    break
                if record["restoration_failed"]:
                    exit_code, stopped = 1, f"restoration failed for {descriptor.candidate_id}"
                    break
        except Exception as exc:
            exit_code, stopped = 2, f"crashed: {exc!r}"
            raise
        finally:
            effects = {"type": "side_effects", "changes": {}, "error": None}
            try:  # reporting only; never writes
                effects["changes"] = _side_effects(values_text, va.adb_shell(
                    ["cmd", "car_service", "get-property-value"], serial, timeout=60), configs)
            except Exception as exc:
                effects["error"] = str(exc) or repr(exc)
            append_record(evidence, effects)
            if flag.signal and not exit_code:
                exit_code, stopped = 130, stopped or f"signal {flag.signal} during the final read"
            append_record(evidence, {"type": "end", "ts": _now(), "exit_code": exit_code, "stopped": stopped,
                                     "outcomes": dict(counts)})
            report.write_text(render_report(read_records(evidence)))
    return {"exit_code": exit_code, "outcomes": dict(counts), "stopped": stopped}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--serial", required=True, help="emulator-NNNN (physical devices are rejected)")
    parser.add_argument("--evidence", default="logs/control_probe.jsonl")
    parser.add_argument("--report", default="logs/control_probe.md")
    parser.add_argument("--metadata", default=str(_METADATA))
    parser.add_argument("--inventory-only", action="store_true", help="read-only: never writes the vehicle")
    parser.add_argument("--resume", action="store_true", help="continue an existing evidence file")
    parser.add_argument("--capture-fixtures", metavar="DIR", help="also save redacted raw discovery text there")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"emulator-\d+", args.serial):
        parser.error("--serial must be an emulator serial such as emulator-5554")
    try:
        return probe(args.serial, args.metadata, args.evidence, args.report, inventory_only=args.inventory_only,
                     resume=args.resume, capture_dir=args.capture_fixtures)["exit_code"]
    except (FileExistsError, RuntimeError, ValueError, OSError, va.AdapterError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
