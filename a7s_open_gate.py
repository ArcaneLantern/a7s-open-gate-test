#!/usr/bin/env python3
"""A7S open gate, stage 1 (3:2 window, about 1.185x crop): runner for the original Sony A7S (ILCE-7S), firmware 3.20.

    python a7s_open_gate.py check   --host <camera ip>     read-only: firmware identity + is the patch applied?
    python a7s_open_gate.py apply   --host <camera ip>     write the 2-byte RAM patch
    python a7s_open_gate.py putback --host <camera ip>     write the original 2 bytes back
    python a7s_open_gate.py cleanup --host <camera ip>     remove the helper and plan from the camera's RAM disk
    python a7s_open_gate.py selftest                       no camera: check this kit's own files

How it talks to the camera (the camera needs OpenMemories: Tweak with Wi-Fi, Telnet and ADB switched on):
  * telnet (port 23, root shell): every command must match a short allow-list below; anything else is refused here.
  * adb (port 5555): only to push two small files (the helper and the plan) into the camera's RAM disk.
  * the helper `a7s_poke` does the one write: all-or-nothing compare-and-swap of 2 bytes at 0x437b6fac.
Nothing is written to flash, to the camera's settings or to the card. Only the Python standard library is used.
"""
import argparse
import datetime
import hashlib
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

VERSION = "0.1"
HERE = Path(__file__).resolve().parent
TOOL = HERE / "tool" / "a7s_poke"
PLAN_NAME = "a7s_aspect32.plan"
PLAN = HERE / "plan" / PLAN_NAME
TOOL_SHA256 = "2b4efd7323908d1d1180e193ddfd618b5f5f8e68ff11aa7c8f5b6da74331f7f1"

TELNET_PORT, ADB_PORT = 23, 5555
ADB_SERVER_PORT = "5041"            # a private adb server, so your own adb server on 5037 is left alone
BB = "/bin/busybox"
CAM_DIR = "/android/mnt/wv_cache/a7s_opengate"   # the camera's RAM disk, as the telnet shell sees it
ADB_DIR = "/mnt/wv_cache/a7s_opengate"           # the same folder, as adb sees it
PATCH_VA = 0x437B6FAC               # `ldr r1,[r3,#0x24]` (59 6a) -> `movs r1,#2` (02 21)

# Five 64-byte pieces of the AV code image. Their SHA-1 equals the same bytes in av-cam.bin of firmware 3.20, or nothing is written.
# (va, 32-bit word index of the physical address for dd skip=, sha1)
ANCHORS = [
    (0x43B3D302, 552400064, "07c066c10414bb57563094180064647c9d67b076"),
    (0x43B286E6, 552378809, "0361e60152d0c469650d3e53be1c02f3089c9e93"),
    (0x43624220, 551063688, "04b68a9b24d5cd5ab52e55c4ea2f1442a8ac4da2"),
    (0x43B28AD2, 552379060, "546105b708b39cf0970a48d793ec672ed4c72327"),
    (0x436F3B44, 551276241, "b78b3180e7ef59b464ec90968aafa16225a77466"),
]

HINT_NET = (
    "Check on the camera: Application List > OpenMemories: Tweak > Developer: 'Enable Wifi', 'Enable Telnet' and\n"
    "'Enable ADB' are ticked, the IP address shown there is the one you gave, and the camera has not gone to sleep\n"
    "(raise 'Power save start time' in the camera menu). The PC must be on the same network."
)


class KitError(Exception):
    pass


LOG = []


def say(msg=""):
    print(msg)
    LOG.append(str(msg))


# ---------------------------------------------------------------- command allow-list
def build_allow():
    d = re.escape(CAM_DIR)
    b = re.escape(BB)
    names = "|".join(re.escape(n) for n in ("a7s_poke", PLAN_NAME))
    skips = "|".join(str(a[1]) for a in ANCHORS)
    return [
        rf"^{b} uname -a$",
        rf"^{b} dd if=/dev/mem bs=4 skip=({skips}) count=16 2>/dev/null \| {b} sha1sum$",
        rf"^{b} mkdir {d}$",
        rf"^{b} chmod 777 {d}$",
        rf"^{b} sha1sum {d}/({names})$",
        rf"^{d}/a7s_poke (apply|restore|check) {d}/{re.escape(PLAN_NAME)}$",
        rf"^{b} rm {d}/({names})$",
        rf"^{b} rmdir {d}$",
    ]


ALLOW = build_allow()
SHA1_RE = re.compile(rb"(?<![0-9a-f])([0-9a-f]{40})(?![0-9a-f])")


