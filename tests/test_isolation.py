"""Offline tests. No personal files, live Keychain access, or Internet requests."""
import hashlib
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import patch

import gate
import skill_guard


class Permissions(TestCase):
    def test_hash_extra_file_change_missing_and_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            file = root / "file"
            file.write_bytes(b"sample")
            pins = {"file": hashlib.sha256(b"sample").hexdigest()}
            gate.verify_tree(root, pins)
            extra = root / "extra"
            extra.write_bytes(b"sample")
            with self.assertRaises(PermissionError):
                gate.verify_tree(root, pins)
            extra.unlink()
            file.write_bytes(b"mutated")
            with self.assertRaises(PermissionError):
                gate.verify_tree(root, pins)
            file.unlink()
            with self.assertRaises(PermissionError):
                gate.verify_tree(root, pins)
            try:
                file.symlink_to("elsewhere")
            except OSError as exc:
                if getattr(exc, "winerror", None) == 1314:
                    return  # Non-developer Windows users cannot create symlinks.
                raise
            with self.assertRaises(PermissionError):
                gate.verify_tree(root, pins)

    def test_bad_destinations_and_headers_fail_before_connection(self):
        with patch("http.client.HTTPSConnection") as connect:
            for url in ("http://www.sse.com.cn/disclosure/dealinstruc/closed/",
                        gate.INVOKE + "?other=1", "https://example.invalid/route" + "/more",
                        "https://example.invalid/", "https://127.0.0.1:18373/",
                        "https://fundf10.eastmoney.com/jjfl_000001.html?extra",
                        "https://skills-api.tiantianfunds.com.invalid/"):
                with self.assertRaises(PermissionError):
                    gate.https(url)
            for header in ({"Host":"x"}, {"X-Nonce":"test\nvalue"}, {"Proxy-Authorization":"test"}):
                with self.assertRaises(PermissionError):
                    gate.https(gate.INVOKE, "POST", header, b"{}")
            with self.assertRaises(PermissionError):
                gate.dashboard_request({"op":"public","url":"https://example.invalid/route"})
            connect.assert_not_called()

    def test_no_redirects_and_response_limits(self):
        with patch("http.client.HTTPSConnection") as connect:
            response = connect.return_value.getresponse.return_value.__enter__.return_value
            response.status = 302
            with self.assertRaises(PermissionError):
                gate.https(gate.CALENDAR)
            self.assertEqual(connect.call_count, 1)
            response.status = 200
            response.read.return_value = b"x" * (3 * 1024 * 1024 + 1)
            with self.assertRaises(PermissionError):
                gate.https(gate.CALENDAR)
            response.read.return_value = b"data"
            self.assertEqual(gate.https("https://fundf10.eastmoney.com/jjfl_123456.html"), (200,b"data"))

    def test_only_scoped_keychain_and_explicit_login(self):
        with patch("gate.subprocess.run") as run:
            for service in ("other", "com.ttfund.ttskill.base"):
                with self.assertRaises(PermissionError):
                    gate.keychain("status",["find-generic-password","-s",service,"-a","other","-w"])
            with self.assertRaises(PermissionError):
                gate.keychain("invoke", ["delete-generic-password"])
            with self.assertRaises(PermissionError):
                gate.login_page("https://example.invalid/")
            run.assert_not_called()

    def test_dashboard_operations_restricted(self):
        with (patch.object(gate, "verify_app"), patch.object(gate, "verify_vendor", return_value={
                  "ACCOUNT_HOLDING": {"version":"1.2.7"}}),
              patch.object(gate, "guard",skill_guard,create=True), patch("gate.worker") as run):
            for args in (["logout"], ["status","--gateway","https://example.invalid"],
                         ["run-script","TEST","test"], ["login","--port","9999"],
                         ["invoke","ACCOUNT_HOLDING","--action","buy","--skill-version","1.2.7"],
                         ["invoke","ACCOUNT_HOLDING","--action","holding_list","--skill-version","0.0.1"],
                         ["agent-entry","refresh"], ["invoke","TEST","--output","/tmp/unexpected"]):
                with self.assertRaises(PermissionError):
                    gate.cli(args)
            run.assert_not_called()

    def test_broker_rejects_unapproved_signed_destination(self):
        def fake_worker(command, dispatch, **kwargs):
            with self.assertRaises(PermissionError):
                dispatch(dict(op="open",args=["https://example.invalid/"]))
            with self.assertRaises(PermissionError):
                dispatch(dict(op="https",url=gate.INVOKE,method="POST",headers={},body="e30="))
        with (patch.object(gate,"WINDOWS",False), patch.object(gate,"verify_app"), patch.object(gate,"verify_vendor"),
              patch.object(gate,"sandbox",return_value=[]),patch.object(gate,"worker",side_effect=fake_worker),
              patch.object(gate,"https") as request):
            gate.cli(["status","--json"])
            request.assert_not_called()


@skipUnless(sys.platform == "darwin" and shutil.which("node") and Path("/usr/bin/sandbox-exec").is_file(), "requires macOS sandbox-exec and Node.js")
class MacSandbox(TestCase):
    def test_kernel_blocks_private_file_and_direct_connection(self):
        # This temporary marker is outside both workers' permitted roots.
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td).resolve()
            marker = tmp / "sample-private"
            marker.write_text("untouched")
            js = """
const fs=require('fs'), net=require('net');
const name=process.argv[1];
for (const attempt of [()=>fs.readFileSync(name),()=>fs.writeFileSync(name,'changed')]) {
    try { attempt(); process.exit(4); } catch(e){ if(e.code!=='EPERM') throw e; }
}
const socket=net.connect({host:'127.0.0.1',port:18373});
socket.once('connect',()=>process.exit(5));
socket.once('error',err=>{if(err.code!=='EPERM')process.exit(6);});
"""
            py = """
import sys, socket, sqlite3
for mode in ('r','w'):
    try: open(sys.argv[1], mode).close()
    except PermissionError: pass
    else: raise RuntimeError('unexpected access')
try: socket.create_connection(('127.0.0.1',18373),timeout=1)
except PermissionError: pass
else: raise RuntimeError('unexpected outbound access')
db=sqlite3.connect(sys.argv[2])
db.execute("CREATE TABLE fixture(x)")
db.close()
"""
            db = tmp / "account.sqlite3"
            bundle = tmp / "Test Runtime"
            (bundle / "bin").mkdir(parents=True)
            node = bundle / "node"
            shutil.copyfile(shutil.which("node"), node)
            node.chmod(0o700)
            launcher = bundle / "bin/ttskill"
            launcher.write_text("""#!/bin/sh
target="$(readlink "$0")"
dir="$(dirname "$target")"
exec "$dir/../node" "$@"
""")
            launcher.chmod(0o700)
            entry = tmp / "entry"
            entry.symlink_to(launcher)
            with patch.multiple(gate, ENTRY=entry, NODE=node, BUNDLE=bundle, DATA=tmp / "data"):
                for login in (False, True):
                    command = gate.sandbox("node", login=login) + ["-e", js, str(marker)]
                    result = gate.worker(command, lambda _: None, cwd=bundle, timeout=10, relay=True)
                    self.assertEqual(result["status"], 0, result["stderr"])
            command = gate.sandbox("dashboard",database=db)+["-ISB","-c",py,str(marker),str(db)]
            result = gate.worker(command,lambda _:None,cwd=gate.APP,timeout=5)
            self.assertEqual(result["status"], 0, result["stderr"])
            self.assertEqual(marker.read_text(), "untouched")
