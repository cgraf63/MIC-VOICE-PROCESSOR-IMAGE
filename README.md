# MIC VOICE PROCESSOR – Image

Builds the ready-made SD card image for the [MIC VOICE PROCESSOR](https://github.com/cgraf63/MIC-VOICE-PROCESSOR) (Raspberry Pi Zero 2 W, 3, 4, 5, 64-bit). This repo is private. The voice processor code lives in the public repo and is cloned from there during the build.

## Building the image

GitHub: **Actions → Build image → Run workflow**.
- **Version**: optional, e.g. `0.2.0`. Left empty, the date is used.
- **Branch**: the branch of MIC-VOICE-PROCESSOR, normally `main`.

After about 1–2 hours (x86 runner with qemu emulation) the image is in the release **v&lt;version&gt;** of this repo, together with a `.sha256` and an `.info.txt` file.

Locally on Linux (root; on x86 also `qemu-user-static`):

```bash
sudo ./build.sh --version 0.2.0
sudo ./build.sh --app /path/to/MIC-VOICE-PROCESSOR   # local working copy instead of GitHub
```

## What's in the image

| File | Purpose |
|---|---|
| `build.sh` | download the base image (Raspberry Pi OS Lite), grow it, customise it in a chroot, shrink it, compress with xz |
| `files/customize.sh` | runs inside the image: calls `deploy/install.sh --image` of the voice processor, smoke test, Wi-Fi setup, service access, hostname |
| `files/wifi-setup.py` | hotspot **VOICEPROC-Setup** and captive portal to choose the Wi-Fi, watchdog on Wi-Fi loss, WPA2 fallback, log `voiceproc-log.txt` on the boot partition |
| `files/wifi-powersave-off.conf` | Wi-Fi power saving off (important on the Zero 2 W) |
| `files/voiceproc-access.sh` | service access via `voiceproc-access.txt` on the boot partition |

In the image, `/opt/voiceproc` is a git checkout of MIC-VOICE-PROCESSOR. Updates therefore come later straight from **SYSTEM → Software update** in the web UI. A new image is only needed for changes to the system itself (Wi-Fi setup, base OS).

## First start

1. Write the image with the **Raspberry Pi Imager** (*Use custom*), without customisation.
2. Power up the Pi. Without a network cable, the Wi-Fi **VOICEPROC-Setup** appears after about 1.5 minutes. Join it with your phone and choose your Wi-Fi. The Zero 2 W only supports 2.4 GHz.
3. Open **http://voiceproc.local:8080/** in the browser.

Service access (SSH): create a file `voiceproc-access.txt` on the boot partition:

```
user=admin
password=MySecret123
```

At the next boot the Pi creates the user (with sudo), switches SSH on and deletes the file again. Then: `ssh admin@voiceproc.local`.

The image system is taken from the SHACK-SERVER image.
