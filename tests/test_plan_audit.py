"""Reconciliation fault injections use synthetic lots, never live accounts."""
from unittest import TestCase
from unittest.mock import patch

import data
import engine
import server
from test_dashboard import at, fund, order
from test_safety import calculate, snapshot


class PlanAudit(TestCase):
    def setUp(self):
        self.row = fund(100)
        self.row["shares"].update(scope="all_share_accounts", share_account_count=2,
                                  bank_account_count=2)
        self.tx = [order("12-10", 50), order("12-16", 50, "T1"),
                   order("12-16", 50, "T2"), order("12-16", 50, "39")]

    def inject(self, fault):
        original = engine.one_fund

        def project(*args, **kwargs):
            f = original(*args, **kwargs)
            if f["code"] == "000001":
                fault(f)
            return f

        with patch.object(engine, "one_fund", side_effect=project):
            view = calculate([self.row, dict(fund(10), fundCode="000002")],
                             self.tx + [dict(order("12-10", 10), code="000002")])
        failed, good = view["funds"]
        self.assertEqual(view["audit"], dict(funds=2, lots=3, flagged=["000001"]))
        self.assertEqual((good["cap"], good["status"]), (10, "ready"))
        self.assertTrue(failed["audit"]["failed"])
        self.assertEqual(failed["audit"]["check"], 100)
        self.assertEqual((failed["cap"], failed["plans"], failed["events"]), (0, [], []))
        self.assertTrue(all(not t["events"] for t in view["calendar"]))
        self.assertTrue(all(not l["portion"] and l["estimatedRate"] is None for l in failed["lots"]))
        return failed["audit"]

    def test_multi_balance_each_lot_is_counted_once(self):
        v = calculate([self.row], self.tx)
        self.assertEqual(v["audit"], dict(funds=1, lots=2, flagged=[]))
        a = v["funds"][0]["audit"]
        self.assertEqual((a["remaining"], a["ready"], a["wait"], a["small"], a["check"]),
                         (100, 50, 50, 0, 0))

    def test_duplicate_offsetting_missing_lot_is_caught_even_when_sum_matches(self):
        def swap(f):
            f["plans"][1]["parts"][0]["lot"] = 0
        a = self.inject(swap)
        self.assertEqual(a["gaps"], [{"lot": 0, "difference": -50}, {"lot": 1, "difference": 50}])
        self.assertIn("同一批次份额重复计入", a["warnings"])
        self.assertIn("剩余批次未完整排期", a["warnings"])

    def test_missing_plan_mature_but_mislabeled_and_inconsistent_calendar(self):
        def mislabel(f):
            f["plans"][0]["kind"] = "small"
            f["lots"][0].update(portion=0, eligible=False)
            f.update(cap=0, eligible=0)
        self.assertIn("已达标的份额未列入可免赎计划", self.inject(mislabel)["warnings"])
        self.assertIn("有剩余份额但没有免赎计划",
                      self.inject(lambda f: f.update(plans=[], events=[]))["warnings"])
        self.assertIn("等待计划与赎回日历不符", self.inject(lambda f: f.update(events=[]))["warnings"])
        for fault in (lambda f: f["plans"].append(f["plans"][0]),
                      lambda f: f["plans"][1].update(qty=51),
                      lambda f: f["plans"][0]["parts"][0].update(lot=-1),
                      lambda f: f["plans"][0].update(parts=[]),
                      lambda f: f["plans"][1].update(day="2026-12-10")):
            self.inject(fault)

    def test_fee_format_missing_mismatched_and_malformed(self):
        for fees, reason in [
            ([], "未返回赎回费率"), (123, "无法识别"), ([None], "无法识别"),
            ([dict(time="持有一周", rate="1.50%")], "无法识别"),
            ([dict(time="< 7天", rate="1.4%")], "未能匹配"),
        ]:
            self.row["rule"]["fees"] = fees
            v = calculate([self.row], self.tx)
            self.assertEqual(v["audit"]["flagged"], ["000001"])
            a = v["funds"][0]["audit"]
            self.assertFalse(a["failed"])
            self.assertIn(reason, a["warnings"][0])
            self.assertEqual((a["remaining"], a["check"]), (100, 100))

    def test_valid_tail_and_retention_splits_are_not_duplicates(self):
        for tx, qty, expected in [
            ([order("12-10", "0.5"), order("12-16", 10)], 10.5, (0, 10.5, 0)),
            ([order("12-10", 9.5), order("12-16", 0.5)], 10, (9, 1, 0)),
            ([order("12-10", 0.5)], .5, (0, 0, .5)),
        ]:
            v = calculate([fund(qty)], tx)
            a = v["funds"][0]["audit"]
            self.assertFalse(a["warnings"])
            self.assertEqual((a["ready"], a["wait"], a["small"]), expected)

    def test_pending_and_expired_shares_no_false_alert_or_double_subtraction(self):
        tx = [order("12-10", 100), order("12-18", 20, "8151", True)]
        snap = snapshot([fund(100, 80)], tx)
        for moment, ready, check in [("12-18T15:02", 80, 0), ("12-18T15:25", 0, 80),
                                      ("12-21T15:10", 0, 80)]:
            result = engine.dashboard(snap, at(moment))
            a = result["funds"][0]["audit"]
            self.assertFalse(a["warnings"])
            self.assertEqual((a["remaining"], a["ready"], a["check"]), (80, ready, check))
        self.assertEqual(calculate([], [order("12-18", 50, "22", True)])["audit"]["funds"], 0)
        self.assertEqual(calculate([fund(100, 0)], tx[:1] + [order("12-18", 100, "24", True)])
                         ["audit"]["funds"], 0)

    def test_no_batch_or_nav_is_explained(self):
        a = calculate([fund(100)], [])["funds"][0]["audit"]
        self.assertIsNone(a["remaining"])
        self.assertIn("有持仓，未找到对应买入批次", a["warnings"])
        for pending, flagged in [(100, []), (75, ["000001"])]:
            v = calculate([fund(0)], [order("12-18", pending, "22", True)])
            self.assertEqual(v["audit"]["flagged"], flagged)
        self.row["shares"].pop("reference_nav")
        f = calculate([self.row], self.tx)["funds"][0]
        self.assertEqual((f["cap"], f["next"], f["freeValue"]), (50, "2026-12-21", None))
        self.assertIn("缺少参考净值", f["audit"]["warnings"][0])

    def test_scheduled_check_is_kept_until_next_sync(self):
        svc = server.Service()
        with (patch.object(svc, "check"), patch("data.limited", return_value=False),
              patch("data.usage", return_value={}), patch("skill_guard.pending_updates", return_value=[]),
              patch("data.clock", return_value=at("12-18T15:02")) as clock,
              patch("data.synchronize", return_value=snapshot([self.row], self.tx)) as sync,
              patch("engine.audit_plans", wraps=engine.audit_plans) as audit):
            svc.run("scheduled")
            self.assertEqual(audit.call_count, 1)
            original = svc.info()["data"]
            self.assertEqual(original["funds"][0]["audit"]["ready"], 50)
            self.assertEqual(audit.call_count, 1)
            for when, stale in [("12-18T15:21", False), ("12-18T15:22", True),
                                ("12-19T00:01", True), ("12-21T15:10", True)]:
                clock.return_value = at(when)
                view = svc.info()["data"]
                self.assertEqual(view["stale"], stale)
                self.assertEqual(view["plansAsOf"], original["asof"])
                self.assertEqual(view["funds"], original["funds"])
                self.assertEqual(view["audit"], original["audit"])
                self.assertEqual(view["calendar"][0]["day"], str(at(when).date()))
            self.assertFalse(original["stale"])
            self.assertEqual(audit.call_count, 1)
            self.assertEqual(sync.call_count, 1)

    def test_cutoff_restart_failure_and_successful_update(self):
        row = fund(100)
        row["rule"]["confirm"] = "2026-12-25"
        saved = snapshot([row], [order("12-10", 40), order("12-21", 60)])
        saved["started"] = saved["at"] = at("12-24T14:59").isoformat()
        updated = snapshot([fund(100)], saved["trades"])
        updated["funds"][0]["rule"]["confirm"] = "2026-12-28"
        updated["started"] = updated["at"] = at("12-24T15:10").isoformat()
        with (patch("data.account", return_value="owner"), patch("data.load", return_value="owner"),
              patch("data.latest_snapshot", return_value=saved), patch("data.usage", return_value={}),
              patch("skill_guard.pending_updates", return_value=[]),
              patch("data.limited", return_value=False) as limited,
              patch("data.clock", return_value=at("12-24T14:59")) as clock,
              patch("data.synchronize", side_effect=[data.Unavailable("同步失败"), updated]) as sync):
            svc = server.Service()
            svc.check()
            original = svc.info()["data"]
            f, = original["funds"]
            self.assertEqual((f["status"], f["cap"], f["freeValue"]), ("ready", 40, 40))
            self.assertEqual([p["kind"] for p in f["plans"]], ["ready", "wait"])
            clock.return_value = at("12-24T15:00")
            old = svc.info()["data"]
            self.assertTrue(old["stale"])
            self.assertEqual(old["trade"], "2026-12-25")
            self.assertEqual(old["funds"], [f])
            svc = server.Service()
            svc.check()
            self.assertEqual(svc.info()["data"], old)
            sync.assert_not_called()
            limited.return_value = True
            self.assertEqual(svc.info()["data"]["funds"], [f])
            limited.return_value = False
            svc.run("manual")
            self.assertIn("上次记录", svc.problem)
            self.assertEqual(svc.info()["data"], old)
            clock.return_value = at("12-24T15:10")
            svc.run("scheduled")
            new = svc.info()["data"]
            self.assertFalse(new["stale"])
            self.assertEqual(new["plansAsOf"], updated["at"])
            self.assertEqual(new["funds"][0]["cap"], 100)
            self.assertEqual(sync.call_count, 2)

    def test_preserve_real_review_and_do_not_promote_a_mixed_period_sync(self):
        row = fund(100)
        row["rule"]["status"] = "暂停赎回"
        saved = snapshot([row], [order("12-10", 100)])
        svc = server.Service()
        svc.verified = True
        with (patch.object(svc, "check"), patch("data.usage", return_value={}),
              patch("skill_guard.pending_updates", return_value=[]),
              patch("data.limited", return_value=False),
              patch("data.clock", return_value=at("12-18T18:00"))):
            svc.publish(saved)
            f, = svc.info()["data"]["funds"]
            self.assertEqual((f["status"], f["cap"], f["reason"]), ("review", 0, "暂停赎回"))
            mixed = snapshot([fund(100)], saved["trades"])
            mixed["started"] = at("12-18T14:59").isoformat()
            svc.publish(mixed)
            result = svc.info()["data"]
            self.assertIsNone(result["plansAsOf"])
            self.assertEqual(result["funds"][0]["cap"], 0)