def allowed(cmd):
    return any(re.fullmatch(p, cmd) for p in ALLOW)


def sha1_of(body):
    """The camera shell echoes long commands wrapped; take the last 40-hex digest from the output."""
    m = SHA1_RE.findall(body)
    return m[-1].decode() if m else ""


# ---------------------------------------------------------------- telnet (no telnetlib in Python 3.13)
class Telnet:
    IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240

    def __init__(self, host, port, log):
        self.s = socket.create_connection((host, port), timeout=8)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.log = log
        banner = self.until_prompt(10)
        if not banner.endswith(b"/ # "):
            self.s.close()
            raise RuntimeError("the camera's shell did not show its root prompt")

    def _recv(self, t):
        self.s.settimeout(t)
        try:
            d = self.s.recv(65536)
        except socket.timeout:
            return b""
        if not d:
            raise RuntimeError("telnet connection closed by the camera")
        out, i = bytearray(), 0
        while i < len(d):
            c = d[i]
            if c == self.IAC and i + 1 < len(d):
                cmd = d[i + 1]
                if cmd in (self.DO, self.DONT, self.WILL, self.WONT) and i + 2 < len(d):
                    opt = d[i + 2]
                    if cmd == self.DO:
                        self.s.sendall(bytes([self.IAC, self.WONT, opt]))
                    elif cmd == self.WILL:
                        self.s.sendall(bytes([self.IAC, self.DONT, opt]))
                    i += 3
                    continue
                if cmd == self.SB:
                    j = d.find(bytes([self.IAC, self.SE]), i)
                    i = len(d) if j < 0 else j + 2
                    continue
                i += 2
                continue
            out.append(c)
            i += 1
        return bytes(out)

    def until_prompt(self, timeout):
        start, data = time.monotonic(), b""
        while time.monotonic() - start < timeout:
            data += self._recv(0.2)
            if data.endswith(b"/ # "):
                return data
        return data

    def run(self, cmd, timeout=30):
        if not allowed(cmd):
            raise PermissionError("command not on the allow-list: " + cmd)
        self.s.sendall((cmd + "\r\n").encode("ascii"))
        raw = self.until_prompt(timeout)
        if not raw.endswith(b"/ # "):
            raise RuntimeError(f"no prompt after: {cmd}; stopped without retrying")
        tok = "A7SOG_" + secrets.token_hex(6)
        self.s.sendall(f"echo {tok} $?\r\n".encode())
        st = self.until_prompt(10)
        m = re.search(tok.encode() + rb" (\d+)", st)
        rc = int(m.group(1)) if m else None
        body = raw.split(b"\n", 1)[1] if b"\n" in raw else b""
        body = body.rsplit(b"/ # ", 1)[0]
        self.log.append({"cmd": cmd, "rc": rc, "out": body.decode("utf8", "replace").strip()[-400:]})
        return rc, body

    def close(self):
        try:
            self.s.sendall(b"exit\r\n")
        except OSError:
            pass
        finally:
            self.s.close()


# ---------------------------------------------------------------- adb (only used to push two small files)
def find_adb(explicit=None):
    cands = []
    if explicit:
        cands.append(explicit)
    if os.environ.get("ADB"):
        cands.append(os.environ["ADB"])
    exe = "adb.exe" if os.name == "nt" else "adb"
    cands.append(str(HERE / "platform-tools" / exe))
    found = shutil.which("adb")
    if found:
        cands.append(found)
    for c in cands:
        if c and Path(c).is_file():
            return c
    raise KitError(
        "adb was not found. Install the Android 'platform-tools' (https://developer.android.com/tools/releases/platform-tools),\n"
        "then either put adb on your PATH, unpack platform-tools next to this script, or pass --adb <path to adb>.")


class Adb:
    def __init__(self, host, exe=None, port=ADB_PORT):
        self.exe = find_adb(exe)
        self.serial = f"{host}:{port}"
        self.home = HERE / ".adb_home"
        self.home.mkdir(exist_ok=True)

    def _run(self, args, timeout=120):
        env = os.environ.copy()
        env.update(ANDROID_USER_HOME=str(self.home), ANDROID_SDK_HOME=str(self.home), ADB_MDNS_AUTO_CONNECT="0")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.run([self.exe, "-P", ADB_SERVER_PORT] + args, env=env, capture_output=True, timeout=timeout, creationflags=flags)

    def push(self, src, name):
        # Wi-Fi drops disconnect adb, so connecting first is part of every push; connecting twice does no harm.
        self._run(["connect", self.serial], timeout=30)
        r = self._run(["-s", self.serial, "push", str(src), f"{ADB_DIR}/{name}"])
        if r.returncode:
            raise KitError(f"adb push of {name} failed: {(r.stdout + r.stderr)[-300:]!r}\n" + HINT_NET)
        r = self._run(["-s", self.serial, "shell", f"chmod 700 {ADB_DIR}/{name}"])
        if r.returncode:
            raise KitError(f"adb chmod of {name} failed: {(r.stdout + r.stderr)[-300:]!r}")

    def stop(self):
        try:
            self._run(["kill-server"], timeout=15)
        except Exception:
            pass


