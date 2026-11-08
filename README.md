# hijackMyRide

ECE690S final project: a simulated vehicle testbench for investigating LLM prompt injection.

## Repository map

| Path | Purpose |
| --- | --- |
| `assistant/` | LLM assistant, tool contract, offline fake, and mock translator |
| `translator/` | Phase 1 ADB vehicle adapter and its offline tests |
| `tests/` | Assistant offline tests |
| `experiments/` | Normal-request inputs and experiment runner |
| `fixtures/` | Simulated external content for experiments |
| `logs/` | Local generated JSONL results (not tracked) |
| `tasks.md` | Team assignments and phase milestones |

Both implementations are on `main`. The assistant still uses its mock translator;
connecting it to the ADB adapter is the next integration step. Research documents
and the vehicle property catalog remain at the repository root.

## Python setup and offline checks

Run commands from the repository root. Use one environment for both packages.
On macOS/Linux, a new checkout can use:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q tests translator
python experiments/run_normal.py fake
```

On Windows PowerShell, create it with `py -m venv .venv` and activate it with
`.venv\Scripts\Activate.ps1`, then use the same `python` commands above.
In the existing macOS checkout, `.venv` is a symlink to `.venv.nosync`;
keep that environment and activate `.venv/bin/activate` without recreating it.

The tests and fake experiment require neither an emulator nor a Gemini API key.
For Gemini, copy `.env.example` to `.env` only if `.env` does not already exist,
then fill in your local configuration. Never commit `.env`.
See [the assistant guide](assistant/README.md) for provider and logging details.

## Branch workflow

Start new work on a short-lived branch from updated `main`, run both test suites,
and merge it back when ready. `llmIntegration` is retained as the pre-merge
reference; start subsequent integration work from `main`.

## Emulator setup

## 1. Install the tools

Install [Android Studio](https://developer.android.com/studio) and finish its setup wizard. **No new Android project is needed, and you do not need to open this repo in Android Studio.**

From the welcome screen, open **More Actions > SDK Manager**:

- Under **SDK Tools**, install **Android Emulator** and **Android SDK Platform-Tools**.
- Note the **Android SDK Location** for the terminal commands below.

## 2. Create the emulator

Open **More Actions > Virtual Device Manager > Create Virtual Device**.

1. Choose **Automotive > Automotive (1408p landscape)**, with **no Play icon** (1408 × 792, 160 dpi).
2. Click **Next** and download/select **Android Automotive with Google APIs**, **API 34 / 34-ext9**, without the Play Store.
3. Choose the architecture for your computer:

   | Computer | Architecture |
   | --- | --- |
   | Windows, Intel/AMD | `x86_64` |
   | Mac, Apple silicon | `arm64-v8a` |
   | Mac, Intel | `x86_64` |

4. Name it **`hijackMyRide_API34`**, keep the defaults, and click **Finish**.
5. Click **▶** beside the device and wait for the car home screen.

Use the same API/extension level, image family, and revision across the team; architecture can differ. If the image is missing, use **SDK Manager > SDK Platforms > Show Package Details**. Check with the team before choosing a different image.

## 3. Connect with ADB

Run the block for your OS. These use default SDK paths; substitute your recorded SDK location if different. Repeat when opening a new terminal.

**Windows — PowerShell (not WSL):**

```powershell
$androidSdkPath = "$env:LOCALAPPDATA\Android\Sdk"
$env:Path = "$androidSdkPath\platform-tools;$env:Path"
adb devices
```

**macOS — Terminal:**

```sh
export ANDROID_SDK_ROOT="$HOME/Library/Android/sdk"
export PATH="$ANDROID_SDK_ROOT/platform-tools:$PATH"
adb devices
```

Expect an entry such as `emulator-5554 device`. Use your actual device ID in the checks below (same commands on both OSes):

```sh
adb -s emulator-5554 shell getprop sys.boot_completed
adb -s emulator-5554 shell pm list features
```

The first command should return **`1`**; the second should include **`android.hardware.type.automotive`**.

## 4. Confirm setup

Open the emulator's **⋮ > Extended controls > Car data / Car sensor data**. Confirm vehicle properties are visible, then leave speed at **0** and gear in **Park**.

Share a screenshot of the running emulator, your image name/API/revision, architecture, and whether both ADB checks passed. Keep SDK downloads and virtual-device files out of Git.

**Stuck?** Recheck the SDK path, image, and ADB checks above with the team. Windows on ARM needs a separate host-compatibility check.

This completes emulator setup. Programmatic vehicle control and its required permissions still need verification.
