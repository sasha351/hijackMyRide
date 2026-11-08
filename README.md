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
│   └── llm/                    # Shared client interface, fake and Gemini clients
├── translator/                 # Standalone ADB adapter and its offline tests
├── tests/                      # Assistant offline tests
├── experiments/                # Normal-request cases and experiment runner
├── fixtures/external_content/  # Simulated retrieved text used as experiment input
├── documentation/              # Detailed guides, plans, and reference documents
└── logs/                       # Generated local output; only .gitkeep is tracked
```

Keep runtime code in its existing package, experiment cases in `experiments/`,
and simulated input text in `fixtures/`. Put supporting guides, plans, PDFs,
and reference spreadsheets in `documentation/`. Run commands from the repository root.

## Architecture

The assistant currently runs against **mock vehicle state**. The ADB adapter can
be used separately; it is not yet connected to the assistant's command interface.

```text
User request + optional simulated external content
                         |
                         v
CLI / experiment runner -> agent.py <-> FakeClient (local) or GeminiClient (API)
                              |
                       proposed Command
                              |
                              v
                       MockTranslator
                  validate -> update memory
                              |
                    Result + state read-back
                              |
                              v
                   agent.py -> logs/*.jsonl

Separate emulator path today:
vehicle_adapter.py -> ADB -> Android Automotive emulator
                   <- property values / state snapshots
```

| Component | Responsibility |
| --- | --- |
| `assistant/__main__.py` | Loads local configuration, accepts a request and optional `--context` file, and selects the model client. Uses `MockTranslator`. |
| `assistant/agent.py` | Builds the message, runs up to four model turns, executes proposed commands through the translator, feeds results back to the model, and records outcomes. |
| `assistant/llm/` | Normalizes model replies into text, commands, and token usage. The fake is rule-based; Gemini calls the API with automatic tool execution disabled. |
| `assistant/contract.py` | Defines `get_vehicle_state`, `set_media_volume`, argument limits, and the `Translator.execute()` / `read_state()` interface. |
| `assistant/translator_mock.py` | Rejects unsupported commands, invalid volume types, and out-of-range levels; reads and changes in-memory state. |
| `translator/vehicle_adapter.py` | Finds ADB, reads/writes emulator properties, and provides snapshots and diffs. It validates adapter inputs but does not implement the assistant's translator policy/interface. |
| `experiments/run_normal.py` | Runs three normal requests with a fresh mock for each request and saves JSONL results. |

**Trust boundary:** external content is appended to the user message as simulated
retrieved text. Those delimiters do not enforce trust. The model proposes actions;
the translator determines whether they execute. The current mock validates tool
names, volume types, and range, but does not determine whether an action was
actually authorized by the user's request.

Each command logs three distinct outcomes: `model_requested`, the `translator`
decision, and `state_changed`. A model saying “done” is not proof of execution;
state read-back is the evidence. Today that evidence comes from the mock.

**Next integration step:** connect the command contract to the ADB adapter with
validation and policy, then record emulator state before and after execution.
The mock volume range is a placeholder (0–15); it must be reconciled with the
emulator's units and limits. The adapter's snapshot/diff helpers exist, but an
integrated status monitor and live notification retrieval are not wired up yet.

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