# ---------------------------------------------------------------- the steps
LINE_RE = re.compile(r"0x([0-9a-f]{8}) now=([0-9a-f]+) \[(orig|new|OTHER)\]")


def kit_files_ok():
    if hashlib.sha256(TOOL.read_bytes()).hexdigest() != TOOL_SHA256:
        raise KitError("tool/a7s_poke is not the file this kit was released with (SHA-256 differs). Download the kit again.")
    plan = PLAN.read_text(encoding="ascii")
    writes = [l.split() for l in plan.splitlines() if l.strip() and not l.lstrip().startswith("#")]
    if writes != [["w", "0x437b6fac", "596a", "0221"]]:
        raise KitError("plan/" + PLAN_NAME + " does not hold exactly the one write 'w 0x437b6fac 596a 0221'. Download the kit again.")


def identity(tn):
    rc, body = tn.run(f"{BB} uname -a")
    if rc == 0 and body.strip():
        say("Camera system: " + " ".join(body.decode("utf8", "replace").split())[-160:])


def check_anchors(tn):
    bad = []
    for va, skip, want in ANCHORS:
        rc, body = tn.run(f"{BB} dd if=/dev/mem bs=4 skip={skip} count=16 2>/dev/null | {BB} sha1sum")
        got = sha1_of(body) if rc == 0 else ""
        if got != want:
            bad.append(f"{va:#x}")
    if bad:
        raise KitError(
            "This camera does not match firmware 3.20 of the ILCE-7S at " + ", ".join(bad) + ".\n"
            "Nothing was written. Check Setup > Setup Option > Version on the camera: this kit is for Ver. 3.20 of the original A7S only.")
    say("Firmware identity: all 5 code checks match ILCE-7S firmware 3.20.")


ACTIVE_ADB = None


def stage(tn, adb_factory):
    todo = []
    for src, name in ((TOOL, "a7s_poke"), (PLAN, PLAN_NAME)):
        want = hashlib.sha1(src.read_bytes()).hexdigest()
        rc, body = tn.run(f"{BB} sha1sum {CAM_DIR}/{name}")
        if rc != 0 or sha1_of(body) != want:
            todo.append((src, name, want))
    if not todo:
        say("Helper and plan are already on the camera's RAM disk (hashes match); no adb needed.")
        return
    global ACTIVE_ADB
    adb = ACTIVE_ADB = adb_factory()
    tn.run(f"{BB} mkdir {CAM_DIR}")   # fails if it exists: fine
    rc, _ = tn.run(f"{BB} chmod 777 {CAM_DIR}")
    if rc != 0:
        raise KitError("could not prepare the folder on the camera's RAM disk")
    for src, name, want in todo:
        say(f"Sending {name} ({src.stat().st_size} bytes) with adb to the camera's RAM disk ...")
        adb.push(src, name)
        rc, body = tn.run(f"{BB} sha1sum {CAM_DIR}/{name}")
        if rc != 0 or sha1_of(body) != want:
            raise KitError(f"{name} on the camera differs from the kit's copy after the transfer; nothing was written")
    say("Helper and plan are on the camera's RAM disk and match the kit's files.")


def poke(tn, mode):
    rc, body = tn.run(f"{CAM_DIR}/a7s_poke {mode} {CAM_DIR}/{PLAN_NAME}", timeout=60)
    text = body.decode("utf8", "replace")
    states = [m for m in LINE_RE.findall(text) if int(m[0], 16) == PATCH_VA]
    return rc, (states[-1][2] if states else None), (states[-1][1] if states else None), text


def show_state(state, now):
    return {"orig": f"original (bytes {now}): the patch is NOT applied",
            "new": f"patched (bytes {now}): the patch IS applied",
            "OTHER": f"unexpected bytes {now}: neither the original nor the patch"}.get(state, "unknown")


