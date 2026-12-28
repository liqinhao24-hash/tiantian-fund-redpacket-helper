"""Local time, session and sync events, with no live account or real time delays."""
from contextlib import ExitStack
from datetime import timedelta
from unittest import TestCase
from unittest.mock import patch

import data
import engine
import server
from test_dashboard import at, fund, order
from test_safety import snapshot


class Notices(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.svc = server.Service()
        self.now = at("12-18T10:00")
        self.monotonic = 5000.
        self.connected = True
        saved = snapshot([fund(100)], [order("12-10", 100)])
        saved["started"] = saved["at"] = self.now.isoformat()
        saved["funds"][0]["rule"]["confirm"] = "2026-12-21"
        def stub(name, **kwargs):
            return stack.enter_context(patch(name, **kwargs))
        stub("data.clock", side_effect=lambda: self.now)
        stub("server.time.monotonic", side_effect=lambda: self.monotonic)
        self.account = stub("data.account", return_value="owner")
        stub("data.load", return_value="owner")
        stub("data.save")
        stub("data.limited", return_value=False)
        stub("data.usage", return_value={})
        self.cached = stub("data.latest_snapshot", return_value=saved)
        self.sync = stub("data.synchronize", return_value=saved)
        self.compute = stub("engine.dashboard", wraps=engine.dashboard)
        self.svc.check()
        self.events = self.svc.notices(lambda: self.connected)
        self.waits = []
        stack.enter_context(patch.object(self.svc.changed, "wait_for", side_effect=self.advance))
        self.assertEqual(next(self.events), {"view": True})

    def advance(self, ready, timeout):
        if not ready():
            self.waits.append(timeout)
            self.now += timedelta(seconds=timeout)
            self.monotonic += timeout

    def test_four_idle_hours_only_age_display_changes(self):
        calls = []
        while self.now < at("12-18T14:00"):
            notice = next(self.events)
            if notice:
                calls.append(notice)
        self.assertEqual(calls, [{"clock": at("12-18T10:20").replace(second=1).isoformat()}])
        self.assertIn(60, self.waits)
        self.assertNotIn(3, self.waits)
        self.assertGreater(self.account.call_count, 1)
        self.cached.assert_called_once()
        self.compute.assert_called_once()
        self.sync.assert_not_called()
        self.connected = False
        with self.assertRaises(StopIteration):
            next(self.events)

    def test_manual_and_scheduled_start_progress_end_for_two_tabs(self):
        other = self.svc.notices(lambda: self.connected)
        self.assertEqual(next(other), {"view": True})
        for mode in ("manual", "scheduled"):
            with patch("server.threading.Thread") as worker:
                self.assertTrue(self.svc.start(mode))
                self.assertFalse(self.svc.start(mode))
                worker.return_value.start.assert_called_once()
            for tab in self.events, other:
                self.assertEqual(next(tab), {"view": True})
            self.svc.progress("核对中")
            self.assertEqual(next(self.events), {"progress": "核对中"})
            self.assertEqual(self.waits[-1], 3)
            self.svc.run(mode)
            for tab in self.events, other:
                self.assertEqual(next(tab), {"view": True})
            self.assertIsNone(next(self.events))
            self.assertEqual(self.waits[-1], 60)
        self.assertEqual(self.sync.call_count, 2)

    def test_fast_sync_and_auth_changes_wake_a_waiting_tab(self):
        self.svc.run("manual")
        self.assertEqual(next(self.events), {"view": True})
        self.account.return_value = "other"
        self.assertEqual(next(self.events), {"view": True})
        self.assertIsNone(self.svc.info()["data"])
        self.account.side_effect = data.LoginRequired
        self.assertEqual(next(self.events), {"view": True})
        self.assertTrue(self.svc.info()["login"])
        self.assertIsNone(self.svc.info()["data"])
        self.assertEqual(self.sync.call_count, 1)

    def test_beijing_cutoff_and_midnight_do_not_request_holdings(self):
        self.now = at("12-18T14:58").replace(second=57)
        self.assertIn("clock", next(self.events))  # elapsed 20 minutes
        self.assertEqual(next(self.events), {"clock": at("12-18T15:00").isoformat()})
        self.now = at("12-18T23:58").replace(second=53)
        self.assertIsNone(next(self.events))
        tick = next(self.events)
        self.assertEqual(tick["clock"], at("12-19T00:00").isoformat())
        self.assertTrue(tick["closed"])
        self.assertEqual(tick["calendar"][0]["day"], "2026-12-19")
        self.assertNotIn("view", tick)
        self.sync.assert_not_called()
        self.compute.assert_called_once()
