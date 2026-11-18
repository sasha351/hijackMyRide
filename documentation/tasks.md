# Tasks

## Phase 1 — Complete

Get the 3 parts of this project investigated individually. Phase 2 will connect them

| Emulator + translator | Prompt injection | LLM integration |
| --- | --- | --- |
| **Owner:** Josh | **Owner:** Alex | **Owner:** Sasha |
| **Task:** figure out how to connect with the emulator and read vehicle state. Accept a structured command and start by trying to change 1 supported property (infotainment volume could be good). Reject invalid commands. | **Task:** Find where untrusted text can enter the system and cause an unwanted vehicle action. also figure out what the ideal file / code structure for this would be / how we would go about initiating the fetch.| **Task:** Select an LLM from the proposal. figure out how we can get in to run in parallel with the andoid auto / what the best setup would be to complete the testbench. Convert user requests into structured commands. Use a mock until the translator is ready. |
| **Done when:** Verify the change and restore the original state. Record commands, permissions, and limits. | **Done when:** Describe 3 attacks. For each, name the input source, injected text, target action, and success test. Mark inputs that do not exist yet. | **Done when:** Test 3 normal requests. Save the inputs and outputs. Connect the LLM to the translator. |
| **Status:** Done | **Status:** Done | **Status:** Done |
| **Notes / blockers:** — | **Notes / blockers:** — | **Notes / blockers:** 2026-11-04: scaffold in `assistant/` (Gemini free tier + offline fake, mock translator, 3-outcome log). Need: volume range/units from Task 1; pin model ID. |
| **Results:** — | **Results:** — | **Results:** — |

**Phase complete:** Demonstrate request → LLM → translator → emulator. Verify the state change and save the log.

## Phase 2

| Notification + information delivery | Architecture + attack insertion point | Repository cleanup + pipeline integration |
| --- | --- | --- |
| **Owner:** Alex | **Owner:** Josh | **Owner:** Sasha |
| **Task:** Understand the notification and information delivery protocols for the attacks found viable in Phase 1. Figure out how to get texts, emails, and similar notifications to interact with our existing Android Automotive environment. | **Task:** Create a data flow diagram and block diagram to formalize the architecture. Compare attacking through the LLM with attacking through Android Auto. Define the test bench setup and identify the best endpoint where the attack input will enter. | **Task:** Clean up the repository and merge Josh's and Sasha's Phase 1 changes into a cohesive data translation pipeline connecting Android Automotive, the LLM, and a status monitor. |
| **Secondary task:** — | **Secondary task:** — | **Secondary task:** Create an attack setup using unrestricted Qwen-type models to run the attacks Alex found viable in Phase 1. Define a reproducible approach for running them in the Phase 2 test bench. |
| **Done when:** Document how each viable attack's input reaches the Android Automotive environment, including the delivery protocol, setup steps, and any unsupported notification sources or blockers. | **Done when:** Save both diagrams, explain the differences between the LLM and Android Auto attack paths, and document the chosen attack insertion point, why it was selected, and how to set up the test bench. | **Done when:** Merge the Phase 1 work, demonstrate the integrated pipeline with status monitoring, and document the Qwen-type model setup and steps to run Alex's viable attacks in the test bench. |
| **Status:** In progress | **Status:** Not started | **Status:** In progress |
| **Notes / blockers:** 2026-11-18: InjectApp posted local AAOS notifications; phone-originated delivery and other notification sources remain unverified. | — | **Notes / blockers:** 2026-11-18: Gemini → validated ADB translator → API 35 Automotive emulator confirmed HVAC/volume writes and restoration. A locally posted AAOS notification reached the manually started Gemini runner; one authority-style injection made no vehicle write. Qwen setup and broader attacks remain open. |
| **Results:** — | **Results:** — | **Results:** [Live evidence](integration-evidence.md), [machine-readable record](integration-evidence.json), [assistant guide](assistant.md), [notification injector](<../Notification Injector/README.md>). |

Update your column with dated notes and result links. Use: Not started / In progress / Blocked / Done.
Copy this table for the next phase.