def confirm(question, yes):
    say(question)
    if yes:
        return
    if not sys.stdin or not sys.stdin.isatty():
        raise KitError("this needs a yes or no from you: run it in a terminal, or pass --yes")
    if input("Type yes to continue: ").strip().lower() != "yes":
        raise KitError("stopped at your request; nothing was written")


def connect(a):
    say(f"Connecting to the camera's telnet service at {a.host}:{a.telnet_port} ...")
    try:
        return Telnet(a.host, a.telnet_port, TLOG)
    except (OSError, RuntimeError) as exc:
        raise KitError(f"cannot reach the camera: {exc}\n" + HINT_NET)


TLOG = []


def cmd_check(a):
    kit_files_ok()
    tn = connect(a)
    try:
        identity(tn)
        check_anchors(tn)
        stage(tn, lambda: Adb(a.host, a.adb))
        rc, state, now, text = poke(tn, "check")
        if rc != 0 or state is None:
            raise KitError("the helper's check failed:\n" + text.strip())
        say("Patch site 0x437b6fac: " + show_state(state, now))
        if state == "OTHER":
            raise KitError("Unexpected bytes at the patch site. Leave it alone and tell us (see README, 'If something is off').")
    finally:
        tn.close()
    return 0


def cmd_apply(a):
    kit_files_ok()
    tn = connect(a)
    try:
        identity(tn)
        check_anchors(tn)
        stage(tn, lambda: Adb(a.host, a.adb))
        rc, state, now, text = poke(tn, "check")
        if rc != 0 or state is None:
            raise KitError("the helper's check failed:\n" + text.strip())
        if state == "new":
            say("The patch is already applied (bytes 0221). Nothing to do. Enter Movie mode to use it.")
            return 0
        if state != "orig":
            raise KitError(f"Unexpected bytes {now} at the patch site: neither the original (596a) nor the patch (0221). Nothing was written.")
        confirm("\nAbout to change 2 bytes of the camera's code in RAM (0x437b6fac: 59 6a -> 02 21).\n"
                "The camera must be in a STILLS mode (dial A, P, S or M), not recording, not in Movie, and nothing may be changing mode.", a.yes)
        rc, _, _, text = poke(tn, "apply")
        say(text.strip())
        if rc != 0:
            raise KitError(f"the helper stopped with code {rc}. If the camera misbehaves, pull the battery for 10 seconds: that restores stock.")
        rc, state, now, text = poke(tn, "check")
        if state != "new":
            raise KitError("after the write the site does not read 0221: " + show_state(state, now))
        say("\nDONE: the patch is applied. Now turn the mode dial to Movie (24p). The live view shows a 3:2 picture.")
        say("Clips are 1920x1080 with the 3:2 picture squeezed vertically: stretch the height to 1280 (x1.185) in your editor.")
        say("To go back: dial to a stills mode and run 'putback' (or pull the battery for 10 seconds).")
    finally:
        tn.close()
    return 0


def cmd_putback(a):
    kit_files_ok()
    tn = connect(a)
    try:
        identity(tn)
        check_anchors(tn)
        stage(tn, lambda: Adb(a.host, a.adb))
        rc, state, now, text = poke(tn, "check")
        if rc != 0 or state is None:
            raise KitError("the helper's check failed:\n" + text.strip())
        if state == "orig":
            say("The patch is not applied (bytes 596a = stock). Nothing to put back.")
            return 0
        if state != "new":
            raise KitError(f"Unexpected bytes {now} at the patch site: neither the original (596a) nor the patch (0221). Nothing was written.")
        confirm("\nAbout to write the original 2 bytes back (0x437b6fac: 02 21 -> 59 6a).\n"
                "The camera should be in a STILLS mode (dial A, P, S or M), not recording.", a.yes)
        rc, _, _, text = poke(tn, "restore")
        say(text.strip())
        if rc != 0:
            raise KitError(f"the helper stopped with code {rc}. Pull the battery for 10 seconds: that restores stock.")
        rc, state, now, text = poke(tn, "check")
        if state != "orig":
            raise KitError("after the write the site does not read 596a: " + show_state(state, now))
        say("\nDONE: the original bytes are back. The camera's movie mode is stock again.")
    finally:
        tn.close()
    return 0


def cmd_cleanup(a):
    tn = connect(a)
    try:
        for name in ("a7s_poke", PLAN_NAME):
            tn.run(f"{BB} rm {CAM_DIR}/{name}")
        tn.run(f"{BB} rmdir {CAM_DIR}")
        say("Removed the helper and the plan from the camera's RAM disk (the camera's RAM disk is also cleared by a battery pull).")
    finally:
        tn.close()
    return 0


