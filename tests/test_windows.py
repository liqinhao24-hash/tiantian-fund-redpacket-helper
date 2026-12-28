"""Offline contract checks, with a native smoke test only on supported Windows hosts."""
import base64
from contextlib import ExitStack
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Thread
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from urllib.parse import urlencode

import gate
import install
import review_updates
import win_live as live
import win_native as native
from win_rpc import Endpoint


def login_url():
    params = dict(client_name="fixture", client_version="0.1.2", platform="win32",
                  machine_name="demo", machine_id="demo", device_public_key="sample",
                  callback_url="http://127.0.0.1:8765/callback?state=" + "s" * 24,
                  sign_algorithm="ed25519", callback_payload="session", token_exchange="cli_signed",
                  local_callback_timeout_seconds="300", local_callback_expires_at="demo")
    return gate.LOGIN + "?" + urlencode(params)


class WindowsChecks(TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "测试 项目"
        self.root.mkdir()

    def test_launcher_and_inventory_are_pinned(self):
        wrapper = self.root / "ttskill.cmd"
        lines = ["@echo off", r'set "TT_SKILL_BASE_DIR=%~dp0..\ttskill-base-win32-x64-0.1.2"',
                 r'"%TT_SKILL_BASE_DIR%\bin\ttskill.cmd" %*']
        for sep in ("\n", "\r\n"):
            wrapper.write_bytes(sep.join(lines).encode())
            self.assertTrue(live.check_entry(wrapper))
        wrapper.write_bytes(("\n".join(lines) + "\necho custom").encode())
        self.assertFalse(live.check_entry(wrapper))
        pins = json.loads((gate.GUARD / "vendor-win.json").read_bytes())
        self.assertEqual(len(pins), 31)
        self.assertTrue({"bin/ttskill.js", "bin/ttskill.cmd", "runtime/node.exe"} <= pins.keys())
        self.assertTrue(all(len(d) == 64 for d in pins.values()))

    def test_setup_check_and_stop_never_install(self):
        with (patch("install.subprocess.call", return_value=0) as call,
              patch("install.activate") as activate, patch("install.startup") as startup,
              patch("win_native.stop_installed") as stop):
            self.assertEqual(install.setup_windows("--check"), 0)
            self.assertEqual(call.call_args.args[0][-1], "check")
            startup.assert_not_called()
            stop.assert_not_called()
            install.setup_windows("--stop")
            startup.assert_not_called()
            install.setup_windows("--disable")
            startup.assert_called_once_with(None)
            activate.assert_not_called()

    def test_failed_windows_start_rolls_back_only_our_app(self):
        app = self.root / "app"
        staged = self.root / "staged"
        install.install_guard.stage(app)
        staged.mkdir()
        (staged / "new").write_bytes(b"new")
        state = self.root / "state"
        state.mkdir()
        db = state / "account.sqlite3"
        db.write_bytes(b"untouched")
        with (patch.multiple(install, ROOT=self.root, APP=app),
              patch.object(install, "startup", return_value="previous") as startup,
              patch.object(install, "windows_command", return_value="program"),
              patch.object(install, "start", side_effect=[RuntimeError("failed"), None]) as start,
              patch.object(native, "stop_installed", return_value=True), patch("install.socket.socket")):
            with self.assertRaises(RuntimeError):
                install.activate(staged)
            self.assertEqual(start.call_count, 2)
            startup.assert_called_with("previous")
        self.assertTrue((app / "gate.py").is_file())
        self.assertTrue((staged / "new").is_file())
        self.assertEqual(db.read_bytes(), b"untouched")

    def test_review_uses_public_endpoint_only(self):
        with (patch.object(gate, "WINDOWS", True), patch("http.client.HTTPSConnection") as conn,
              patch("subprocess.check_output") as curl):
            response = conn.return_value.getresponse.return_value.__enter__.return_value
            response.status, response.read.return_value = 200, b"{}"
            url = review_updates.API + "?env=prod&skill_id=TRADE_QUERY"
            self.assertEqual(review_updates.get(url), b"{}")
            for code, content in ((302, b""), (200, b"large")):
                response.status, response.read.return_value = code, content
                with self.assertRaises(gate.guard.Incompatible):
                    review_updates.get(url, 2)
            with self.assertRaises(gate.guard.Incompatible):
                review_updates.get(gate.INVOKE)
            curl.assert_not_called()

    def test_credentials_are_scoped_and_only_saved_after_success(self):
        directory = self.root / "auth/secure"
        directory.mkdir(parents=True)
        original = base64.b64encode(b"mock")
        (directory / "token.dpapi").write_bytes(original)
        for mode in ("--version", "skill"):
            self.assertEqual(live.Records(mode, directory).original, {})
        with patch.object(native, "dpapi", return_value=b"{}") as dpapi:
            reader = live.Records("status", directory)
            for action, value in (("unprotect", "arbitrary"), ("protect", "{}")):
                with self.assertRaises(PermissionError):
                    reader.transform(action, value)
            dpapi.assert_not_called()
            self.assertEqual(reader.transform("unprotect", original.decode()), "{}")
            dpapi.assert_called_once_with(b"mock", protect=False)
            login = live.Records("login", directory)
            callback = {"session_id": "demo", "device_code": "sample"}
            fixture = {"access_token": "fixture"}
            payload = json.dumps({**fixture, **callback})
            with self.assertRaises(PermissionError):
                login.transform("protect", payload)
            reply = base64.b64encode(json.dumps({"data":fixture}).encode()).decode()
            login.authorize(callback, {"status":200, "body":reply})
            for key in ("session_id", "device_code", "access_token"):
                with self.assertRaises(PermissionError):
                    login.transform("protect", json.dumps({**json.loads(payload), key:"changed"}))
            protected = login.transform("protect", payload).encode()
            scratch = self.root / "scratch"
            scratch.mkdir()
            (scratch / "token.dpapi").write_bytes(b"changed")
            with self.assertRaises(PermissionError):
                login.commit(scratch)
            self.assertEqual((directory / "token.dpapi").read_bytes(), original)
            (scratch / "token.dpapi").write_bytes(protected)
            login.commit(scratch)
            self.assertEqual((directory / "token.dpapi").read_bytes().strip(), protected)

    def test_callback_only_accepts_approved_page_and_state(self):
        self.assertTrue(gate.login_callback(login_url()).endswith("s" * 24))
        with self.assertRaises(PermissionError):
            gate.login_callback(login_url().replace("8765", "9999"))
        with live.Receiver(("127.0.0.1", 0), live.Callback) as server:
            server.expected_host = "127.0.0.1:" + str(server.server_port)
            server.expected_path = "/callback?state=" + "s" * 24
            tx = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            tx.start()
            try:
                for method, origin, path, status in (
                    ("POST", "https://example.invalid", server.expected_path, 403),
                    ("POST", live.ORIGIN, "/callback", 403),
                    ("OPTIONS", live.ORIGIN, server.expected_path, 204),
                    ("POST", live.ORIGIN, server.expected_path, 200),
                ):
                    connection = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
                    body = json.dumps(dict(sessionId="sample", deviceCode="test", extra="drop"))
                    connection.request(method, path, body, {"Origin": origin})
                    with connection.getresponse() as response:
                        self.assertEqual(response.status, status)
                    connection.close()
                    if status != 200:
                        self.assertIsNone(server.result)
                self.assertEqual(server.result, {"session_id": "sample", "device_code": "test"})
            finally:
                server.shutdown()
                tx.join(2)

    def test_login_rejects_mismatched_session_and_discards_output(self):
        transport = Mock()
        session = live.Session("login", transport, live.Records("login", self.root / "auth/secure"))
        session.handle(dict(op="output", name="stdout", text="private"))
        self.assertFalse(session.out["stdout"])
        session.callback = dict(session_id="test", device_code="a")
        with self.assertRaises(PermissionError):
            session.handle(dict(op="https", body=base64.b64encode(b"{}")))
        transport.assert_not_called()

    def test_rejected_login_cannot_save_even_a_staged_device_key(self):
        folder = self.root / "auth/secure"
        records = live.Records("login", folder)
        response = {"status": 403, "body": "e30="}
        session = live.Session("login", lambda msg: response, records)
        session.callback = {"session_id": "example", "device_code": "sample"}
        with patch.object(native, "dpapi", return_value=b"test"):
            device = {"device_public_key": "sample", "device_private_key_pem": "synthetic"}
            cipher = records.transform("protect", json.dumps(device))
            (self.root / "device-key.dpapi").write_bytes(cipher.encode())
            body = base64.b64encode(json.dumps(session.callback).encode()).decode()
            self.assertEqual(session.handle(dict(op="https", body=body)), response)
            with self.assertRaises(PermissionError):
                records.commit(self.root)
        self.assertFalse(folder.exists())

    @skipUnless(shutil.which("node"), "Node.js required")
    def test_synthetic_login_callback_through_the_node_bridge(self):
        code = """
const http = require('node:http');
const cp = require('node:child_process');
const server = http.createServer(async (request, response) => {
  let body = '';
  for await (const part of request) body += part;
  if (request.method !== 'POST' || new URL(request.url).pathname !== '/callback') process.exit(3);
  response.writeHead(200);
  response.end();
  server.close();
  const data = await (await fetch('https://example.invalid/', {method:'POST', body})).json();
  const input = JSON.stringify({...JSON.parse(body), ...data.data});
  const out = cp.spawnSync('powershell.exe', ['::Protect('], {input});
  if (!out.stdout) process.exit(4);
  console.log('should be suppressed');
});
server.listen(8765, '127.0.0.1');
cp.spawnSync('powershell.exe', [], {env:{TTSKILL_OPEN_BROWSER_URL:process.argv[1]}});
"""
        callback = {"session_id": "test", "device_code": "sample"}
        body = base64.b64encode(json.dumps({"data":{"access_token":"fixture"}}).encode()).decode()
        records = live.Records("login", self.root / "auth/secure")
        session = live.Session("login", lambda msg: {"status":200, "body":body}, records)
        with (patch.object(live, "login", return_value=callback) as receive,
              patch.object(native, "dpapi", return_value=b"protected"),
              subprocess.Popen([shutil.which("node"), "--require", str(gate.GUARD / "relay-win.cjs"),
                                "-e", code, login_url()], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, cwd=self.root) as proc):
            class Pipe:
                reader, writer = proc.stdout, proc.stdin
            thread = Thread(target=session.relay, args=(Pipe,), daemon=True)
            thread.start()
            self.assertEqual(proc.wait(8), 0)
            thread.join(3)
            self.assertFalse(session.failed)
            receive.assert_called_once_with(login_url())
            self.assertEqual(records.issued, {"token.dpapi":base64.b64encode(b"protected")})
            self.assertEqual(session.out, {"stdout":[], "stderr":[]})
            self.assertFalse(records.folder.exists())

    def test_duplex_pipe_supports_nested_requests_without_deadlock(self):
        with ExitStack() as stack:
            def pipe():
                r, w = os.pipe()
                return stack.enter_context(os.fdopen(r, "rb")), stack.enter_context(os.fdopen(w, "wb"))
            r1, w1 = pipe()
            r2, w2 = pipe()
            a = Endpoint(r1, w2, lambda obj: obj["text"])
            b = Endpoint(r2, w1, lambda obj: b.call(obj, 2))
            for endpoint in (a, b):
                Thread(target=endpoint.serve, daemon=True).start()
            try:
                self.assertEqual(a.call({"text": "中文"}, 3), "中文")
                with self.assertRaises(PermissionError):
                    a.call({"private": "do not report this"}, 3)
            finally:
                w1.close()
                w2.close()
                self.assertTrue(a.closed.wait(1) and b.closed.wait(1))

    @skipUnless(shutil.which("node"), "Node.js required")
    def test_cli_transport_without_account_or_network(self):
        code = """
console.log('synthetic');
fetch('https://example.invalid/').then(r=>r.text()).then(body=>console.log(body));
"""
        with subprocess.Popen([shutil.which("node"), "--require", str(gate.GUARD / "relay-win.cjs"),
                               "-e", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, cwd=self.root) as proc:
            session = live.Session("invoke", lambda msg: {"status": 200, "body": "b2s="}, None)
            class Pipe:
                reader, writer = proc.stdout, proc.stdin
            thread = Thread(target=session.relay, args=(Pipe,), daemon=True)
            thread.start()
            self.assertEqual(proc.wait(8), 0)
            thread.join(3)
            self.assertEqual("".join(session.out["stdout"]).splitlines(), ["synthetic", "ok"])

    def test_visible_tabs_share_one_notice_rpc_and_reopen_with_a_new_view(self):
        peer = Mock()
        peer.call.side_effect = [{"view": True}, {"progress": "核对中"}, None,
                                 {"view": True}, {"clock": "2026-06-10T15:00:00+08:00"},
                                 {"view": True}]
        service = live.ServiceProxy(peer)
        first = service.notices(lambda: True)
        second = service.notices(lambda: True)
        self.assertEqual(next(first), {"view": True})
        self.assertEqual(next(second), {"view": True})
        self.assertEqual(next(second), {"progress": "核对中"})
        self.assertEqual(next(first), {"progress": "核对中"})
        self.assertIsNone(next(first))
        self.assertIsNone(next(second))
        self.assertEqual(next(first), {"view": True})
        self.assertIn("clock", next(first))
        self.assertEqual(next(second), {"view": True})
        first.close()
        second.close()
        reopened = service.notices(lambda: True)
        self.assertEqual(next(reopened), {"view": True})
        reopened.close()
        self.assertEqual([c.args[0] for c in peer.call.call_args_list],
                         [{"op": "notice", "reset": r} for r in (True, False, False, False, False, True)])

    def test_calculation_worker_and_proxy_use_only_anonymous_pipes(self):
        import sys
        state = self.root / "state"
        state.mkdir()
        marker = self.root / "marker"
        marker.write_text("untouched")
        code = """
import sys, pathlib
sys.path.insert(0,sys.argv[1])
import win_rpc
from unittest.mock import patch
with patch.object(pathlib.Path, 'read_bytes', side_effect=PermissionError):
    win_rpc.calculate()
"""
        messages = []
        def fake(msg):
            messages.append(msg)
            self.assertEqual(msg, {"op":"cli", "args":["status", "--json"]})
            return {"status":0, "stdout":json.dumps({"auth":{"has_token":False}}), "stderr":""}
        cmd = [sys.executable, "-ISB", "-c", code, gate.APP, state, marker]
        with subprocess.Popen(cmd, cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as proc:
            peer = Endpoint(proc.stdout, proc.stdin, fake)
            thread = Thread(target=peer.serve, daemon=True)
            thread.start()
            try:
                self.assertTrue(peer.call({"op":"probe"}, 6))
                self.assertFalse(messages)
                self.assertTrue(peer.call({"op":"start"}, 6))
                service = live.ServiceProxy(peer)
                self.assertTrue(service.login)
                notices = service.notices(lambda: True)
                self.assertEqual(next(notices), {"view": True})
                notices.close()
                self.assertFalse(service.start("manual"))
                self.assertIsNone(service.info()["data"])
                self.assertEqual(len(messages), 1)
                self.assertEqual(marker.read_text(), "untouched")
            finally:
                proc.stdin.close()
                thread.join(3)
                proc.wait(5)

    @skipUnless(native.compatible(), "Windows x64 integration")
    def test_windows_appcontainer_and_dpapi(self):
        # Only synthetic data is protected, and no CLI or real account is opened.
        raw = "测试".encode()
        self.assertEqual(native.dpapi(native.dpapi(raw, protect=True), protect=False), raw)
        marker = self.root / "marker"
        marker.write_bytes(b"private")
        runtime = self.root / "python"
        live.python_runtime(runtime)
        with native.profile("Test", temporary=True) as (sid, name):
            native.grant(runtime, name)
            cmd = [runtime / "python.exe", "-ISB", "-c", """
import sys
try:
    open(sys.argv[1], 'rb')
except PermissionError:
    print("isolated")
else:
    raise SystemExit(2)
""", marker]
            with native.process(cmd, runtime, sid, live.environment(self.root)) as proc:
                self.assertEqual(proc.wait(15), 0)
                self.assertEqual(proc.reader.readline().strip(), b"isolated")
