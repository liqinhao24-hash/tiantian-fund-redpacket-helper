"""Temporary databases and synthetic queries for a delayed full redemption."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import data
import engine
import server
from test_dashboard import at, order
from test_reconciliation import account
from test_safety import snapshot


class PartialRefreshTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = at("12-22T15:25")
        self.exiting = account(0, 100, True)
        self.active = dict(account(100, 100), fundCode="000002", fundName="正常基金")
        self.holdings = [self.active]
        self.total = "100"
        self.trades = {
            "original": order("12-12", 100),
            "other": dict(order("12-10", 100), code="000002"),
            "exit": dict(order("12-18", 100, "8151", True), confirmVol=None,
                         listStatus="申请成功", detailStatus="申请受理成功"),
        }
        self.reads = []

        def populate(row, *args):
            src = next(f for f in self.holdings if f["fundCode"] == row["fundCode"])
            row.update(rule=src["rule"], shares=src["shares"])

        def mock_value(target, **kwargs):
            m = patch(target, **kwargs)
            self.addCleanup(m.stop)
            return m.start()

        mock_value("data.ROOT", new=Path(tmp.name))
        mock_value("data.DB", new=Path(tmp.name) / "local.db")
        mock_value("data.clock", return_value=self.now)
        self.auth = mock_value("data.account", return_value="test")
        mock_value("data.skill_guard.check_installation")
        mock_value("data.refresh_calendar")
        mock_value("data.invoke", side_effect=self.query)
        mock_value("data.fund_data", side_effect=populate)
        data.save("owner", "test")
        tx = [dict(t, order=data.digest(k)[:16]) for k, t in self.trades.items()]
        data.save("snapshot", snapshot([self.exiting, self.active], tx))
        self.full = data.load("snapshot")

    def query(self, skill, action, params):
        if action == "holding_list":
            return dict(holding_list_result=self.holdings)
        if action == "holding_total":
            return dict(holding_total_result=dict(total="500", fund=self.total))
        if action == "trade_list":
            rows = [
                dict(tradeId=k, fundCode=t["code"], tradeTime=t["at"], fundName=t["name"],
                     businessCode=t["kind"], onWay=t["pending"], statusText=t.get("listStatus", "成功"))
                for k, t in self.trades.items()
            ]
            return dict(trade_list_result=dict(totalCount=len(rows), trades=rows))
        if action == "cash_calendar":
            return dict(cash_calendar_result=dict(totalCount=0, trades=[]))
        self.assertEqual(action, "trade_detail")
        key = params["body"]["tradeId"]
        self.reads.append(key)
        t = self.trades[key]
        return dict(trade_detail_result=dict(t, tradeId=key, fundCode=t["code"],
                                             statusText=t.get("detailStatus", "成功")))

    def refresh(self):
        return data.synchronize(lambda _: None, force=True)

    def test_partial_refresh_restarts_then_recovers_exactly_once(self):
        self.refresh()
        svc = server.Service()
        svc.check()
        for _ in range(2):
            view = svc.info()["data"]
            self.assertEqual(view["pendingChecks"], ["000001"])
            self.assertEqual(view["lastComplete"], self.full["at"])
            self.assertFalse(view["stale"])
            self.assertEqual([(f["code"], f["cap"]) for f in view["funds"]], [("000002", 100)])
            self.assertIsNone(view["allocation"])
            for key in ("book", "projected", "remaining", "sells"):
                self.assertIsNone(view["position"][key])
            self.assertEqual(len(view["position"]["reviewSales"]), 1)
            self.assertTrue(all(t["buy"] for t in view["coupons"]))
            self.assertNotIn(data.digest("exit")[:16], json.dumps(view))
            self.assertEqual(data.load("snapshot"), self.full)
            svc.run("manual")
            self.assertFalse(svc.problem)
        self.assertEqual(self.reads.count("exit"), 3)
        self.assertEqual(self.reads.count("other"), 1)
        self.trades["exit"].update(pending=False, confirmed=True, confirmDate="2026-12-22",
                                   confirmVol="100", confirmStatus="confirmed",
                                   listStatus="成功", detailStatus="赎回确认成功")
        svc.run("manual")
        view = svc.info()["data"]
        self.assertFalse(view["pendingChecks"])
        self.assertIsNone(data.load("partial_snapshot"))
        self.assertEqual(view["position"]["remaining"], 100)
        self.assertEqual(len([t for t in view["coupons"] if not t["buy"]]), 1)
        self.assertEqual(data.load("snapshot")["at"], self.now.isoformat())

    def test_partial_confirmation_or_status_conflict_cannot_start_a_partial_refresh(self):
        saved = self.trades["exit"]
        for changes in (dict(detailStatus="部分确认成功"), dict(listStatus="已撤单"),
                        dict(confirmed=True, confirmStatus="confirmed", confirmVol="99",
                             confirmDate="2026-12-22", detailStatus="赎回确认成功")):
            self.trades["exit"] = dict(saved, **changes)
            with self.subTest(changes=changes), self.assertRaises(data.Unavailable):
                self.refresh()
            self.assertIsNone(data.load("partial_snapshot"))
            self.assertEqual(data.load("snapshot"), self.full)

    def test_returning_holding_is_checked_as_current(self):
        partial = self.refresh()
        self.assertTrue(engine.dashboard(partial, self.now + data.DAY)["stale"])
        self.holdings.append(self.exiting)
        self.total = "200"
        recovered = self.refresh()
        self.assertNotIn("deferred", recovered)
        self.assertEqual(len(recovered["funds"]), 2)
        self.assertIsNone(data.load("partial_snapshot"))

    def test_unknown_gap_or_unverified_total_never_uses_partial_mode(self):
        for total in ("101", None):
            self.total = total
            with self.assertRaises(data.Unavailable):
                self.refresh()
        self.total = "100"
        self.trades["exit"]["applyAmount"] = "50份"
        with self.assertRaises(data.Unavailable):
            self.refresh()
        del self.trades["exit"]
        with self.assertRaises(data.Unavailable):
            self.refresh()
        self.assertIsNone(data.load("partial_snapshot"))
        self.assertEqual(data.load("snapshot"), self.full)

    def test_lost_confirmed_order_after_partial_refresh_blocks_and_forces_stale(self):
        self.refresh()
        saved = data.latest_snapshot()
        del self.trades["other"]
        svc = server.Service()
        svc.run("manual")
        self.assertIn("已确认流水", svc.problem)
        self.assertTrue(svc.info()["data"]["stale"])
        self.assertEqual(data.latest_snapshot(), saved)
        self.assertEqual(data.load("snapshot"), self.full)

    def test_account_change_drops_both_views_even_if_new_query_fails(self):
        self.refresh()
        self.auth.return_value = "another"
        svc = server.Service()
        svc.check()
        self.assertIsNone(svc.info()["data"])
        with patch("data.invoke", side_effect=data.Unavailable), self.assertRaises(data.Unavailable):
            self.refresh()
        self.assertIsNone(data.latest_snapshot())
        self.assertIsNone(data.load("snapshot"))
