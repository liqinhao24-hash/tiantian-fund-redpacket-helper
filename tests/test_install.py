"""Exercise staging and rollback without LaunchAgents or any account access."""

import plistlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import call, patch

import gate
import install_guard as installer


class InstallTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.app = self.base / "app"
        self.stage = self.base / "staged"
        self.plist = self.base / "demo.plist"
        self.job = self.base / "job.plist"
        targets = patch.multiple(installer, BASE=self.base, APP=self.app, PLIST=self.plist)
        targets.start()
        self.addCleanup(targets.stop)

    def test_only_reviewed_runtime_files_are_staged(self):
        installer.stage(self.stage)
        contents = {p.relative_to(self.stage).as_posix() for p in self.stage.rglob("*") if p.is_file()}
        self.assertEqual(contents, gate.RUNTIME | {"guard/app.json"})
        if not gate.WINDOWS:
            self.assertTrue(all((self.stage / p).stat().st_mode & 0o077 == 0 for p in contents))
        self.assertNotIn("package_inventory.json", contents)
        self.assertFalse(any(p.endswith((".log", ".sqlite3", ".zip", ".sh")) for p in contents))
        with patch.multiple(gate, ROOT=self.base, APP=self.stage, GUARD=self.stage / "guard"):
            gate.verify_app()
            (self.stage / "web/app.js").write_text("changed")
            with self.assertRaises(PermissionError):
                gate.verify_app()

    def test_activation_failure_restores_program_and_job_without_moving_data(self):
        self.app.mkdir()
        (self.app / "code").write_text("old")
        self.plist.write_bytes(plistlib.dumps(dict(Label=installer.LABEL, WorkingDirectory=str(self.app))))
        old = self.plist.read_bytes()
        db = self.base / "account.sqlite3"
        db.write_bytes(b"untouched")
        self.stage.mkdir()
        (self.stage / "code").write_text("new")
        self.job.write_bytes(b"new")
        with (patch.object(installer, "ctl", return_value=0) as ctl,
              patch.object(installer, "start", side_effect=[RuntimeError("test"), None]) as start):
            with self.assertRaises(RuntimeError):
                installer.activate(self.stage, self.job)
        self.assertEqual(start.call_count, 2)
        self.assertIn(call("bootout", installer.SERVICE), ctl.call_args_list)
        self.assertEqual((self.app / "code").read_text(), "old")
        self.assertEqual(self.plist.read_bytes(), old)
        self.assertEqual(db.read_bytes(), b"untouched")

    def test_custom_cli_entry_is_never_replaced_or_bypassed(self):
        other = self.base / "custom"
        other.write_text("placeholder")
        entry = self.base / "entry"
        if gate.WINDOWS:
            entry.write_text("custom launcher")
        else:
            entry.symlink_to(other)
        with (patch.object(gate, "ENTRY", entry), patch.object(gate, "verify_app"),
              patch.object(gate, "worker") as run, self.assertRaises(PermissionError)):
            gate.cli(["--version"])
        run.assert_not_called()
        if gate.WINDOWS:
            self.assertEqual(entry.read_text(), "custom launcher")
        else:
            self.assertEqual(entry.readlink(), other)
