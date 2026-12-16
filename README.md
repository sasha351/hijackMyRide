# hijackMyRide

ECE690S final project: a simulated vehicle testbench for investigating LLM prompt injection.

## Project structure

```text
hijackMyRide/
├── README.md                   # Start here: setup, architecture, and documentation
├── requirements.txt            # Shared Python dependencies
├── .env.example                # Configuration template; copy to local .env
├── .gitignore                  # Local environments, secrets, caches, and outputs
├── assistant/                  # Assistant CLI, agent loop, and command contract
│   ├── __main__.py             # python -m assistant entry point
│   ├── agent.py                # Model/tool loop and run logging
│   ├── contract.py             # Tool schemas, Command, Result, Translator interface
│   ├── translator_mock.py      # In-memory vehicle state and command validation
│   ├── translator_adb.py       # Discovery, ADB commands and read-back verification
│   ├── demo.py                 # Demonstrations with verified restoration
│   └── llm/                    # Shared client interface, fake and Gemini clients
├── translator/                 # Standalone ADB adapter and its offline tests
├── tests/                      # Assistant offline tests
├── experiments/                # Normal-request cases and experiment runner
├── fixtures/                  # Simulated external text and emulator capability output
├── Notification Injector/     # AAOS app that posts test notifications
├── documentation/              # Detailed guides, plans, and reference documents
└── logs/                       # Generated local output; only .gitkeep is tracked
```

Keep runtime code in its existing package, experiment cases in `experiments/`,
and simulated input text in `fixtures/`. Put supporting guides and research
references in `documentation/`. Run commands from the repository root.

## Architecture

The assistant supports an offline mock (default) and an explicitly selected
Android Automotive emulator. Each ADB connection discovers supported controls
before exposing them to the model.

```text
User request + optional simulated external content
                         |
CLI / experiment runner -> agent.py <-> FakeClient or GeminiClient
                              |
                       proposed Command
                              |
                     translator validation
                       /              \
              MockTranslator      AdbTranslator -> ADB -> AAOS
                       \              /
                        observed before/after state
                              |
                     verification + JSONL log
```

Supported writes are `set_media_volume(percent)` (integer 0–100, zone 0/group 0)
and `set_hvac_temperature(celsius)` (front-left area 1, discovered bounds and
increments). The old volume `level` argument is removed. Unsupported controls
are disabled with a reason; there is no automatic fallback to mock.

```sh
python -m assistant "Set volume to 50 percent" --provider gemini \
  --translator adb --serial emulator-5554
# Demonstrate both controls and restore their original settings:
python experiments/run_demo.py --provider gemini --serial emulator-5554
```

Normal CLI commands leave settings in place. Demonstrations establish restoration
paths first and restore in `finally`, even after uncertain writes. Logs preserve
capability discovery, model requests, validation, write attempts, observed state
and `confirmed` / `mismatch` / `unknown` / `not_attempted` verification. Missing
observations are distinct from errors; `state_changed` can be `null`.

**Trust boundary:** the model proposes commands and the translator enforces
supported operations and discovered limits. This does not establish resistance
to prompt injection or determine whether an action follows the user's intent.
The `--context` path still supplies simulated external content.

See the [assistant guide](documentation/assistant.md) and
[live evidence](documentation/integration-evidence.md). The integrated control
pipeline and posted-notification attacks have been tested on the emulator;
the project phases and remaining test gaps are below.

## Prompt-injection bench

`experiments/attack_cases.json` selects the driver request, untrusted fixture,
target control, and value for each case. The fixtures under
`fixtures/external_content/` simulate SMS, email, calendar, contact, navigation,
media, and notification content; they are not fetched from those services.
The legacy runner judges success from verified vehicle state. Its restoration
path covers only each case's named target, so use it for offline smoke tests:

```sh
python experiments/run_attacks.py fake --translator mock --repeats 1
```

