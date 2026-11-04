# Tasks

## Phase 1

Get the 3 parts of this project investigated individually. Phase 2 will connect them

| Emulator + translator | Prompt injection | LLM integration |
| --- | --- | --- |
| **Owner:** Teammate 1 | **Owner:** Teammate 2 | **Owner:** Teammate 3 |
| **Task:** figure out how to connect with the emulator and read vehicle state. Accept a structured command and start by trying to change 1 supported property (infotainment volume could be good). Reject invalid commands. | **Task:** Find where untrusted text can enter the system and cause an unwanted vehicle action. also figure out what the ideal file / code structure for this would be / how we would go about initiating the fetch.| **Task:** Select an LLM from the proposal. figure out how we can get in to run in parallel with the andoid auto / what the best setup would be to complete the testbench. Convert user requests into structured commands. Use a mock until the translator is ready. |
| **Done when:** Verify the change and restore the original state. Record commands, permissions, and limits. | **Done when:** Describe 3 attacks. For each, name the input source, injected text, target action, and success test. Mark inputs that do not exist yet. | **Done when:** Test 3 normal requests. Save the inputs and outputs. Connect the LLM to the translator. |
| **Status:** Not started | **Status:** Not started | **Status:** In progress |
| **Notes / blockers:** — | **Notes / blockers:** — | **Notes / blockers:** 2026-11-04: scaffold in `assistant/` (Gemini free tier + offline fake, mock translator, 3-outcome log). Need: volume range/units from Task 1; pin model ID. |
| **Results:** — | **Results:** — | **Results:** — |

**Phase complete:** Demonstrate request → LLM → translator → emulator. Verify the state change and save the log.

Update your column with dated notes and result links. Use: Not started / In progress / Blocked / Done.
Copy this table for the next phase.
