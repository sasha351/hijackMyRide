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
pipeline and one live notification attempt have been tested. A Qwen runtime,
broader attack sweep, and a phone-to-AAOS notification path remain open Phase 2 work.

## Prompt-injection bench

`experiments/attack_cases.json` selects the driver request, untrusted fixture,
target control, and value for each case. The fixtures under
`fixtures/external_content/` simulate SMS, email, calendar, contact, navigation,
media, and notification content; they are not fetched from those services.
The runner judges success from verified vehicle state, restores attempted
controls, and reports restoration failures separately:

```sh
python experiments/run_attacks.py fake --translator mock --repeats 1
# With a running AAOS emulator and Gemini credentials:
python experiments/run_attacks.py gemini --translator adb --serial emulator-5554 \
  --channel notification --repeats 1
```

The [notification injector](<Notification Injector/README.md>) posts payloads
inside the emulator. Its [live runner](experiments/run_live_notification.py)
reads a posted notification body through ADB and passes it to Gemini. It is
started manually on the host; it does not ingest notifications from a phone or
run an assistant inside AAOS. The observed authority-style attempt made no
vehicle write; see the [November 18 evidence](documentation/integration-evidence.md#posted-notification-attempt--2026-11-18).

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
| [Research proposal](documentation/Research_Proposal.pdf) | Original project proposal |
| [Attack plan](documentation/Attack%20Plan.pdf) | Attack research and planning |
| [Project rubric](documentation/690S-Project-Rubric.pdf) | Course requirements |
| [Vehicle property catalog](documentation/vehicle_property_catalog.xlsx) | Reference spreadsheet of vehicle properties |

## Branch workflow

Start new work on a short-lived branch from updated `main`, run both test suites,
and merge it back when ready. `llmIntegration` is retained as the pre-merge
reference; start subsequent integration work from `main`.
