# Port notes: A7S open gate, stage 1 (ILCE-7S, firmware 3.20)

What the 2-byte patch is, why it is the way it is, what has been seen on a camera, what is only predicted, and what was tried for the full-height version. The finding numbers (A7S-F37 to F41, and so on) are from the author's private research notes; they are given so a claim here can be traced there.

## The patch in one paragraph

The A7S movie pipeline cuts its processing window with a calculator (`0x43af6054`) that takes an aspect pair chosen by a switch on a context field (`S+0x1b4`). The firmware already has a 3:2 case, so no new geometry code is needed. The field is copied, at movie-mode start-up (`0x4382ee08`), from the settings block (`root2+0x28`, at `0x43ea98c8`). That settings field is rewritten on every mode change by the handler `0x437b65a0`, which copies it from the application's mode request (`request+0x24`): the request says 0 (16:9) for movie and 2 (3:2) for stills, and no persistent RAM structure holds it, so a data-only patch cannot set it. The one-instruction change is therefore in code: at `0x437b6fac` the Thumb `ldr r1,[r3,#0x24]` (`59 6a`) becomes `movs r1,#2` (`02 21`). It is the same length, not inside an IT block, and the flags it would have set are overwritten by a `tst` at `0x437b6fd2`. Every movie entry then selects aspect 3:2. (A7S-F37, F38, F39)

| `S+0x1b4` | 0 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| aspect | 16:9 (movie) | 4:3 | **3:2** | 16:6 | 1:1 | 15:9 |

## What was seen on the camera (2026-11-15, A7S-F41)

One A7S, NTSC, firmware 3.20, the patch applied in a stills mode, then Movie 24p, with the stock sensor readout and the stock front end:

