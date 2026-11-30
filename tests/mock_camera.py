"""A stand-in for the A7S's telnet root shell, enough to run a7s_open_gate.py against. No camera needed.

It answers only the commands the kit is allowed to send, keeps a fake RAM disk and a fake patch site, and behaves like the
camera's shell in the ways the runner depends on: it echoes each command (optionally wrapped at N columns, as the camera did),
ends every answer with the prompt "/ # ", and reports exit codes through `echo <token> $?`.
The helper's own behaviour (check / apply / restore, exit codes 0 and 3) follows tool/a7s_poke.c.
"""
import hashlib
import re
import socket
import threading


class MockCamera:
    def __init__(self, mod, patched=False, site=None, bad_anchor=None, wrap=None, fail_apply_rc=None):
        self.mod = mod
        self.files = {}
        self.dir_exists = False
        self.site = bytes.fromhex("0221" if patched else "596a") if site is None else site
        self.anchor = {skip: sha1 for _, skip, sha1 in mod.ANCHORS}
        if bad_anchor is not None:
            self.anchor[mod.ANCHORS[bad_anchor][1]] = "0" * 40
        self.wrap = wrap
        self.fail_apply_rc = fail_apply_rc
        self.cmds = []
        self.connections = 0
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(4)
        self.srv.settimeout(0.2)
        self.port = self.srv.getsockname()[1]
        self.stop_flag = False
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def close(self):
        self.stop_flag = True
        self.thread.join(2)
        self.srv.close()

    def serve(self):
        while not self.stop_flag:
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.connections += 1
            try:
                self.session(conn)
            except OSError:
                pass
            finally:
                conn.close()

    def session(self, conn):
        conn.settimeout(0.2)
        conn.sendall(b"\xff\xfd\x18\r\n/ # ")      # a telnet option request, then the root prompt
        buf, last_rc = b"", 0
        while not self.stop_flag:
            try:
                d = conn.recv(4096)
            except socket.timeout:
                continue
            if not d:
                return
            buf += d
            while b"\r\n" in buf:
                line, buf = buf.split(b"\r\n", 1)
                line = re.sub(rb"\xff[\xfb-\xfe].", b"", line).decode("ascii")
                if line == "exit":
                    return
                echo = line
                if self.wrap:
                    echo = "\r\n".join(line[i:i + self.wrap] for i in range(0, len(line), self.wrap))
                m = re.fullmatch(r"echo (A7SOG_[0-9a-f]+) \$\?", line)
                if m:
                    out, rc = f"{m.group(1)} {last_rc}", 0
                else:
                    self.cmds.append(line)
                    out, rc = self.execute(line)
                    last_rc = rc
                conn.sendall((echo + "\r\n" + (out + "\r\n" if out else "") + "/ # ").encode("ascii"))

    # --------------------------------------------------------------- the shell
    def execute(self, line):
        bb, d = "/bin/busybox", self.mod.CAM_DIR
        if line == f"{bb} uname -a":
            return "Linux localhost 3.0.8 #1 SMP PREEMPT armv7l GNU/Linux", 0
        m = re.fullmatch(rf"{bb} dd if=/dev/mem bs=4 skip=(\d+) count=16 2>/dev/null \| {bb} sha1sum", line)
        if m:
            sha = self.anchor.get(int(m.group(1)))
            return (f"{sha}  -", 0) if sha else ("", 1)
        if line == f"{bb} mkdir {d}":
            if self.dir_exists:
                return f"mkdir: can't create directory '{d}': File exists", 1
            self.dir_exists = True
            return "", 0
        if line == f"{bb} chmod 777 {d}":
            return ("", 0) if self.dir_exists else ("chmod: No such file or directory", 1)
        m = re.fullmatch(rf"{bb} sha1sum {re.escape(d)}/(\S+)", line)
        if m:
            data = self.files.get(m.group(1))
            if data is None:
                return f"sha1sum: can't open '{d}/{m.group(1)}': No such file or directory", 1
            return f"{hashlib.sha1(data).hexdigest()}  {d}/{m.group(1)}", 0
        m = re.fullmatch(rf"{re.escape(d)}/a7s_poke (apply|restore|check) {re.escape(d)}/(\S+)", line)
        if m:
            return self.poke(m.group(1), m.group(2))
        m = re.fullmatch(rf"{bb} rm {re.escape(d)}/(\S+)", line)
        if m:
            return ("", 0) if self.files.pop(m.group(1), None) is not None else ("rm: can't remove: No such file", 1)
        if line == f"{bb} rmdir {d}":
            self.dir_exists = False
            return "", 0
        return f"sh: {line.split()[0]}: not found", 127

    def poke(self, mode, plan_name):
        if "a7s_poke" not in self.files or plan_name not in self.files:
            return "sh: not found", 127
        writes = [l.split() for l in self.files[plan_name].decode("ascii").splitlines() if l.strip() and not l.lstrip().startswith("#")]
        assert len(writes) == 1 and writes[0][0] == "w"
        _, va, orig, new = writes[0]
        orig, new = bytes.fromhex(orig), bytes.fromhex(new)
        va = int(va, 16)
        state = "orig" if self.site == orig else "new" if self.site == new else "OTHER"
        line = f"0x{va:08x} now={self.site.hex()} [{state}]"
        if mode == "check":
            return line, 0
        want = orig if mode == "apply" else new
        if self.site != want:
            return line + "\r\na7s_poke: precondition mismatch: nothing written", 3
        if mode == "apply" and self.fail_apply_rc:
            return line + "\r\nreadback mismatch; rolling back", self.fail_apply_rc
        self.site = new if mode == "apply" else orig
        return line + "\r\n" + ("APPLIED" if mode == "apply" else "RESTORED") + " 0x00000001 locations", 0


class FakeAdb:
    """Stands in for the Adb class: 'pushes' a file into the mock's RAM disk."""
    instances = []
    mock = None

    def __init__(self, host, exe=None, port=5555):
        self.pushed = []
        self.stopped = False
        FakeAdb.instances.append(self)

    def push(self, src, name):
        from pathlib import Path
        self.pushed.append(name)
        FakeAdb.mock.files[name] = Path(src).read_bytes()

    def stop(self):
        self.stopped = True
