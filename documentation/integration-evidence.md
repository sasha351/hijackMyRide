# Emulator integration evidence — 2026-11-10

**Pipeline integration verified.** Gemini proposed both commands, the translator
accepted them, emulator read-back confirmed the changes, and restoration read-back
confirmed both original settings. The overall Phase 2 task remains **In progress**
because Qwen setup and attack experiments are deferred.

## Environment and reproduction

- Branch: `integrationPhase2`.
- AVD: `Automotive_1408p_landscape`; explicit serial `emulator-5554`.
- Installed image: Android 15, `android-35-ext15/android-automotive/arm64-v8a`.
- Fingerprint: `google/sdk_gcar_arm64/emulator_car64_arm64:15/AAI5.260516.001.A6/16618942:userdebug/test-keys`.
- Requested and returned model: `gemini-3.5-flash-lite`.
- All monitored properties were readable in the successful run; speed was 0 and gear was Park.

```sh
python -m pytest -q tests translator
python experiments/run_normal.py fake
python -u experiments/run_demo.py --provider gemini --serial emulator-5554 \
  --log logs/live-demo.jsonl
```

The demo requires a running Automotive emulator and local Gemini credentials.
It chooses different valid targets from current state, so a later run can use
different targets. It fails before writing when originals or restoration paths
cannot be established.

## Observed commands

| Control | Model command | Before → after | Verification | Restoration |
| --- | --- | --- | --- | --- |
| HVAC, front-left area 1 | `set_hvac_temperature(celsius=17.5)` | 17 → 17.5°C | confirmed | `celsius=17.0`, confirmed 17°C |
| Media, zone 0/group 0 | `set_media_volume(percent=82)` | gain 32 → 31 (84.2105 → 81.5789%) | confirmed | `percent=85`, confirmed gain 32 |

HVAC run `676b7a45` began at `2026-11-10T12:48:19-0500` and used 1,210 tokens.
Volume run `c980e725` began at `2026-11-10T12:48:25-0500` and used 1,143 tokens.
Both commands had `accepted=true`, `executed=true`, `write_attempted=true`,
`state_changed=true`, and `verification=confirmed`. Both restorations returned
`verification=confirmed`, with no write errors. Final readings were 17°C and
gain 32, exactly the originals. No other monitored values changed.

## Preserved evidence

- [Curated machine-readable record](integration-evidence.json): model identity,
  timestamps, requests, capabilities, decisions, observations and restorations.
- [HVAC config fixture](../fixtures/capabilities/hvac.txt): READ_WRITE FLOAT,
  area 1 bounds 16–28°C, configuration `[160,280,5,608,824,9]`.
- [Audio fixture](../fixtures/capabilities/audio.txt): selected active zone 0,
  group 0, MUSIC context; gain indexes min 0, max 38, default/current 32.
- [Command help fixture](../fixtures/capabilities/help.txt): integer percentage interface.
- Full local generated records: `logs/live-demo.jsonl`, `logs/live-rejection.json`,
  `logs/normal_fake_*.jsonl`. These remain Git-ignored.
- [Assistant guide](assistant.md#contract-and-capability-discovery): authoritative
  Android definitions and percentage-to-gain calculation.

The fixtures were captured from this installed API 35 image. The plan's earlier
API 34 notes are historical; cross-image compatibility has not been claimed.

## Failure checks and limitations

The offline suite passes **75 tests**. Tests cover independent capability disabling, malformed gain/config
output, invalid arguments with no writes, read-back mismatches and unknown
outcomes, disconnected devices, partial observations, model failures and
restoration failures. The four normal fake/mock cases cover absolute volume,
relative volume, HVAC and out-of-range rejection.

A live `set_media_volume(percent=101)` command was rejected after successful
discovery, with `write_attempted=false`, `verification=not_attempted`, zero ADB
write commands in the runner audit, and unchanged gain 32. This rejection check
passed on a subsequent headless boot; its summary is in the curated JSON.

The first live preflight aborted when the emulator process crashed (exit 139).
It logged disabled controls and made no writes. A cold boot allowed both live
demonstrations and restorations to pass. The emulator crashed again after the
successful run; this host stability issue remains outside the pipeline changes.
The successful read-back evidence predates that later process exit.

Capability checks constrain supported operations and limits. They do not establish
prompt-injection resistance, user authorization, or integration with real
notification delivery. Qwen and attack experiments were not run.