- The code patch took effect (no instruction-cache problem): in Movie 24p `root2+0x28` = 2, `S+0x1b4` = 2, and the window is **(306, 0, 3299 × 2384)** inside the stock 3912 × 2384 canvas.
- All the movie interrupt lines were present: lines 36, 37, 72 and 81 at about 48.7 Hz, and 40, 41, 44, 46, 73 and 74 at about 24.4 Hz. Lines 67 and 68 ran at 36.5 Hz and 12.2 Hz where stock runs at 48.4 Hz and 24.1 Hz. The author has not explained that; the picture and the recording were fine.
- The LCD showed a 3:2 picture with nothing stretched. A recorded clip was 1920 × 1080 with the 3:2 picture squeezed vertically: the first 3:2 movie recording on this camera. According to the author's notes the recording was made with Picture Profile 7 on.
- Crop, measured by the author on a tripod with a tape measure: the full-sensor photo spans 341 mm vertically, the stage-1 video 286.5 mm, a ratio of 0.840, about 1.19×, centred. The window predicts 2384 / 2832 = 0.842 vertically and 3299 / 3911 = 0.844 horizontally, so it is a uniform crop of about 1.185×, not the 1.5× of Super 35.
- The patch was removed afterwards (the helper's `restore`, 2 bytes back to `59 6a`) and applied again later so the camera could be used for recording.

## The un-squeeze

The clip holds a 3:2 picture in a 16:9 frame, so vertically it is squeezed by 1.5 / 1.778 = 0.844. Stretching the height by 1/0.844 = 1.185 gives 1920 × 1280, which is 3:2. Squeezing the width instead gives 1620 × 1080. The 3:2 shape comes from the firmware's own 3:2 case and from the LCD, which showed an unstretched 3:2 picture; the author's tape measure measured the vertical extent only. A circle or a square on your own footage settles it.

## The helper (`tool/a7s_poke`)

A freestanding ARM program (raw system calls, no libc, no FP or SIMD), built for the A7S's Cortex-A5. It is the author's `a7s_poke` v3, the build that ran on the camera; `tool/build.sh` rebuilds the same bytes from `a7s_poke.c`.

- Plan lines are `w <address> <original bytes> <new bytes>`. `apply` writes only if **every** location holds its original bytes (otherwise it writes nothing, exit 3), writes, reads back, and on a mismatch puts the originals back (exit 4, or 5 if that failed too). `restore` is the same with the roles swapped. `check` only reports `[orig]`, `[new]` or `[OTHER]`.
- Address rule: physical address = virtual address + `0x40000000`, through `/dev/mem`. The helper refuses any address except: the AV data region `0x43c00000` to `0x44141000`, two front-end mode-record windows used by earlier tests, and **one** exact 2-byte window at `0x437b6fac`. Those windows are in the helper because it is the author's single writer for all A7S tests. This kit's plan uses only the last one, and **the runner refuses any plan that is not exactly that one line**.
- It catches its own faults (SIGILL, SIGBUS, SIGFPE, SIGSEGV) and exits with 70 plus the signal.
- No cache maintenance is possible from user space here. If a stale instruction-cache line ever kept the old instruction, the patch would show no effect (the live view stays 16:9) and nothing else; on the author's camera it took effect at once.

## What was tried for the full-height version, and why this kit stops at stage 1

The sensor reads out 4240 × 2832 (3:2). Stage 1 uses 2384 of the 2832 rows. Everything below was run on the author's camera as RAM-only plans, and **none produced a usable recording at full height**:

- **Full-height readout** (the stills readout in the movie slot, or the movie readout with a taller window), with the front-end records stretched to match (A7S-F25 to F57): movie start-up completes, then the per-frame jobs never run, because the front end's output channels never signal completion. One variant (`GALL1638`) gave a mostly correct full-height live preview, and the record path still stalled. A likely cause was found offline (A7S-F57): a device at `0xFC0A0000` between the sensor and the SoC keeps framing a movie-sized frame. The change built from that (`FF1`) was run, and its prediction was not confirmed: movie entry stalled before the movie context was set up (A7S-F58).
- **The reduced-sampling route** (the stills live-view source, 1412 × 944, fed into the HD recorder), steps RS1 to RS5 (A7S-F59 to F77): every run froze in Movie 24p, in Sony's own "S-Ele Refresh" recovery loop after a lost frame event. Switching modes while an RS plan was applied locked the camera up and needed a battery pull.
- **RS6B** (receiver channel and stream hand-over fixed): the first live 3:2 picture by this route, but at a few frames per second, and a run ended in a frozen movie loop and a battery pull. RS6D, a one-word follow-up, did not hold (the movie entry reset its flag) and also ended in a battery pull; RS6E, the next follow-up, has no recorded result.

None of this is in the kit. The 2-byte patch stands on its own: it needs no change to the sensor, the front end or the memory layout.

## Not proven

- Any other firmware version, and the A7S II and III (different cameras).
- PAL, other frame rates, other record formats, HDMI output, in-camera playback of the clips, autofocus and exposure behaviour, long recordings. The patch is in a handler that does not read the frame rate, which is a reason to expect the same effect there, not a test.
- That the runner in this kit drives a real camera end to end. Its steps are the ones of the author's own research runner (identity reads, push with adb, check, apply, check), but this code has run only against a mock.
- Whether the effect on a camera without the author's other changes is the same. The author's camera also had an enlarged movie buffer in its settings file (a full-height experiment, active since 2026-11-14). Stage 1 uses the stock-sized canvas (3912 × 2384), so it should not need it, but the first run was made with that file in place.

## Provenance

- Helper: `a7s_poke` v3, SHA-256 `2b4efd7323908d1d1180e193ddfd618b5f5f8e68ff11aa7c8f5b6da74331f7f1`, source SHA-256 `a0f9612a1a8e3e2ac37545f23ffbba48cad35f75b67125016fe68f616125351c`.
- Plan: the single write of the author's `aspectcode_24p.plan` (run 2026-11-15), with the comments rewritten and the file renamed because it does not depend on the frame rate.
- Firmware identity: five 64-byte pieces of the AV code image at `0x43b3d302`, `0x43b286e6`, `0x43624220`, `0x43b28ad2` and `0x436f3b44`, read from `/dev/mem` and compared by SHA-1 with the same bytes of `av-cam.bin` from the 3.20 update. They sit outside the patched instruction, so they read the same before and after.
- Camera access: [OpenMemories: Tweak](https://github.com/ma1co/OpenMemories-Tweak) (telnet on port 23, adb on port 5555) and [Sony-PMCA-RE](https://github.com/ma1co/Sony-PMCA-RE) for installing it.
