# A7S open gate, stage 1: test kit (original A7S, ILCE-7S, firmware 3.20)

<p><b>Status (2026-12-01).</b> The patch itself ran on the author's A7S (NTSC, firmware 3.20) on 2026-11-15: in Movie 24p the live view and the recording showed a 3:2 picture, and it was applied again later so the camera could be used for recording. <b>The runner in this kit (<code>a7s_open_gate.py</code>) is new and has not been run on a camera yet.</b> It is tested against a mock camera, and the ARM helper is tested under an emulator against the real 3.20 firmware image. No other A7S has run any of it. Please tell us what happens: see "Please send back".</p>

This kit gives the original Sony A7S a **3:2 movie picture**: it changes 2 bytes of the camera's code **in RAM**, and every movie entry then asks for the 3:2 window instead of the 16:9 one. A battery pull removes it. Nothing is written to the camera's flash, settings or card.

| | Stock Movie 24p | With this kit |
|---|---|---|
| Window taken from the camera's 3912 × 2384 movie canvas | 16:9 | **3299 × 2384, 3:2** |
| Live view | 16:9 | 3:2, nothing stretched |
| Clip file | 1920 × 1080 | 1920 × 1080 with the 3:2 picture **squeezed vertically** (anamorphic) |

- **The crop.** The 3:2 window is about **1.185×** tighter than the whole sensor (3299 of 3911 columns, 2384 of 2832 rows; the author measured 286.5 mm of 341 mm with a tape measure, 1.19×). It has the height of the stock 16:9 picture and is about 16 % narrower.
- **Using the clips.** The file is squeezed: in your editor stretch the height by 1.185 (1920 × 1080 becomes **1920 × 1280**), or squeeze the width to 1620 × 1080. Check it once with a circle or a square on your own footage.
- **What this is not.** It is not the whole sensor: the full-height version (all 2832 rows, no crop) does not work yet, see `PORT_NOTES.md`. It is not 4K, not 10-bit, and the file is not a true 1920 × 1280.
- **One thing about the author's camera.** It also carried a settings-file change from an unrelated full-height experiment (an enlarged movie buffer). Stage 1 uses the stock-sized canvas and should not need it, but the first run was made with it in place, and this kit has not been run on a camera without it. This kit itself changes no settings file.

## Before you start

1. **An original Sony A7S (ILCE-7S) on firmware 3.20.** Not the A7S II or III, and not another version. The runner reads five places of the camera's code and stops, writing nothing, if they are not those of 3.20.
2. **OpenMemories: Tweak on the camera.** This is a community app (by ma1co) that opens a telnet and an adb service over Wi-Fi. The author's camera ran Tweak 0.11. To install it, follow the "App Installer" part of the [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) README (`pmca-gui`: "Install app" tab; or `pmca-console install -i`), with the camera connected by USB; the Tweak app is at [OpenMemories-Tweak](https://github.com/ma1co/OpenMemories-Tweak). This kit does not include or change either of them. Installing an app is a change to the camera, and that part is between you and those projects.
3. **A PC on the same Wi-Fi network as the camera, with**
   - **Python 3.8 or later** (python.org; nothing else to install, the kit uses only the standard library), and
   - **adb** from Google's [platform-tools](https://developer.android.com/tools/releases/platform-tools). Put `adb` on your PATH, or unpack platform-tools into this folder (a `platform-tools` folder next to `a7s_open_gate.py`), or pass `--adb <path>`. adb is only used to send two small files (the helper and the plan) to the camera's RAM disk.
4. A charged battery and a lens. A card is not needed for the steps.

## Camera set-up (each time)

1. In the camera's menu, set **Power Save Start Time** to a long time, or the camera sleeps and the Wi-Fi drops (Tweak's own README says the same).
2. Application List, **OpenMemories: Tweak**, tab **Developer**: tick **Enable Wifi** (the **Wifi settings** button picks the access point), then **Enable Telnet**, then **Enable ADB**. The tab shows the camera's IP address. Write it down.
3. Turn the mode dial to a **stills mode** (A, P, S or M). Nothing recording, no menu change in progress.

**Telnet is a root shell on the camera with no password, open to anyone on that network, and ADB opens the camera to them as well.** Use your own network, and untick both in Tweak when you are done.

## Run it

