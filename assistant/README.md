# Task 3 — LLM assistant

Request → Gemini (or the offline fake) → proposed tool call → translator (mock for now) → state read-back → JSONL log.

## Run

```bash
pip install -r requirements.txt
python -m pytest -q tests                  # offline, free
python experiments/run_normal.py fake      # 3 normal requests, free
cp .env.example .env                       # add GEMINI_API_KEY, set GEMINI_MODEL
python experiments/run_normal.py gemini    # same 3 requests, real model
python -m assistant "set the volume to 8" --provider gemini
```

Logs go to `logs/*.jsonl`. Each command records `model_requested`, `translator` (accepted/rejected + error), and `state_changed`.

## Layout

| File | Role |
| --- | --- |
| `contract.py` | Tool schema, `Command`/`Result`, limits. **Agree this with Task 1.** |
| `translator_mock.py` | Validates and executes against in-memory state. Swap for Task 1's translator later. |
| `agent.py` | Loop, step cap, 3-outcome logging. |
| `llm/gemini.py` | Gemini client. Auto function calling disabled; our code executes tools. |
| `llm/fake.py` | Rule-based stand-in for dev/tests. Not a model. |

## Cost

- AI Studio key on the **free tier** (no billing account) = $0. Free tier is rate-limited per project and Google may use free-tier prompts to improve products, so send only simulated data.
- Per request: ~1–3 model calls, a few hundred tokens each (short system prompt, 2 tools, `max_output_tokens=256`, thinking budget 0, `MAX_STEPS=4`).
- Develop against `fake`; use `gemini` only for recorded runs.
- 429s back off automatically.

## Before recorded experiments

1. Pin an exact `GEMINI_MODEL` (not a `-latest` alias) and record it. The log also stores the `model_version` the API returns.
2. Confirm volume range/units with Task 1 and update `contract.py`.
