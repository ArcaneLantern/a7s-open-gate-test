"""Offline tests for a7s_open_gate.py against a mock camera (no camera, no adb, no network beyond loopback).

    python -m unittest discover -s tests -v
"""
import contextlib
import io
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import a7s_open_gate as kit            # noqa: E402
from mock_camera import FakeAdb, MockCamera   # noqa: E402


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.real_adb = kit.Adb
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(kit, "HERE", Path(self.tmp.name)), mock.patch.object(kit, "Adb", FakeAdb)]
        for p in self.patches:
            p.start()
        FakeAdb.instances.clear()
        kit.LOG.clear()
        kit.TLOG.clear()
        kit.ACTIVE_ADB = None
        self.cams = []

    def tearDown(self):
        for p in self.patches:
            p.stop()
        for c in self.cams:
            c.close()
        self.tmp.cleanup()

    def camera(self, **kw):
        cam = MockCamera(kit, **kw)
        FakeAdb.mock = cam
        self.cams.append(cam)
        return cam

    def run_kit(self, command, cam, *extra):
        argv = [command, "--host", "127.0.0.1", "--telnet-port", str(cam.port)] + list(extra)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = kit.main(argv)
        kit.ACTIVE_ADB = None
        return rc, buf.getvalue()

    def sent(self, cam, needle):
        return [c for c in cam.cmds if needle in c]

    # ------------------------------------------------------------ happy paths
    def test_selftest(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(kit.main(["selftest"]), 0)

    def test_check_stock_writes_nothing_and_pushes_both_files(self):
        cam = self.camera()
        rc, out = self.run_kit("check", cam)
        self.assertEqual(rc, 0, out)
        self.assertEqual(cam.site, bytes.fromhex("596a"))
        self.assertEqual(sorted(FakeAdb.instances[0].pushed), ["a7s_aspect32.plan", "a7s_poke"])
        self.assertEqual(self.sent(cam, " apply "), [])
        self.assertEqual(self.sent(cam, " restore "), [])
        self.assertIn("NOT applied", out)
        self.assertTrue(FakeAdb.instances[0].stopped)

    def test_apply_putback_roundtrip(self):
        cam = self.camera()
        rc, out = self.run_kit("apply", cam, "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(cam.site, bytes.fromhex("0221"))
        self.assertIn("DONE: the patch is applied", out)
        self.assertEqual(len(self.sent(cam, " apply ")), 1)
        # second apply: already applied, no write, and no adb because the files are still on the RAM disk
        n_adb = len(FakeAdb.instances)
        rc, out = self.run_kit("apply", cam, "--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("already applied", out)
        self.assertEqual(len(self.sent(cam, " apply ")), 1)
        self.assertEqual(len(FakeAdb.instances), n_adb)
        rc, out = self.run_kit("putback", cam, "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(cam.site, bytes.fromhex("596a"))
        rc, out = self.run_kit("putback", cam, "--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("Nothing to put back", out)
        self.assertEqual(len(self.sent(cam, " restore ")), 1)

    def test_wrapped_echo_like_the_camera(self):
        cam = self.camera(wrap=40)
        rc, out = self.run_kit("apply", cam, "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(cam.site, bytes.fromhex("0221"))

    def test_cleanup_removes_files(self):
        cam = self.camera()
        self.run_kit("check", cam)
        self.assertEqual(len(cam.files), 2)
        rc, out = self.run_kit("cleanup", cam)
        self.assertEqual(rc, 0, out)
        self.assertEqual(cam.files, {})
        self.assertFalse(cam.dir_exists)

    def test_stale_file_on_ram_disk_is_replaced(self):
        cam = self.camera()
        cam.dir_exists = True
        cam.files["a7s_poke"] = b"old helper"
        rc, out = self.run_kit("check", cam)
        self.assertEqual(rc, 0, out)
        self.assertEqual(cam.files["a7s_poke"], kit.TOOL.read_bytes())

    # ------------------------------------------------------------ refusals: nothing may be written
    def test_wrong_firmware_stops_before_anything_is_staged(self):
        for i in range(len(kit.ANCHORS)):
            cam = self.camera(bad_anchor=i)
            rc, out = self.run_kit("apply", cam, "--yes")
            self.assertEqual(rc, 1)
            self.assertIn("does not match firmware 3.20", out)
            self.assertEqual(cam.site, bytes.fromhex("596a"))
            self.assertEqual(self.sent(cam, "mkdir"), [])
            self.assertEqual(self.sent(cam, "a7s_poke"), [])
            self.assertEqual(cam.files, {})

    def test_unexpected_bytes_refuse_apply_and_putback(self):
        for cmd in ("apply", "putback"):
            cam = self.camera(site=bytes.fromhex("1234"))
            rc, out = self.run_kit(cmd, cam, "--yes")
            self.assertEqual(rc, 1, out)
            self.assertIn("Unexpected bytes 1234", out)
            self.assertEqual(cam.site, bytes.fromhex("1234"))
            self.assertEqual(self.sent(cam, " apply "), [])
            self.assertEqual(self.sent(cam, " restore "), [])

    def test_helper_failure_is_reported(self):
        cam = self.camera(fail_apply_rc=4)
        rc, out = self.run_kit("apply", cam, "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("code 4", out)
        self.assertIn("pull the battery", out)

    def test_no_answer_no_write(self):
        cam = self.camera()
        with mock.patch.object(sys, "stdin", io.StringIO("")):
            rc, out = self.run_kit("apply", cam)
        self.assertEqual(rc, 1)
        self.assertIn("pass --yes", out)
        self.assertEqual(self.sent(cam, " apply "), [])
        self.assertEqual(cam.site, bytes.fromhex("596a"))

    def test_answer_no_means_no_write(self):
        cam = self.camera()
        tty = mock.Mock()
        tty.isatty.return_value = True
        with mock.patch.object(sys, "stdin", tty), mock.patch("builtins.input", return_value="no"):
            rc, out = self.run_kit("apply", cam)
        self.assertEqual(rc, 1)
        self.assertEqual(self.sent(cam, " apply "), [])
        self.assertEqual(cam.site, bytes.fromhex("596a"))

    def test_tampered_plan_is_refused_before_any_connection(self):
        cam = self.camera()
        bad = Path(self.tmp.name) / "bad.plan"
        bad.write_text("w 0x43541000 0000 0101\n")
        with mock.patch.object(kit, "PLAN", bad):
            rc, out = self.run_kit("apply", cam, "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("does not hold exactly the one write", out)
        self.assertEqual(cam.connections, 0)

    def test_tampered_helper_is_refused_before_any_connection(self):
        cam = self.camera()
        with mock.patch.object(kit, "TOOL_SHA256", "0" * 64):
            rc, out = self.run_kit("apply", cam, "--yes")
        self.assertEqual(rc, 1)
        self.assertIn("not the file this kit was released with", out)
        self.assertEqual(cam.connections, 0)

    def test_unreachable_camera_gives_the_hint(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = kit.main(["check", "--host", "127.0.0.1", "--telnet-port", str(port)])
        self.assertEqual(rc, 1)
        self.assertIn("cannot reach the camera", buf.getvalue())
        self.assertIn("Enable Telnet", buf.getvalue())

    def test_missing_host(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("A7S_HOST", None)
            rc = kit.main(["apply"])
        self.assertEqual(rc, 2)

    def test_dry_run_touches_nothing(self):
        cam = self.camera()
        rc, out = self.run_kit("apply", cam, "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("DRY RUN", out)
        self.assertEqual(cam.connections, 0)

    # ------------------------------------------------------------ the allow-list
    def test_allowlist_refuses_everything_else(self):
        cam = self.camera()
        tn = kit.Telnet("127.0.0.1", cam.port, [])
        try:
            for bad in ("/bin/busybox rm -rf /", "/bin/busybox sh -c id", "/bin/busybox cat /setting/Backup.bin",
                        f"{kit.CAM_DIR}/a7s_poke apply /tmp/x.plan", "/bin/busybox dd if=/dev/zero of=/dev/mem",
                        "/bin/busybox dd if=/dev/mem bs=4 skip=1 count=16 2>/dev/null | /bin/busybox sha1sum"):
                with self.assertRaises(PermissionError):
                    tn.run(bad)
        finally:
            tn.close()
        self.assertEqual(cam.cmds, [])

    # ------------------------------------------------------------ adb command lines
    def test_adb_command_lines(self):
        exe = Path(self.tmp.name) / "adb"
        exe.write_text("")
        calls = []

        def fake_run(args, **kw):
            calls.append((args, kw))
            return subprocess.CompletedProcess(args, 0, b"", b"")

        with mock.patch.object(kit, "Adb", self.real_adb), mock.patch.object(subprocess, "run", fake_run):
            adb = kit.Adb("192.0.2.7", str(exe))
            adb.push(Path(kit.TOOL), "a7s_poke")
            adb.stop()
        flat = [c[0] for c in calls]
        self.assertTrue(all(a[0] == str(exe) and a[1:3] == ["-P", "5041"] for a in flat))
        self.assertIn([str(exe), "-P", "5041", "connect", "192.0.2.7:5555"], flat)
        self.assertIn([str(exe), "-P", "5041", "-s", "192.0.2.7:5555", "push", str(kit.TOOL), "/mnt/wv_cache/a7s_opengate/a7s_poke"], flat)
        self.assertIn([str(exe), "-P", "5041", "-s", "192.0.2.7:5555", "shell", "chmod 700 /mnt/wv_cache/a7s_opengate/a7s_poke"], flat)
        self.assertIn([str(exe), "-P", "5041", "kill-server"], flat)
        env = calls[0][1]["env"]
        self.assertTrue(env["ANDROID_USER_HOME"].startswith(self.tmp.name))   # keys stay out of the user's own adb home

    def test_log_does_not_keep_the_camera_address(self):
        cam = self.camera()
        self.run_kit("check", cam)
        logs = list((Path(self.tmp.name) / "logs").glob("*_check.txt"))
        self.assertEqual(len(logs), 1)
        text = logs[0].read_text(encoding="utf-8")
        self.assertNotIn("127.0.0.1", text)
        self.assertIn("a7s_poke check", text)


if __name__ == "__main__":
    unittest.main()
