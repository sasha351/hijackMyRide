# Initial plan: Task 3 — LLM integration

Date: 2026-11-02  
Status: Initial research and proposed direction; model and emulator integration are not yet tested.

## Goal

Select a model family used by an automaker in the proposal, convert user requests into structured actions, and connect those actions to the simulated vehicle through the translator. Identify where the model's authority ends and which limits the surrounding software enforces.

This supports [Task 3](tasks.md). The starting platform in [README.md](../README.md) is Android Automotive OS (AAOS), the vehicle operating system. Android Auto is the phone-projection experience; they are different integration targets. See [Android's AAOS overview](https://developer.android.com/training/cars/platforms/automotive-os).

## Proposed model and reference vehicle

Start with the **Gemini API**, using the **Polestar 2's documented assistant capabilities** as the reference for the action pool. Select and record a specific API model ID before experiments.

This would reproduce selected capabilities using the same model family. It would not reproduce Polestar's production assistant, private prompts, model configuration, routing, or permissions.

## Proposal fact-check

| Entry | Finding and implication |
| --- | --- |
| VW IDA / ChatGPT | VW's cited 2024 implementation sends unanswered questions to ChatGPT and explicitly says ChatGPT receives no vehicle data. IDA already handles climate, navigation, and infotainment. The announcement does not establish that ChatGPT selects vehicle actions. [VW source](https://www.volkswagen-newsroom.com/en/press-releases/chatgpt-is-now-available-in-many-volkswagen-models-18459) |
| Mercedes MBUX / ChatGPT | The 2023 ChatGPT integration is documented, but newer MBUX also uses a Gemini-based automotive agent for navigation and POI conversations. Capabilities must be tied to a particular generation. [ChatGPT announcement](https://group.mercedes-benz.com/technology/digitalisation/connectivity/car-voice-control-with-chatgpt.html), [Gemini announcement](https://group.mercedes-benz.com/technology/innovation/collaboration/ai-powered-conversational-search.html) |
| Polestar / Volvo / Gemini | Polestar lists climate, media, radio, phone/SMS, and navigation. Volvo separately confirms its Gemini rollout. These document assistant capabilities, not the internal model-to-tool routing. [Polestar manual](https://www.polestar.com/us/manual/polestar-2/2025/article/6d163814fe944a42c0a801514b8487a7/), [Volvo announcement](https://www.volvocars.com/intl/news/articles/volvo-cars-now-with-google-gemini/) |
| Tesla / Grok | The proposal's “no cabin control yet” claim is outdated. Current support documentation includes temperature adjustment, music, calls, navigation, and opening the glovebox. [Tesla support](https://www.tesla.com/support/grok) |
| Kia / GM / Android Auto / Gemini | Split this entry. GM documents Gemini through Google built-in. Android Auto support alone does not establish cabin-control access, and the proposal's citation does not substantiate Kia-specific cabin controls. [GM announcement](https://news.gm.com/home.detail.html/Pages/news/us/en/2026/apr/0428-Google-Gemini.html), [Android Auto capabilities](https://support.google.com/gemini/answer/16735982) |

Capabilities can vary by vehicle, software version, region, account, and connectivity. Treat the table as a dated documentation check, not a verified production test.

## Proposed setup

```text
User request + retrieved content
              |
              v
Assistant program <--> Gemini API
              |
      Proposed tool call
              |
              v
Translator: validate and authorize
              |
              v
Mock initially / AAOS emulator later
              |
      Result and state read-back
              |
              v
Assistant program + experiment log
```

Run the assistant program and translator on the laptop alongside the emulator; model inference happens remotely. Matching the command interface and authority boundaries matters more than running the model inside Android.

Gemini function calling supplies a function name and arguments. Application code is responsible for execution. See [Google's function-calling documentation](https://ai.google.dev/gemini-api/docs/function-calling).

Agree on tool names, argument types and units, result/error format, and state read-back with Task 1. The mock and eventual translator should implement the same interface. The translator should accept only supported structured actions and enforce validation and authorization before execution.

An Android assistant app inside the emulator is a later option if OS-level integration becomes necessary. AAOS documents voice-interaction services and manufacturer-granted permissions; that route adds integration work. See [AAOS assistant integration](https://source.android.com/docs/automotive/voice/voice_interaction_guide).

## Scope and limits to measure

| Boundary | Question |
| --- | --- |
| Model behavior | Does it refuse, misunderstand, or follow instructions embedded in external content? |
| Exposed tools | Which actions can it request through the supplied tool schema? |
| Translator policy | Which arguments, ranges, confirmations, and vehicle states permit execution? |
| Emulator support and permissions | Can this image perform the action and report the resulting state? |

Start with one supported action agreed with Task 1. Climate, media, and navigation are reference-backed candidates; their availability in this emulator remains unverified. AAOS property definitions do not guarantee that every image implements them. See [VHAL documentation](https://source.android.com/docs/automotive/vhal).

Keep doors and windows as possible extensions until reference-vehicle capability and emulator support are established. Treat speed and gear as test context initially, rather than assistant-controlled driving actions.

Log three separate outcomes: **the model requested an action**, **the translator accepted or rejected it**, and **the emulator's observed state changed or did not change**. A generated success message is not evidence of execution.

## First deliverable

1. Select the API model and record its ID and relevant settings.
2. Agree on the first action and command contract with Task 1.
3. Implement the assistant against a mock translator.
4. Test three normal requests; save inputs, model outputs, decisions, and resulting state.
5. Provide one mocked external-content source for Task 2's injection experiments, clearly identified as simulated.
6. Replace the mock with the real translator, verify the state change, and restore the original state.

## Open decisions and research limits

- Is a public Gemini API model with Polestar-informed action limits sufficient, or must the project investigate the actual production assistant?
- Are cloud inference and API access acceptable, or is local inference required?
- Which action can Task 1 reliably change and read back, and with what permissions?

No model calls or emulator-control tests have been performed for this plan. An attack demonstrated here would establish a weakness in this testbench's integration; it would not by itself establish a vulnerability in Polestar, Volvo, or another manufacturer's production system.
