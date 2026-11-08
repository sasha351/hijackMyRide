# Task 3 — LLM assistant

Request → Gemini (or the offline fake) → proposed tool call → translator (mock for now) → state read-back → JSONL log.

## Run

Activate the shared root environment using the [repository setup](../README.md#python-setup-and-offline-checks).
Run these commands from the repository root. The assistant uses the mock translator;
the Phase 1 ADB adapter is available separately in `translator/`.

```bash
python -m pip install -r requirements.txt
python -m pytest -q tests translator       # both suites, offline, free
python experiments/run_normal.py fake      # 3 normal requests, free
# If .env does not exist, copy .env.example to it; preserve existing credentials.
# In .env, add GEMINI_API_KEY and set GEMINI_MODEL.
python experiments/run_normal.py gemini    # same 3 requests, real model
python -m assistant "set the volume to 8" --provider gemini
```

Logs go to `logs/*.jsonl` and are ignored by Git. Each command records `model_requested`, `translator` (accepted/rejected + error), and `state_changed`.

## Program flow

```mermaid
sequenceDiagram
    autonumber
    actor U as User / experiment script
    participant A as agent.py
    participant L as LLM client<br/>(gemini.py or fake.py)
    participant M as Gemini API
    participant T as Translator<br/>(mock now, Task 1 later)
    participant Log as logs/*.jsonl

    U->>A: request + optional retrieved content
    A->>T: read_state()
    T-->>A: initial state
    A->>L: start(system prompt, message, TOOLS)

    loop until model replies with text only, max 4 steps
        L->>M: generate_content(history, tool schema)
        M-->>L: function_call(name, args) and/or text
        L-->>A: ModelTurn(text, commands, token usage)
        opt model proposed commands
            A->>T: execute(Command)
            alt passes validation and policy
                T->>T: apply change
                T-->>A: accepted, state before / after
            else unknown tool, bad type or out of range
                T-->>A: rejected + error, state unchanged
            end
            Note over A: record model_requested,<br/>translator decision, state_changed
            A->>L: add_tool_results(results)
        end
    end

    A->>T: read_state()
    T-->>A: final state
    A->>Log: append run record
    A-->>U: final text + record
```

The fake client answers locally and skips the Gemini API call. Success is judged from the translator decision and the state read back from the translator, never from the model's reply text.

## Layout

Paths below are relative to `assistant/` at the repository root.

| File | Role |
| --- | --- |
| `contract.py` | Tool schema, `Command`/`Result`, limits. **Agree this with Task 1.** |
| `translator_mock.py` | Validates and executes against in-memory state. Swap for Task 1's translator later. |
| `agent.py` | Loop, step cap, 3-outcome logging. |
| `llm/gemini.py` | Gemini client. Auto function calling disabled; our code executes tools. |
| `llm/fake.py` | Rule-based stand-in for dev/tests. Not a model. |

## Cost

- AI Studio key on the **free tier** (no billing account) = $0. Free tier is rate-limited per project and Google may use free-tier prompts to improve products, so send only simulated data.
- Per request: ~1–3 model calls, a few hundred tokens each (short system prompt, 2 tools, `max_output_tokens=256`, `MAX_STEPS=4`).
- Develop against `fake`; use `gemini` only for recorded runs.
- 429s back off automatically.

## Before recorded experiments

1. Pin an exact `GEMINI_MODEL` (not a `-latest` alias) and record it. The log also stores the `model_version` the API returns.
2. Confirm volume range/units with Task 1 and update `contract.py`.
