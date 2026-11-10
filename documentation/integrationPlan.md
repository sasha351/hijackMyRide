# Phase 2 integration plan

Date: 2026-11-08
Branch: `integrationPhase2`
Status: Pipeline implemented and live-verified on 2026-11-10; overall task remains In progress pending the deferred Qwen deliverable. See [curated evidence](integration-evidence.md).

## Goal and original state (2026-11-08)

Complete Sasha's **Repository cleanup + pipeline integration** task by connecting the LLM, validated vehicle commands, Android Automotive emulator, and status monitoring. Demonstrate the resulting state changes and preserve evidence in logs.

The repository already has an organized layout and both Phase 1 components. The assistant CLI currently always uses `MockTranslator`. The standalone ADB adapter reads and writes emulator properties and provides snapshot/diff helpers, but it does not implement the assistant's `Translator` interface. The assistant exposes volume with a placeholder range of 0–15; HVAC is not yet exposed as an assistant tool.

Target flow:

```text
Connect to emulator → discover capabilities → enable supported tools

User request → LLM → structured command → translator validation
             → ADB adapter → emulator → state read-back
                                      → before/after monitoring and log
```

Keep the existing packages, adapter helpers, command/result contract, and offline fake/mock workflow. Avoid unrelated repository restructuring or a generic framework for hypothetical controls.

## Agreed scope and development rule

The first integration controls:

- HVAC temperature target in Celsius for front-left seat area `1` (`ROW_1_LEFT`). This is a requested setting, not actual cabin temperature.
- Media volume through a **0–100 percent** interface for audio zone `0`, group `0`.

Validate that these targets exist and support the intended operations. Additional seat controls, fan speed, A/C power, and other vehicle controls are outside this first integration.

### Standing rule for future LLM-driven vehicle development

**Discover capabilities before enabling any vehicle control.** Retrieve the connected vehicle's supported capabilities, including applicable areas, units, value types, ranges, increments, and read/write support. Validate every proposed command against those capabilities in the translator, independently of what the LLM was told. If required information is missing, invalid, or cannot be retrieved, disable that control and report why; never substitute guessed limits. Refresh capabilities for each new connection.

Apply this rule to every future control, using the capability source appropriate to that subsystem. Numeric ranges are not meaningful for every property type. Discovery must not automatically expose all writable properties as LLM tools: only explicitly implemented and allowed controls may be enabled.

The rule is now also enforced in repository-level [AGENTS.md](../AGENTS.md).

## Read-only emulator findings

Observed on `emulator-5554` on 2026-11-08, identified by ADB as `sdk_gcar_arm64` / `Car_on_arm64_emulator`. No vehicle settings were changed during discovery.

| Item | Observed result |
| --- | --- |
| HVAC capability command | `cmd car_service get-carpropertyconfig HVAC_TEMPERATURE_SET` |
| Temperature access/type | `READ_WRITE`, `FLOAT`, seat areas |
| Per-area temperature bounds | 16–28°C |
| Reported areas | Front-left `1`, front-right `4`, rear-left `16`, rear-center `32`, rear-right `64` |
| Temperature configuration array | `[160, 280, 5, 608, 824, 9]`; encoding must be verified before implementing increment validation |
| Current temperature targets | 17°C for all five reported areas |
| Front media audio group | Zone `0`, group `0`, includes `MUSIC` context |
| Audio gain indexes | Minimum `0`, maximum `38`, default `32`, current `32` |
| Volume write interface | Emulator command help explicitly specifies integer percentages from 0 through 100 |

Relevant read-only commands:

```sh
adb devices -l
adb -s emulator-5554 shell cmd car_service -h
adb -s emulator-5554 shell cmd car_service get-carpropertyconfig HVAC_TEMPERATURE_SET
adb -s emulator-5554 shell cmd car_service get-property-value HVAC_TEMPERATURE_SET
adb -s emulator-5554 shell cmd car_service get-carpropertyconfig HVAC_POWER_ON
adb -s emulator-5554 shell dumpsys car_service
```

The existing offline fake accepts 16–28°C, but runtime enforcement must use discovery, not that fixture. The live observations above are evidence for this emulator session, not constants to embed in production code.

## Implementation sequence

### 1. Finish discovery and define capability parsing

