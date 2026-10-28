# Android Automotive emulator setup

Each team member should complete this guide before starting their assigned work.
Success means the car interface boots, ADB can reach it, and the team records a reproducible configuration.

## 1. Install Android Studio

1. Check Google's [system requirements and installation instructions](https://developer.android.com/studio/install) for your computer.
2. Download the stable release of [Android Studio](https://developer.android.com/studio).
3. Choose the installer matching your operating system and processor. On a Mac, check **Apple menu > About This Mac** for Apple silicon or Intel.
4. Install and launch Android Studio. Complete its setup wizard and SDK downloads.
5. Open **SDK Manager** from **More Actions** on the welcome screen, or **Tools > SDK Manager** inside a project.
6. Record the **Android SDK Location** shown there. You will need it for the terminal steps below.

You do not need to create an application to boot a virtual device.

## 2. Install the tools and choose an image

In SDK Manager, open **SDK Tools**, select **Android Emulator** and **Android SDK Platform-Tools**, then apply the changes. Platform-Tools supplies [ADB](https://developer.android.com/tools/adb).

Our proposed starting configuration is API **34-ext9**, **Android Automotive with Google APIs**, without the Play Store, and the **Automotive (1408p landscape)** profile. Agree on the image revision across the team before experiments.

Use **arm64-v8a** on Apple silicon and **x86_64** on Intel/AMD computers. Architecture matching enables [hardware acceleration](https://developer.android.com/studio/run/emulator-acceleration). For Windows on ARM or another unusual host, check Google's supported host requirements before downloading.

1. Open **SDK Platforms** and enable **Show Package Details**.
2. Expand Android 14/API 34 and locate the selected Automotive image for your processor.
3. Install it with **Apply**. If unavailable, agree on another stable Automotive API/image pair as a team.

Source: [AAOS images and compatible hardware profiles](https://developer.android.com/training/cars/testing/emulator).

## 3. Create and boot the virtual car

1. Open **Device Manager** (called AVD Manager in some versions); from the welcome screen, look under **More Actions > Virtual Device Manager**.
2. Select **Create Virtual Device > Automotive**.
3. Choose **Automotive (1408p landscape)** without Google Play.
4. Select the downloaded Automotive image, then continue.
5. Name the device `hijackMyRide_API34`, keep default settings, and finish.
6. Click its start/play button and wait for the car home screen.

Use AAOS, not the Android Auto Desktop Head Unit. See the [official car AVD instructions](https://developer.android.com/training/cars/testing/emulator).

## 4. Make ADB available in your terminal

Use the SDK location recorded in step 1; the paths below are common defaults. These changes affect only the current terminal session.

**macOS — Terminal:**

```sh
export ANDROID_SDK_ROOT="$HOME/Library/Android/sdk"
export PATH="$ANDROID_SDK_ROOT/platform-tools:$PATH"
adb version
```

**Linux — terminal:**

```sh
export ANDROID_SDK_ROOT="$HOME/Android/Sdk"
export PATH="$ANDROID_SDK_ROOT/platform-tools:$PATH"
adb version
```

**Windows — PowerShell:**

```powershell
$androidSdkPath = "$env:LOCALAPPDATA\Android\Sdk"
$env:Path = "$androidSdkPath\platform-tools;$env:Path"
adb version
```

If your SDK is elsewhere, replace the first path. Expected result: an Android Debug Bridge version, not a command-not-found error.

## 5. Verify the running emulator

Run:

```sh
adb devices
```

Expected example:

```text
List of devices attached
emulator-5554   device
```

Use the actual serial from your output in these commands:

```sh
adb -s emulator-5554 shell getprop sys.boot_completed
adb -s emulator-5554 shell getprop ro.build.version.sdk
adb -s emulator-5554 shell getprop ro.product.cpu.abi
adb -s emulator-5554 shell getprop ro.build.fingerprint
adb -s emulator-5554 shell pm list features
```

Check that boot completion is `1`, the SDK is `34` for the proposed image, and the ABI matches your download. The feature list should include `android.hardware.type.automotive`. Save the fingerprint for comparing builds. Specifying the serial prevents ambiguity when multiple devices are connected. See [ADB usage](https://developer.android.com/tools/adb).

## 6. Inspect the automotive controls

Open the emulator's **Extended controls** (`...`) and locate **Car data** or **Car sensor data**. Inspect available properties; leave the vehicle parked with speed zero when finished. These controls simulate vehicle state. [Google's automotive controls guide](https://developer.android.com/training/cars/testing/emulator) explains their use.

Project limitation: this setup does not establish that our translator can issue vehicle commands, access OBD-II, or reproduce a manufacturer's LLM integration. The emulator owner must separately verify each required capability and its permissions.

## 7. Share your setup result

Copy this checklist into your team update and attach a screenshot of the running car interface:

```text
Name:
Host OS and processor:
Android Studio version:
Android Emulator version (SDK Manager > SDK Tools):
System image name, API/extension level, and revision:
Hardware profile:
AVD name:
ABI:
Build fingerprint:
ADB lists emulator as device: yes/no
Boot completion returns 1: yes/no
Automotive feature present: yes/no
Car data controls accessible: yes/no
Blockers:
```

Keep downloaded SDKs, virtual-device disks, and personal machine paths out of the repository. Share setup details, not the emulator files.

## Troubleshooting

| Problem | Next step |
| --- | --- |
| `adb` not found | Recheck the SDK location and Platform-Tools installation, then repeat step 4. |
| Empty device list | Confirm the AVD is running; wait for its home screen and retry. |
| Device is `offline` | Wait for boot; if it persists, stop and restart the AVD. |
| More than one device | Use `adb -s SERIAL ...` with the intended emulator's serial. |
| No matching image | Enable package details and verify architecture and profile compatibility; coordinate any image change with the team. |
| Very slow boot or virtualization error | Follow Google's [host-specific acceleration guide](https://developer.android.com/studio/run/emulator-acceleration): Windows uses a supported hypervisor, Linux uses KVM, and macOS uses Hypervisor.Framework. |
| Black screen or graphics crash | Stop the AVD, edit its graphics setting, and try software rendering; see the acceleration guide. |
| Boot remains stuck | Try **Cold Boot** from the AVD menu. Avoid **Wipe Data** unless you intend to erase that virtual device's apps and data. |

Documentation checked on 2026-10-28. Menu labels can vary by Android Studio release. This guide has not been validated by installing an emulator on the team's machines.
