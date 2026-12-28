"""Exercise the local HTTP interface without using a real account or installation."""

import json
import re
from http.client import HTTPConnection
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

import demo
import server


class ModeTests(TestCase):
    def start_server(self, live=False):
        httpd = server.DashboardServer(live=live, port=0)
        self.addCleanup(httpd.server_close)
        worker = Thread(target=httpd.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(httpd.shutdown)
        self.httpd = httpd
        status, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        key = re.search(r'name="local-key" content="([^"]+)"', body)[1]
        self.assertNotEqual(key, "__LOCAL_KEY__")
        return {"X-Fund-Day": key, "Origin": httpd.origin}

    def request(self, method, path, headers=None):
        conn = HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=3)
        try:
            conn.request(method, path, headers=headers or {})
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    def test_demo_never_opens_the_account_or_runs_commands(self):
        with (
            patch("server.Service") as service,
            patch("data.connect") as connect,
            patch("data.account") as account,
            patch("subprocess.Popen") as command,
        ):
            headers = self.start_server()
            status, payload = self.request("GET", "/api/view", headers)
            self.assertEqual(status, 200)
            sample = json.loads(payload)
            self.assertIs(sample["demo"], True)
            self.assertEqual(sample["data"]["audit"], {"funds": 4, "lots": 7, "flagged": []})
            self.assertEqual(self.request("GET", "/api/events", headers), (204, ""))
            self.assertEqual(len(sample["data"]["funds"]), 4)
            self.assertEqual(sample["data"]["position"]["remaining"], 4485)
            self.assertTrue(all(f["name"].startswith("演示") for f in sample["data"]["funds"]))
            self.assertEqual(self.request("GET", "/security")[0], 200)
            status, report = self.request("GET", "/api/reviews/status", headers)
            self.assertEqual(status, 200)
            self.assertTrue(json.loads(report)["demo"])
            for path in ("/api/login", "/api/refresh","/api/reviews/check","/api/reviews/approve",
                         "/api/reviews/revoke","/api/reviews/import"):
                self.assertEqual(self.request("POST", path, headers)[0], 403)
            for mock in (service, connect, account, command):
                mock.assert_not_called()

    def test_dashboard_rejects_missing_key_and_foreign_origin(self):
        headers = self.start_server()
        self.assertEqual(self.request("GET", "/api/view")[0], 403)
        self.assertEqual(self.request("GET", "/api/reviews/status")[0], 403)
        foreign = dict(headers, Origin="https://example.org")
        self.assertEqual(self.request("GET", "/api/reviews/status", foreign)[0], 403)
        self.assertEqual(self.request("POST", "/api/reviews/check", foreign)[0], 403)
        self.assertEqual(self.request("GET", "/api/view", foreign)[0], 403)
        self.assertEqual(self.request("GET", "/data.py", headers)[0], 404)

    def test_live_mode_has_an_independent_service(self):
        self.assertNotEqual(server.DEMO_PORT, server.LIVE_PORT)
        with patch("server.Service") as service, patch("demo.view") as sample:
            service.return_value.info.return_value = {"login": True, "data": None}
            headers = self.start_server(live=True)
            status, body = self.request("GET", "/api/view", headers)
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), {"login": True, "data": None})
            self.assertEqual(self.request("POST", "/api/refresh", headers)[0], 202)
            service.return_value.start.assert_called_once_with("manual")
            sample.assert_not_called()

    def test_events_are_authenticated_and_bound_to_the_live_server(self):
        with patch("server.Service") as service:
            headers = self.start_server(live=True)
            foreign = dict(headers, Origin="https://example.org")
            for invalid in (None, foreign, dict(headers, **{"X-Fund-Day": "invalid"})):
                self.assertEqual(self.request("GET", "/api/events", invalid)[0], 403)
            service.return_value.notices.assert_not_called()
            service.return_value.notices.return_value = [{"view": True}, None, {"progress": "核对中"}]
            status, body = self.request("GET", "/api/events", headers)
            self.assertEqual(status, 200)
            self.assertEqual([json.loads(line) for line in body.splitlines() if line],
                             [{"view": True}, {"progress": "核对中"}])
            service.return_value.info.assert_not_called()
            service.return_value.start.return_value = False
            self.assertEqual(self.request("POST", "/api/refresh", headers), (204, ""))

    def test_health_identifies_mode_without_reading_account_or_page(self):
        with patch("server.Service") as service:
            self.start_server(live=True)
            self.assertEqual(self.request("GET", "/health"), (200, "fundday-live"))
            service.return_value.info.assert_not_called()
            service.return_value.check.assert_not_called()
            self.start_server()
            self.assertEqual(self.request("GET", "/health"), (200, "fundday-demo"))