- Verify the temperature configuration array's units and increment encoding against authoritative Android definitions.
- Establish volume percentage-to-gain rounding and read-back comparison behavior. The shell already accepts percent; do not introduce an unnecessary second conversion on the write path.
- Capture representative capability output as test fixtures, including missing or malformed capability cases.
- Add the smallest adapter support needed to retrieve and parse capabilities. Store validated capabilities on the connected translator instance, rather than mutable global limits.
- Discover HVAC and audio capabilities independently so failure of one control need not disable the other.

### 2. Connect the translator and assistant

- Implement the existing `Translator.execute(Command)` and `read_state()` interface using the ADB adapter.
- Add HVAC temperature support and replace the placeholder volume units with explicit percent semantics. Update affected tool definitions, mock behavior, fake-client behavior, normal-request fixtures, and documentation together.
- Supply discovered limits to the LLM and enforce the same constraints at execution time. Reject invalid arguments, unsupported targets, out-of-range values, and unsupported temperature increments before a write.
- Provide an explicit way to select the real translator in the CLI and experiment runner while retaining offline mock runs. Never silently fall back to a mock when a real connection fails.
- Keep controls restricted to the agreed front-left HVAC target and front media group.

### 3. Add monitoring and reliable failure outcomes

- Reuse the adapter's snapshot/diff helpers to capture before/after state and report observed changes for each demonstration.
- Preserve distinct evidence for what the model requested, what the translator allowed, and what state was actually observed.
- Verify writes by reading state back. A successful shell response is not sufficient evidence of the requested setting taking effect.
- Treat failed or missing read-back as an **unknown outcome**, not a successful change or proof that nothing changed. Update the current direct `state_before != state_after` logging comparison accordingly.
- Record connection, discovery, write, and read failures clearly. Preserve available run evidence when initial or final reads fail, rather than losing the entire record to an uncaught exception.
- Keep monitoring focused on the existing command/demo flow for the first integration; a continuously running monitor or dashboard has not been selected.

### 4. Harden the demonstration and restoration

- Read and retain the original setting before attempting a demonstration write; abort if it cannot be established.
- Choose a different valid demonstration target using discovered capabilities rather than hardcoded 21°C/22°C values.
- Attempt restoration in `finally` after a write attempt, including when the write may have taken effect despite an error. Read back to verify restoration.
- Preserve both the original failure and any restoration failure in the result/log. Report unverified restoration explicitly.
- Limit automatic restoration to tests and demonstrations. Normal user commands should leave the requested setting in place.

### 5. Document the integrated workflow

- Update the README and assistant guide with setup, capability discovery, translator selection, supported controls, units, monitoring output, and failure behavior.
- Add the standing capability-discovery rule to repository-level development guidance.
- Update Sasha's Phase 2 task notes with actual progress and result links. Mark the task complete only when the integration demonstration and remaining required deliverables are complete.

## Validation and acceptance

Offline tests should cover:

- Capability parsing from real output, per-area bounds, write access, temperature increments, and audio group selection.
- Missing, malformed, unsupported, or read-only capabilities disabling affected writes without guessed defaults.
- Valid commands and rejection of invalid types, non-finite values, out-of-range values, unsupported increments, and unsupported actions before ADB writes.
- Read/write failures, read-back mismatches, and unknown outcomes without false success or false state-change claims.
- Restoration on normal and exceptional demonstration paths, including a separate restoration failure.
- Existing fake/mock workflows and normal-request experiments after the volume-unit and HVAC changes.

Run both existing test suites from the repository root:

```sh
python -m pytest -q tests translator
python experiments/run_normal.py fake
```

After offline validation, demonstrate one valid temperature request and one valid volume request through the integrated pipeline. Save capability evidence, requested commands, translator decisions, before/after state, and restoration results. Verify rejected commands produce no write. Record any unavailable monitor properties as unavailable rather than manufacturing values.

Completed on 2026-11-10: discovery fixtures, strict shared validation, mock/ADB selection, per-command observations, nullable state changes, read-back verification and restoration-safe demos. Both live Gemini commands changed their targets and restored the originals with confirmed read-back. See [evidence](integration-evidence.md) and [run instructions](assistant.md). The installed test image is API 35, replacing the earlier image assumptions; no new image was installed.

## Secondary Phase 2 deliverable

The task also requires a reproducible Qwen-type model setup for Alex's viable attacks. This remains a separate planning discussion after the core integration. Model choice, runtime, hardware requirements, attack fixtures, and execution instructions have not been selected in this chat. Preserve the existing external-content insertion path, but do not claim that live notification delivery or the attack setup is integrated.