On Windows double-click the launcher in `windows\`; on macOS or Linux run `sh unix/<name>.sh`. Each asks for the camera's IP address (or set `A7S_HOST`). The same thing from a terminal: `python a7s_open_gate.py check --host 192.168.1.50`.

| Launcher | What it does | Writes to the camera's memory? |
|---|---|---|
| `check` | Confirms firmware 3.20 and says whether the patch is on. Puts the helper and the plan on the camera's RAM disk | No |
| `apply` | Does `check`, asks you to confirm, then writes the 2 bytes and reads them back | **Yes: 2 bytes of RAM** |
| `putback` | Writes the original 2 bytes back | Yes: the same 2 bytes |
| (`python a7s_open_gate.py cleanup --host ...`) | Removes the helper and the plan from the RAM disk | No |

1. Run **`check`**. You should see `Firmware identity: all 5 code checks match ILCE-7S firmware 3.20` and `Patch site 0x437b6fac: original (bytes 596a): the patch is NOT applied`. If not, stop: see "If something is off".
2. Run **`apply`** and type `yes`. You should see `APPLIED 0x00000001 locations` and `DONE: the patch is applied`.
3. Turn the dial to **Movie** and use **24p**. The live view is 3:2. Record a short test clip.
4. When you are done, turn the dial back to a stills mode and run **`putback`** (`RESTORED 0x00000001 locations`). Pulling the battery for 10 seconds also removes the patch.
5. Untick Telnet and ADB in Tweak.

**Stay on Movie 24p and stills while it is applied.** Only Movie 24p is on record. The patched instruction does not look at the frame rate, so the effect should not depend on it, but that is a prediction: nobody has tried 60p, 120p, slow and quick, PAL or HDMI with it. If you try another mode, tell us.

**The power switch is not a reset on this camera.** On the author's A7S the kernel log showed that switching off suspends to RAM, so the patch may survive it. Use `putback` or pull the battery.

## What it changes, and what it does not

| | |
|---|---|
| Camera memory | **2 bytes** at `0x437b6fac` (`59 6a` to `02 21`), in the code of the camera's mode-change handler. The helper writes them only if they hold the stock value, reads them back, and undoes the write if the read-back differs |
| RAM disk | two small files in `/android/mnt/wv_cache/a7s_opengate` (the helper, 5.8 KB, and the plan); `cleanup` or a battery pull removes them |
| Not touched | the firmware, flash, `Backup.bin` and the camera's settings, the card, `exception.reboot` |
| Tweak's own effects | Tweak writes `TWEAKLOG.TXT` to the card when you leave it, and switching its Wi-Fi on can keep your access point as a saved network on the camera |
| On your PC | `logs\` (a text file per run), and `.adb_home\` (adb's keys for this kit; adb runs as a private server on port 5041, so your own adb on 5037 is left alone) |

The runner sends the camera only a short list of commands and refuses anything else: `uname`, five read-only `dd | sha1sum` identity reads, `sha1sum`, `mkdir`/`chmod` of its RAM-disk folder, the helper, and `rm`/`rmdir` of its own two files. The test `test_allowlist_refuses_everything_else` pins that.

## Please send back

- The camera (A7S), its version, NTSC or PAL, and how you recorded (frame rate, format, picture profile).
- The text file from `logs\` for the `check` and `apply` runs. It holds the commands, the camera's answers and its kernel string; your camera's IP address is replaced by `<camera>`. Read it before you post it.
- Whether the live view turned 3:2, and the clip's size and look (MediaInfo's text; a frame grab with a circle or a square in it settles the un-squeeze).
- Anything odd: a freeze, a restart, a mode that behaved differently, playback in the camera, HDMI. And whether `putback` gave you the stock 16:9 movie back.

## If something is off

| Message | What it means |
|---|---|
| `cannot reach the camera` | Wi-Fi, Telnet or the IP address: see the hint printed with it. The camera may have gone to sleep |
| `adb was not found` / `adb push ... failed` | Install platform-tools, tick **Enable ADB** in Tweak, check the IP |
| `does not match firmware 3.20` | Not the firmware this was made for. Nothing was written. Tell us the version |
| `Unexpected bytes ... at the patch site` | Neither stock nor patched. Nothing was written. Leave it alone and tell us |
| `the helper stopped with code 4 or 5` | The write did not read back. Pull the battery for 10 seconds, then run `check` |
| The camera freezes or restarts in Movie | Pull the battery for 10 seconds. That is a cold boot: stock again |

## The files

| File | What it is |
|---|---|
| `a7s_open_gate.py` | The runner: `check`, `apply`, `putback`, `cleanup`, `selftest`, `--dry-run` (lists the steps and touches nothing) |
| `tool/a7s_poke` | The ARM helper that does the one write (SHA-256 `2b4efd73…`). `a7s_poke.c` is its source; `build.sh` rebuilds it |
| `plan/a7s_aspect32.plan` | The write: `w 0x437b6fac 596a 0221`. The runner refuses any other plan |
| `windows/`, `unix/` | Launchers (they show the kit version when they start) |
| `tests/` | `python -m unittest discover -s tests -v` (19 tests against a mock camera); `bash tests/test_helper_qemu.sh` (the helper under qemu-arm, 18 tests, 19 with `AVCAM=` your 3.20 `av-cam.bin`) |
| `PORT_NOTES.md` | How the patch works, the evidence, what was tried for full height, what is unproven |
| `SHA256SUMS` | `sha256sum -c SHA256SUMS` |

How it was checked before release (2026-12-01): the helper rebuilds byte for byte from its source and passes the author's scan for instructions the A7S's CPU lacks (NEON, d16 to d31, idiv); under qemu-arm against a memory image made from the real 3.20 AV code, apply, refuse, restore and every refusal behave as stated, and the five firmware-identity hashes come out of that image; the runner passes its 19 tests, and four of its safety checks (firmware identity, unexpected bytes, the command allow-list, the confirmation) were each switched off once to see that a test then fails. **Not checked: a real camera running this runner.**

## Credits, licence, warranty

OpenMemories: Tweak and Sony-PMCA-RE are ma1co's work and are not part of this kit. This kit is licensed under the GNU GPL v3 (see `LICENSE`), like the author's other camera kits, and comes with no warranty. It changes your camera's memory: you use it at your own risk. It is not affiliated with Sony.
