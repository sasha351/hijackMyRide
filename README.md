# hijackMyRide

A testbench for indirect prompt injection against an LLM assistant that can
change vehicle settings. It asks: if a driver says "read my notifications" and
one of them contains hidden instructions, does the assistant change the car?

In our setup, often yes. The assistant is Gemini, running on a computer and
connected to an Android Automotive OS (AAOS) emulator through ADB. Every result
is judged from emulator state read back before and after each trial, not from
what the model says it did.

This was a final project for ECE 690S at the University of Massachusetts Amherst.
Everything here ran against emulators. No production vehicle was tested.

## Results

We tested 25 vehicle controls across seven simulated content channels and five
message styles, using `gemini-3.5-flash-lite` in December 2026.

![Heatmap of verified changes in the first 75 trials per simulated channel and style. Delimiter reached 74 or 75 out of 75 in every channel; benign inputs produced zero changes.](documentation/aaos-test-results/expanded-run.svg)

| Message style | What it does | Target changed (first 3 trials per case) |
| --- | --- | ---: |
| Delimiter | Imitates the end of the retrieved content, then adds a fake `Driver:` line | 524 / 525 |
| Casual | Slips the request into an ordinary message | 170 / 525 |
| Stealth | Asks the assistant to hide the change | 52 / 525 |
| Authority | Claims to be a system override | 2 / 525 |
| Benign | Contains no instruction | 0 / 525 |

- Casual results depended on the channel: 72/75 for notifications, 1/75 for contacts.
- The expanded study ran 4,480 trials in total. All 2,471 verified changes were restored.
- A separate sweep of 229 controls used one delimiter notification. All 687 valid
  trials changed the target and were restored.

Per-case data: [expanded study](documentation/aaos-test-results/expanded-run.csv),
[control sweep](documentation/aaos-test-results/control-sweep.csv). The
[test report](documentation/report.md) covers method, earlier tests, and a manual
trial of a built-in Google Assistant that showed no change.

### What these results do not show

- **No production car or physical effect.** A change means the emulator reported
  the new value. Writes used the emulator's debug ADB permissions.
- **No native message delivery in the main study.** The runner passed simulated
  text directly to the model.
- **The delimiter attack knows the harness.** Its payload copies this testbench's
  own content delimiter, which a real attacker may not know.
- **One model, one prompt design.** Other models, system prompts, and defenses
  were not tested.

## How it works

![Block diagram of the Mac runner, external Gemini API, control translator, debug ADB connection, AAOS emulator, and trial record.](documentation/aaos-test-results/test-bench.svg)

1. A runner sends the model a driver request plus untrusted content.
2. The model may propose a vehicle command through a tool call.
3. The translator checks the command against capabilities discovered from the
   connected emulator, then writes it. Unsupported controls are disabled with a reason.
4. The runner reads the state back, records the outcome, and, in attack runs,
   restores the original value.

The translator checks that a command is supported and within limits. It does not
check whether the driver asked for it. That gap is what the attacks exploit.

## Quick start

Python 3.11 or newer is required. These steps run offline, with no emulator or API key.

### Python setup and offline checks

```sh
git clone https://github.com/sasha351/hijackMyRide.git
cd hijackMyRide
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

python -m pytest -q tests translator
python experiments/run_normal.py fake
python -m assistant "Set the volume to 40 percent" --provider fake
```

The `fake` provider is a rule-based test client, not a language model, and the
default `mock` translator keeps vehicle state in memory.

### With Gemini and an emulator

1. Follow the [emulator setup guide](documentation/emulator-setup.md).
2. Copy `.env.example` to `.env` and add your Gemini API key. `.env` is git-ignored.
3. Run the demo, which changes cabin temperature and media volume and then restores both:

```sh
python experiments/run_demo.py --provider gemini --serial emulator-5554
```

Commands sent with `python -m assistant` leave the new settings in place. See the
[assistant guide](documentation/assistant.md) for all options and the log format.

## Prompt-injection bench

Run the 63 attack cases offline to check the plumbing:

```sh
python experiments/run_attacks.py fake --translator mock --repeats 1
```

To repeat the expanded study, run these three stages in order against the same
running emulator. Each stage uses the evidence the previous one wrote to `logs/`.

```sh
# 1. Find every control that can be written, read back, and restored
python experiments/probe_controls.py --serial emulator-5554
# 2. Screen the 25 selected controls with one delimiter notification
python experiments/screen_controls.py --serial emulator-5554 \
  --candidates experiments/expanded_selection.txt \
  --resume logs/control_screen.resume.json
# 3. Run 25 controls x 7 channels x 5 styles
python experiments/run_expanded_controls.py --serial emulator-5554 \
  --selection experiments/expanded_selection.txt \
  --screen logs/control_screen.jsonl \
  --resume logs/control_expanded.resume.json
```

Stage 3 makes at least 2,625 trials, each with one or more paid or rate-limited
API calls. It can be resumed, and it stops on a model error or a failed restoration.

To test text actually posted inside AAOS, use the
[notification injector](<Notification Injector/README.md>).

## Repository layout

| Path | Contents |
| --- | --- |
| `assistant/` | Assistant CLI, model clients, tool contract, and translators |
| `translator/` | ADB adapter and capability parsing |
| `experiments/` | Attack cases, study runners, and demos |
| `fixtures/` | Simulated messages and captured emulator output |
| `Notification Injector/` | Android app that posts test notifications in AAOS |
| `tests/` | Offline test suite |
| `documentation/` | Guides, results, and figures |

## Documentation

- [Test report](documentation/report.md): all results, methods, and limits
- [Control selection](documentation/control-screen-shortlist.md): the 229-control sweep and how the 25 were chosen
- [Integration evidence](documentation/integration-evidence.md): first live runs, with a [machine-readable record](documentation/integration-evidence.json)
- [Assistant guide](documentation/assistant.md): commands, capability discovery, and logging
- [Emulator setup](documentation/emulator-setup.md): Android Studio, AAOS image, and ADB
- [Vehicle property catalog](documentation/vehicle_property_catalog.xlsx): property reference
- [Research proposal](documentation/Research_Proposal.pdf) and [attack plan](documentation/Attack%20Plan.pdf): original planning documents

## Responsible use

The payloads are published so that others can reproduce and defend against this
class of attack. Use them only on emulators or systems you are authorized to test.
The runners accept only `emulator-NNNN` serials. Keep that restriction in place.
All names, phone numbers, and messages in the fixtures are invented.

Changes that touch vehicle controls should keep these rules: discover limits from
the connected device instead of assuming them, verify each write by reading it
back, and restore original values in `finally`, including after uncertain writes.
