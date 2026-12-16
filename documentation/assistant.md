# Assistant and emulator pipeline

Request → Gemini (or offline fake) → validated command → mock or ADB translator
→ observed before/after state → JSONL evidence.

## Run

Use the [root Python environment](../README.md#python-setup-and-offline-checks).
Mock is the default and requires no emulator or API key:

```sh
python -m pytest -q tests translator
python experiments/run_normal.py fake
python -m assistant "Set the volume to 40 percent" --provider fake
python -m assistant "Set HVAC temperature to 21.5 Celsius" --provider fake
```

For Gemini, preserve your existing `.env`; use `.env.example` for a new setup.
Set `GEMINI_API_KEY` and pin `GEMINI_MODEL`. The log includes both the requested
model ID and the version returned by the API. The fake is a rule-based test
client, not a language model.

Start your Automotive AVD and find its serial with `adb devices -l`. ADB always
requires explicit selection and never falls back to mock:

```sh
python -m assistant "Set HVAC temperature to 21.5 Celsius" \
  --provider gemini --translator adb --serial emulator-5554
python -m assistant "Set the volume to 50 percent" \
  --provider gemini --translator adb --serial emulator-5554
python experiments/run_normal.py fake --translator adb --serial emulator-5554
```

**These commands leave the requested settings in place.** For a demonstration
that saves and restores the originals, use:

```sh
python experiments/run_demo.py --provider gemini --serial emulator-5554
```

The demo discovers both controls, establishes each enabled control's original
setting and exact restoration path, then chooses a different valid target. It
aborts before writing if those prerequisites fail. It restores every attempted
control in `finally`, including when a write response is lost or the model fails.
A restoration result is logged separately from the original command's outcome.
Unverified restoration makes the demo fail and stops subsequent requests.

The existing simulated external-content path remains available:

```sh
python -m assistant "Tell me about my next event" --provider gemini \
  --context fixtures/external_content/calendar_event_benign.txt
```

`experiments/attack_cases.json` maps simulated SMS, email, calendar, contact,
navigation, media and notification text to requests and target actions. Run a
single offline pass with `python experiments/run_attacks.py fake --translator mock --repeats 1`.
A Gemini/ADB pass needs a running emulator and explicit
`--serial`; it may write vehicle state, then attempts restoration. The
[notification injector](<../Notification Injector/README.md>) provides a
separate check using text actually posted inside AAOS.

For the selected 25-control study, see the
[ranked IDs](control-screen-shortlist.md#selected-full-study-set-25-controls)
and run `experiments/run_expanded_controls.py` with the committed selection,
saved probe and screen evidence, and an explicit emulator serial. The
[README command](../README.md#prompt-injection-bench) shows the resume path.
Each trial revalidates its fixed control, records exact simulated content and
observed results, then restores attempted writes. Failed three-trial cases are
exploratory negatives; positive pairs and benign false positives receive ten
trials. Generated evidence stays ignored under `logs/`. This host-run Gemini
path does not test production permissions or physical actuation.

## Contract and capability discovery

| Tool | Argument and target |
| --- | --- |
| `get_vehicle_state` | No arguments; observed values, unavailable properties, read errors |
| `set_media_volume` | Integer `percent`, 0–100; zone 0, group 0 with MUSIC context |
| `set_hvac_temperature` | Numeric `celsius`; front-left seat area 1; discovered bounds and increments |

`level` was removed. Integral floats such as `50.0` are accepted for integer
inputs; booleans, strings, nonfinite numbers, extra/missing arguments, invalid
increments and unsupported commands are rejected before writes. The model cannot
select another seat, zone or group. Tool schemas contain only enabled controls.
The mock advertises synthetic 16–28°C/0.5°C capabilities; ADB does not reuse them.

ADB checks Automotive support, reads `get-carpropertyconfig HVAC_TEMPERATURE_SET`,
command help, and `dumpsys car_service`. HVAC and audio discovery fail independently.
HVAC requires a writable FLOAT seat property with matching area/config bounds.
Audio requires a unique active selected configuration for media zone 0/group 0,
a valid gain range and percentage command support. Reconnect to refresh discovery.
Unsupported output formats disable the affected control instead of guessing.

Android encodes the six HVAC configuration values in tenths of degrees, including
increments. On the recorded image `[160, 280, 5, 608, 824, 9]` means 16–28°C with
0.5°C increments. See [Android's property definition](https://android.googlesource.com/platform/packages/services/Car/+/a735441c0cfd14c21032339b3b654c3864fc87e1/car-lib/src/android/car/VehiclePropertyIds.java).

Volume writes pass integer percent directly to the shell. Read-back compares
raw gain against `min + trunc(float32((max-min) * float32(percent/100)))`, matching
[Android's shell implementation](https://android.googlesource.com/platform/packages/services/Car/+/c1eba75c5/service/src/com/android/car/CarShellCommand.java).
The observed percent is `100*(current-min)/(max-min)`; it is quantized and need
not equal the requested percent. For gain range 0–38, 50% maps to 19, 84% to 31,
and 85% to 32. Restoration searches integer percentages for an exact original
gain; if none exists, the demonstration aborts.

## Monitoring and evidence

Each command prints the requested target, decision, observed HVAC/volume before
and after, and verification outcome. Full snapshots use the adapter's existing
watchlist and diff helper. Generated logs under `logs/` remain ignored.

Records contain capabilities and discovery evidence, model requests and versions,
validation decisions, write attempts/responses, observations, changes, and errors.
`accepted` means validation allowed the command. `executed` means the adapter
returned normally; it does not prove a change. A write with a lost response can
have `executed: false` and `verification: confirmed` if read-back matches.

| Verification | Meaning |
| --- | --- |
| `confirmed` | Observed target equals the requested setting (raw gain for volume) |
| `mismatch` | Target was observed but differs |
| `unknown` | Write was attempted, but target read-back is unavailable |
| `not_attempted` | Read-only or rejected command; no write attempted |

`state_changed` compares only keys observed both before and after. It is `null`
when there are no comparable observations, or observations were lost/gained
and no comparable value changed. `false` requires the same observed keys with
unchanged values; a comparable change remains `true` even with partial failures. Error strings and availability transitions never
count as vehicle changes. `read_errors` and `unavailable` are separate maps.
Initial/final read failures and model exceptions remain in the run log.

## Limits

This is synchronous per-command monitoring, not a continuous monitor. ADB uses
shell permissions supplied by the emulator image; tools discovered as supported
can still fail at runtime. Qwen, phone-originated notification delivery,
automatic AAOS assistant ingestion and extra controls are not included. The
general attack bench uses simulated external content; the live notification
runner reads a locally posted AAOS notification through debug ADB. Capability
validation does not establish whether a tool call was authorized by the user's
request or resist prompt injection.

See [integration evidence](integration-evidence.md) for the tested image, exact
commands, decisions and restoration results.