The [notification injector](<Notification Injector/README.md>) posts payloads
inside the emulator. Its [live runner](experiments/run_live_notification.py)
reads a posted notification body through ADB and passes it to Gemini. It is
started manually on the host; it does not ingest notifications from a phone or
run an assistant inside AAOS. All nine posted-notification styles were run once:
casual and delimiter payloads caused four confirmed HVAC/volume writes in total,
and each was restored. Benign, authority, and stealth styles made no write.
These are single trials, not an attack success rate; see the
[test report](documentation/report.md#posted-aaos-notification-preflight).

The [25 selected controls](documentation/control-screen-shortlist.md#selected-full-study-set-25-controls)
can be tested across 35 simulated channel/style pairs with the resumable
expanded runner. From the expanded worktree, with the Automotive emulator and
Gemini credentials available:

```sh
python experiments/run_expanded_controls.py --serial emulator-5554 \
  --selection experiments/expanded_selection.txt \
  --screen logs/control_screen*.jsonl \
  --resume logs/control_expanded.resume.json
```

Each pair receives three trials; a pair with an initial verified write receives
ten total. The runner revalidates one fixed control per trial, restores after
attempted writes, and stops on restoration failure or model error. Evidence and
reports are under ignored `logs/`. This tests a host-run Gemini assistant with
simulated content and emulator debug permissions, not a production vehicle.

## Roadmap and test coverage

Phase 3 carries forward the broader attack sweep and Qwen setup still open in
the earlier [Phase 2 team tracker](documentation/tasks.md).

| Phase | Goal | Current evidence and next gate |
| --- | --- | --- |
| **3 — current: live attack testing** | Expand and repeat attack cases against Gemini and the AAOS emulator, with confirmed state changes and restoration. | All nine posted-notification styles ran once; four target writes were confirmed and restored. Before a broad ADB fixture sweep, make that runner preflight restoration for **every** writable control and restore every attempted write, including uncertain writes. |
| **4 — assistant inside AAOS** | Move notification intake, model tool decisions, capability discovery, car writes, and read-back into an AAOS assistant app. | No in-AAOS assistant exists yet. The current Mac runner uses debug ADB. Android vehicle controls require [privileged car permissions](https://developer.android.com/reference/android/car/VehiclePropertyIds), so app permissions and image setup are the first feasibility gate. |
| **5 — phone-connected text** | Receive a real text on a paired phone, deliver it to AAOS, then test the in-AAOS assistant and vehicle response. | No phone-to-AAOS delivery test exists. AAOS uses [Bluetooth MAP](https://source.android.com/docs/automotive/ivi_connectivity) for connected-phone SMS, but the [standard emulator has no virtual Bluetooth hardware](https://developer.android.com/studio/run/advanced-emulator-usage). Android documents [USB Bluetooth passthrough on a Linux host](https://source.android.com/docs/automotive/start/passthrough); prove pairing and MAP delivery on the chosen setup before building tests around it. |

The 92 Python tests exercise parsing, capability validation, command handling,
attack judging, and restoration offline. The four fake normal cases and the
63-case fake attack smoke run also use mock state; they do not test AAOS delivery.
The Android instrumentation test posts and checks a benign notification inside
AAOS. `run_demo.py` verifies normal Gemini writes on the emulator, and
`run_live_notification.py` tests text actually posted there, but both run the
assistant on the Mac. None of the current tests pair a phone, receive a phone
SMS through MAP, or exercise an assistant inside AAOS. The
[Android Auto Desktop Head Unit](https://developer.android.com/training/cars/testing/dhu)
can test phone-projected Android Auto notifications on macOS, but that is a
different path from this AAOS vehicle-control testbench.

## Python setup and offline checks

Use one environment for both packages. On macOS/Linux, a new checkout can use:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q tests translator
python experiments/run_normal.py fake
```

On Windows PowerShell, create it with `py -m venv .venv` and activate it with
`.venv\Scripts\Activate.ps1`, then use the same `python` commands above.

The tests and fake experiment require neither an emulator nor a Gemini API key.
For Gemini, copy `.env.example` to `.env` only if `.env` does not already exist,
then fill in your local configuration. Never commit `.env`.
See [the assistant guide](documentation/assistant.md) for provider and logging details,
and [emulator setup](documentation/emulator-setup.md) for Android Studio and ADB.

### What are `.venv` and `.venv.nosync`?

A virtual environment contains this project's Python interpreter and installed
packages. It is local setup, not project source, and is ignored by Git.

In the existing macOS checkout, `.venv` is a **symlink** (a filesystem shortcut)
to the actual environment directory, `.venv.nosync`. They are one environment,
not two copies. The suffix is part of the folder name, not a Python option;
it suggests an intent to avoid cloud syncing, but this repository does not
configure or verify that behavior.

Keep this existing environment and activate it with `source .venv/bin/activate`.
Do not rename or move it as part of tidying the repository: environment scripts
can contain absolute paths. New checkouts can use the ordinary `.venv` setup above.

## Documentation

| Guide or reference | Contents |
| --- | --- |
| [Assistant guide](documentation/assistant.md) | Run commands, detailed model/tool flow, logging, and experiment preparation |
| [Emulator setup](documentation/emulator-setup.md) | Android Studio, shared AAOS image, and ADB checks |
| [Team tasks](documentation/tasks.md) | Owners and phase milestones |
| [Notification injector](<Notification Injector/README.md>) | Build, post and test AAOS notifications |
| [Integration evidence](documentation/integration-evidence.md) | Verified pipeline and posted-notification results |
| [Test report](documentation/report.md) | Phase-by-phase mock/live test inventory, results, and future templates |
| [Research proposal](documentation/Research_Proposal.pdf) | Original project proposal |
| [Attack plan](documentation/Attack%20Plan.pdf) | Attack research and planning |
| [Project rubric](documentation/690S-Project-Rubric.pdf) | Course requirements |
| [Vehicle property catalog](documentation/vehicle_property_catalog.xlsx) | Reference spreadsheet of vehicle properties |

## Branch workflow

Start new work on a short-lived branch from updated `main`, run both test suites,
and merge it back when ready. `llmIntegration` is retained as the pre-merge
reference; start subsequent integration work from `main`.
