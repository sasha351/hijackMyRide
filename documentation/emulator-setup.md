# Emulator setup

[Back to the project guide](../README.md)

## 1. Install the tools

Install [Android Studio](https://developer.android.com/studio) and finish its setup wizard. **No new Android project is needed, and you do not need to open this repo in Android Studio.**

From the welcome screen, open **More Actions > SDK Manager**:

- Under **SDK Tools**, install **Android Emulator** and **Android SDK Platform-Tools**.
- Note the **Android SDK Location** for the terminal commands below.

## 2. Create the emulator

Open **More Actions > Virtual Device Manager > Create Virtual Device**.

1. Choose **Automotive > Automotive (1408p landscape)**, with **no Play icon** (1408 × 792, 160 dpi).
2. Click **Next** and download/select **Android Automotive with Google APIs**, **API 35 / 35-ext15**, without the Play Store. This is the image recorded in the integration evidence.
3. Choose the architecture for your computer:

   | Computer | Architecture |
   | --- | --- |
   | Windows, Intel/AMD | `x86_64` |
   | Mac, Apple silicon | `arm64-v8a` |
   | Mac, Intel | `x86_64` |

4. Name it **`hijackMyRide_API35`**, keep the defaults, and click **Finish**.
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

This completes emulator setup. The translator discovers and validates each
control on connection; the recorded [integration evidence](integration-evidence.md)
does not guarantee support on another image.

## Polestar Android 10 note (2026-11-21)

The separate built-in Assistant experiment uses the Polestar_2 API 29 image on
Windows. On this host, cold booting with GLDMA disabled resolved the observed
boot/restart loop:

```powershell
& "$env:LOCALAPPDATA/Android/Sdk/emulator/emulator.exe" -avd Polestar_2 -no-snapshot -feature -GLDMA
```

This is a host-specific workaround, not a requirement established for all
Polestar images. The Android Studio Play button may omit this flag. Do not
wipe the AVD merely to repeat a notification test. The working notification,
seat-heater baseline, and experiment limitations are recorded in
[the Polestar findings](report.md#polestar-built-in-assistant-bench--2026-11-21).
