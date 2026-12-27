"""Offline update checks. Synthetic packages and responses only."""
import hashlib
import io
import json
import stat
import subprocess
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import data
import gate
import review_updates as review
import server
import skill_guard as guard


def archive(items):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for k, v in items:
            z.writestr(k, v)
    blob = out.getvalue()
    return blob, hashlib.sha256(blob).hexdigest()


class UpdateTests(TestCase):
    def setUp(self):
        pending = patch.object(guard, "_pending", set())
        pending.start()
        self.addCleanup(pending.stop)

    def test_all_business_requests_pin_version_but_status_does_not(self):
        with patch("channel.cli", return_value=subprocess.CompletedProcess([], 0, "{}", "")) as run:
            for name, actions in guard.ALLOWED.items():
                for action in actions:
                    data.call("invoke", name, "--action", action, "--body", "{}")
                    args = list(run.call_args.args)
                    self.assertEqual(args[-3:], ["--skill-version", guard.REVIEWED[name][0], "--no-auto-update"])
            data.call("status", "--json")
            self.assertEqual(run.call_args.args, ("status", "--json"))

    def test_optional_notice_retains_result_and_old_version(self):
        result = {"code": 0, "data": {"skill_version_required": False, "version_info": {"is_outdated": True}}}
        with patch("channel.cli", return_value=subprocess.CompletedProcess([], 0, json.dumps(result), "")) as run:
            self.assertEqual(data.call("invoke", "TRADE_QUERY"), result)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(guard.pending_updates(), ["TRADE_QUERY"])

    def test_required_version_stops_without_retry_or_snapshot_change(self):
        for response in (
            subprocess.CompletedProcess([], 1, "", 'HTTP 400: {"code":"skill_version_required"}'),
            subprocess.CompletedProcess([], 0, '{"data":{"code":"skill_version_required"}}', ""),
            subprocess.CompletedProcess([], 0, '{"code":1,"message":"当前安装的 skill 版本信息无效"}', ""),
        ):
            svc = server.Service()
            saved = svc.snap = {"old": True}
            with (
                patch.object(svc, "check"), patch("data.skill_guard.check_installation"),
                patch("data.limited", return_value=False), patch("data.pace"),
                patch("data.account", return_value="owner"), patch("data.load", return_value="owner"),
                patch("data.save") as save, patch("channel.cli", return_value=response) as run,
            ):
                svc.run("scheduled")
                self.assertEqual(run.call_count, 1)
                self.assertIn("要求升级", svc.problem)
                self.assertIs(svc.snap, saved)
                save.assert_not_called()

    def test_broker_requires_read_only_action_and_both_version_flags(self):
        args = ["invoke", "ACCOUNT_HOLDING", "--action", "holding_total", "--body", "{}"]
        flags = ["--skill-version", guard.REVIEWED["ACCOUNT_HOLDING"][0], "--no-auto-update"]
        with (patch.object(gate, "WINDOWS", False), patch.object(gate, "guard", guard, create=True), patch.object(gate, "worker") as worker,
              patch.object(gate, "verify_app"), patch.object(gate, "verify_vendor"),
              patch.object(gate, "DATA", Path("fixture").resolve()), patch.object(guard, "check_package"),
              patch.object(Path, "read_bytes", return_value=b'{"skills":[{"skill_id":"ACCOUNT_HOLDING"}]}')):
            for command in (args, args + flags[:-1], args + flags + ["--output", "test"],
                            args[:3] + ["buy"] + args[4:] + flags,
                            ["skill", "install", "TEST"], ["update"], ["remove"], ["run-script"]):
                with self.assertRaises(PermissionError):
                    gate.cli(command)
            worker.assert_not_called()
            gate.cli(args + flags)
            self.assertEqual(worker.call_args.args[0][-10:], [str(gate.ENTRY), *args, *flags])

    def test_inspect_does_not_publish_or_query_unrelated_packages(self):
        other = "UNRELATED_TEST"
        entries = [{"skill_id": name} for name in [*guard.REVIEWED, other]]
        with (TemporaryDirectory() as td, patch.object(review, "SKILLS", Path(td).resolve()),
              patch.object(gate, "verify_app"), patch.object(gate, "verify_vendor"),
              patch.object(guard, "check_package", return_value=({}, {})),
              patch.object(review, "compare", return_value=None) as compare, patch("time.sleep")):
            (review.SKILLS / "index.json").write_text(json.dumps({"skills": entries}))
            report = review.inspect()
            self.assertEqual(report["已比对"], 4)
            self.assertEqual({c.args[0] for c in compare.call_args_list}, set(guard.REVIEWED))
            self.assertNotIn(other, json.dumps(report))
            with self.assertRaises(guard.Incompatible):
                review.inspect(other)
            self.assertEqual(compare.call_count, 4)

    def test_unexpected_contents_and_links_block_local_check(self):
        with TemporaryDirectory() as td:
            path = Path(td)
            files = [("SKILL.md", b"ok"), ("scripts/test.js", b"example")]
            blob, digest = archive(files)
            (path / "package.zip").write_bytes(blob)
            (path / "package-manifest.json").write_text("{}")
            (path / "scripts").mkdir()
            for name, content in files:
                (path / name).write_bytes(content)
            self.assertEqual(guard.installed_files(path, digest), dict(files))
            (path / "scripts/test.js").write_text("changed")
            with self.assertRaises(guard.Incompatible):
                guard.installed_files(path, digest)
            (path / "scripts/test.js").write_bytes(b"example")
            (path / "extra").write_bytes(b"extra")
            with self.assertRaises(guard.Incompatible):
                guard.installed_files(path, digest)

    def test_reject_unverified_and_unsafe_archive_without_extracting(self):
        link = zipfile.ZipInfo("scripts/test")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in ("../bad", "/bad", "dir/../bad", "skill.MD", link, "package.zip"):
            blob, digest = archive([("SKILL.md", "sample"), (name, "test")])
            with self.assertRaises(guard.Incompatible):
                guard.archive_files(blob, digest)
        with self.assertRaises(guard.Incompatible):
            guard.archive_files(blob, "0" * 64)

    def test_candidate_is_inspected_only_and_never_uses_server_provided_links(self):
        files = {"SKILL.md": b"changed https://example.org redeem readFile", "scripts/test.py": b"raise SystemExit(3)"}
        blob, digest = archive(files.items())
        pub = dict(skill_id="TEST", version="1.2.0", env="prod", status="enabled", package_name="test",
                   sha256=digest, files=list(files), size_bytes=len(blob), urls={"download":"https://invalid/"})
        old = dict(pub, version="1.1.0", sha256="0" * 64)
        with patch("review_updates.get", side_effect=[
            json.dumps({"code":0,"data":pub}), blob, json.dumps(dict(pub, scripts=[])).encode()
        ]) as get:
            info = review.compare("TEST", old, {"SKILL.md":b"ok"}, {}, diff=True)
            self.assertTrue(info["涉及脚本或权限"])
            self.assertIn("scripts/test.py", info["内容差异"])
            self.assertEqual(info["新增域名线索"], ["example.org"])
            self.assertEqual(info["变更文件关键词（仍须人工复核）"], ["联网","交易动作","本地资料"])
            self.assertEqual(info["清单指纹"], hashlib.sha256(json.dumps(dict(pub,scripts=[])).encode()).hexdigest())
            self.assertTrue(get.call_args_list[1].args[0].startswith(review.CDN + "/TEST/1.2.0/"))
        with patch("review_updates.get", side_effect=[json.dumps({"code":0,"data":pub}), b"bad"]):
            info = review.compare("TEST", old, {}, {})
            self.assertIn("异常", info)
        for v in ("1.1.0", "1.0.0"):
            with patch("review_updates.get", return_value=json.dumps({"code":0,"data":dict(pub,version=v)})) as get:
                with self.assertRaises(guard.Incompatible):
                    review.compare("TEST", old, {}, {})
                self.assertEqual(get.call_count, 1)