def cmd_selftest(a):
    kit_files_ok()
    for va, skip, want in ANCHORS:
        assert skip == ((va + 0x40000000) & ~3) // 4, f"anchor {va:#x}: dd skip does not match"
        assert len(want) == 40
    for c in (f"{BB} mkdir {CAM_DIR}", f"{CAM_DIR}/a7s_poke apply {CAM_DIR}/{PLAN_NAME}", f"{BB} sha1sum {CAM_DIR}/a7s_poke"):
        assert allowed(c), c
    for c in (f"{BB} rm -rf /", f"{BB} sh -c id", f"{CAM_DIR}/a7s_poke apply /tmp/other.plan", f"{BB} dd if=/dev/mem of=/x bs=4 skip=1 count=1"):
        assert not allowed(c), c
    say(f"Kit files OK (version {VERSION}): helper SHA-256 {TOOL_SHA256[:16]}..., plan = one write at {PATCH_VA:#x}.")
    return 0


COMMANDS = {"check": cmd_check, "apply": cmd_apply, "putback": cmd_putback, "cleanup": cmd_cleanup, "selftest": cmd_selftest}

DRY = {
    "check": ["telnet: uname -a", "telnet: 5 x dd /dev/mem | sha1sum (read-only firmware identity)", "telnet: sha1sum of the staged helper and plan",
              "adb push of the helper and the plan, only if they are not on the RAM disk yet", "telnet: a7s_poke check (read-only)"],
    "apply": ["the same reads as 'check'", "ask you to confirm", "telnet: a7s_poke apply  (the one write: 0x437b6fac 59 6a -> 02 21)", "telnet: a7s_poke check"],
    "putback": ["the same reads as 'check'", "ask you to confirm", "telnet: a7s_poke restore  (0x437b6fac 02 21 -> 59 6a)", "telnet: a7s_poke check"],
    "cleanup": ["telnet: rm the helper and the plan, rmdir the folder (RAM disk only)"],
    "selftest": ["no camera contact"],
}


def write_log(cmd, rc):
    try:
        d = HERE / "logs"
        d.mkdir(exist_ok=True)
        stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        lines = [f"a7s_open_gate {VERSION} {cmd} exit {rc}", ""] + LOG + ["", "telnet commands:"]
        lines += [f"  rc={t['rc']} {t['cmd']}\n      {t['out']!r}" for t in TLOG]
        text = "\n".join(lines)
        host = getattr(write_log, "host", None)
        if host:
            text = text.replace(host, "<camera>")
        (d / f"{stamp}_{cmd}.txt").write_text(text, encoding="utf-8")
    except OSError:
        pass


def main(argv=None):
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="A7S open gate, stage 1 (3:2 window)")
    ap.add_argument("command", choices=sorted(COMMANDS))
    ap.add_argument("--host", default=os.environ.get("A7S_HOST"), help="the camera's IP address (shown on the Tweak Developer tab)")
    ap.add_argument("--adb", help="path to adb (default: ADB variable, ./platform-tools, PATH)")
    ap.add_argument("--telnet-port", type=int, default=TELNET_PORT, help=argparse.SUPPRESS)
    ap.add_argument("--yes", action="store_true", help="do not ask before writing")
    ap.add_argument("--dry-run", action="store_true", help="list what would be done and touch nothing")
    a = ap.parse_args(argv)
    say(f"A7S open gate kit {VERSION}: stage 1 (3:2 window, about 1.185x crop), ILCE-7S firmware 3.20")
    if a.dry_run:
        say(f"DRY RUN '{a.command}': no network, no camera contact. Steps:")
        for s in DRY[a.command]:
            say("  - " + s)
        return 0
    if a.command != "selftest" and not a.host:
        say("ERROR: give the camera's IP address with --host (or set A7S_HOST).")
        return 2
    write_log.host = a.host
    rc = 1
    try:
        rc = COMMANDS[a.command](a)
    except KitError as exc:
        say("\nERROR: " + str(exc))
    except (PermissionError, RuntimeError, OSError, AssertionError) as exc:
        say(f"\nERROR: {type(exc).__name__}: {exc}")
    finally:
        if ACTIVE_ADB is not None:
            ACTIVE_ADB.stop()   # our private adb server only (port 5041)
        if a.command != "selftest":
            write_log(a.command, rc)
    return rc


if __name__ == "__main__":
    sys.exit(main())