class AuthorizationTests(TestCase):
    def setUp(self):
        self.svc = server.Service()
        self.svc.login = True
        for name in ("data.account", "data.load", "data.synchronize", "channel.cli"):
            mocked = patch(name)
            setattr(self, name.split(".")[-1] + "_mock", mocked.start())
            self.addCleanup(mocked.stop)
        self.synchronize_mock.return_value = demo.portfolio()

    def test_already_authorized_in_another_window_skips_login(self):
        self.account_mock.return_value = "demo-owner"
        self.svc.run("login")
        self.cli_mock.assert_not_called()
        self.synchronize_mock.assert_called_once()
        self.assertTrue(self.svc.verified)
        self.assertFalse(self.svc.login)

    def test_missing_authorization_waits_for_user_then_rechecks(self):
        self.account_mock.side_effect = [
            server.data.LoginRequired, server.data.LoginRequired, "demo-owner"
        ]
        self.svc.run("scheduled")
        self.cli_mock.assert_not_called()
        self.synchronize_mock.assert_not_called()
        self.assertTrue(self.svc.login)
        self.cli_mock.return_value.returncode = 0
        self.svc.run("login")
        self.cli_mock.assert_called_once()
        self.assertEqual(self.cli_mock.call_args.args, ("login",))
        self.assertTrue(self.svc.verified)
        self.assertFalse(self.svc.login)
        self.synchronize_mock.assert_called_once()

    def test_cancelled_or_expired_login_cannot_start_a_sync(self):
        self.account_mock.side_effect = server.data.LoginRequired
        for result in (1, 0):
            self.cli_mock.return_value.returncode = result
            self.svc.run("login")
            self.assertTrue(self.svc.login)
            self.assertFalse(self.svc.verified)
            self.synchronize_mock.assert_not_called()

    def test_failed_status_is_not_a_request_to_sign_in(self):
        self.account_mock.side_effect = OSError
        self.svc.run("login")
        self.assertFalse(self.svc.login)
        self.assertFalse(self.svc.verified)
        self.assertIn("无法读取", self.svc.problem)
        self.cli_mock.assert_not_called()
        self.synchronize_mock.assert_not_called()

    def test_authorization_timeout_allows_retry(self):
        self.account_mock.side_effect = server.data.LoginRequired
        self.cli_mock.side_effect = server.subprocess.TimeoutExpired("login", 320)
        self.svc.run("login")
        self.assertFalse(self.svc.busy)
        self.assertTrue(self.svc.login)
        self.assertIn("超时", self.svc.problem)
        self.synchronize_mock.assert_not_called()

    def test_expired_session_only_renews_after_user_action(self):
        self.account_mock.side_effect = [
            server.data.ExpiredLogin, server.data.ExpiredLogin, "demo-owner"
        ]
        self.svc.run("manual")
        self.cli_mock.assert_not_called()
        self.synchronize_mock.assert_not_called()
        self.cli_mock.return_value.returncode = 0
        self.svc.run("login")
        self.assertEqual(self.cli_mock.call_args.args, ("login", "--force"))
        self.assertTrue(self.svc.verified)
        self.synchronize_mock.assert_called_once()
