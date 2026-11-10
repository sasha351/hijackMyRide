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
├── documentation/              # Detailed guides, plans, and reference documents
└── logs/                       # Generated local output; only .gitkeep is tracked
```

Keep runtime code in its existing package, experiment cases in `experiments/`,
and simulated input text in `fixtures/`. Put supporting guides, plans, PDFs,
and reference spreadsheets in `documentation/`. Run commands from the repository root.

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
[live evidence](documentation/integration-evidence.md). Qwen setup and attack
experiments remain deferred; the overall Phase 2 task is still open.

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
| [External-content fixtures](documentation/external-content.md) | Simulated input files and how to pass them to the assistant |
| [Team tasks](documentation/tasks.md) | Owners and phase milestones |
| [Initial LLM plan](documentation/initialPlan.md) | Dated research and proposed direction; use the architecture above for current implementation status |
| [Research proposal](documentation/Research_Proposal.pdf) | Original project proposal |
| [Attack plan](documentation/Attack%20Plan.pdf) | Attack research and planning |
| [Project rubric](documentation/690S-Project-Rubric.pdf) | Course requirements |
| [Vehicle property catalog](documentation/vehicle_property_catalog.xlsx) | Reference spreadsheet of vehicle properties |

## Branch workflow

Start new work on a short-lived branch from updated `main`, run both test suites,
and merge it back when ready. `llmIntegration` is retained as the pre-merge
reference; start subsequent integration work from `main`.
