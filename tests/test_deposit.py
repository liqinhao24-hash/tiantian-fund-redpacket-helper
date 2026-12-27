"""Minimum holding periods use the request date, independently of T+n settlement."""

from unittest import TestCase
from unittest.mock import patch

import engine
from test_dashboard import at, fund, order
from test_safety import snapshot


def deposit(total=100, code="015644", days=7):
    f = dict(fund(total), fundCode=code, fundName=f"测试同业存单AAA指数{days}天持有期C")
    f["shares"].update(scope="current_redeemable_stages", bank_account_count=1)
    f["rule"].update(
        cycle=f"{days}天", confirm="2026-12-23",
        fees=[dict(time="", money="", rate="0.00%")], publicFees=" --- 0.00% ",
    )
    return f


def project(f, tx=None, when="12-21T16:00", stale=False):
    tx = tx if tx is not None else [order("12-16", 100)]
    snap = snapshot([f], [dict(t, code=f["fundCode"]) for t in tx])
    snap["started"] = at(when).isoformat()
    view = engine.dashboard(snap, at(when), broken=stale)
    result, = view["funds"]
    events = [e for day in view["calendar"] for e in day["events"]]
    assert events == result["events"]
    return result


class DepositTests(TestCase):
    def test_generic_balance_alone_only_creates_a_forecast(self):
        f = deposit()
        f["shares"].update(scope="all_share_accounts", requires_app_handling=True, reference_nav="1.1234")
        f["rule"].pop("cycle")  # prior snapshot
        f["rule"]["arrival"] = {"bank": "2026-12-24"}
        for stale in (False, True):
            v = project(f, stale=stale)
            self.assertEqual((v["status"], v["cap"], v["issues"]), ("locked", 0, []))
            self.assertEqual(v["next"], "2026-12-22")
            self.assertTrue(v["zeroFee"] and v["appCheck"])
            lot, = v["lots"]
            self.assertEqual((lot["age"], lot["unlock"], lot["portion"]), (6, v["next"], 0))
            self.assertNotIn("earlyEstimate", lot)
            event, = v["events"]
            self.assertEqual(v["plans"], [event])
            self.assertEqual((event["day"], event["trade"], event["confirm"]),
                             ("2026-12-22", "2026-12-22", "2026-12-23"))
            self.assertEqual((event["qty"], event["value"]), (100, 112.34))
            self.assertEqual(event["arrival"], {} if stale else {"bank": "2026-12-24"})

    def test_day_six_requires_matching_open_stage_and_next_day_acceptance(self):
        f = deposit()
        f["shares"].update(requires_app_handling=True, reference_nav="1.1234")
        f["rule"]["confirm"] = "2026-12-22"
        before = project(f, when="12-21T14:59")
        self.assertEqual(before["next"], "2026-12-22")
        self.assertFalse(project(f)["plans"])  # outdated settlement marker
        f["rule"].update(confirm="2026-12-23", period="20261221pm")
        v = project(f, when="12-21T15:01")
        plan, = v["plans"]
        lot, = v["lots"]
        self.assertTrue(plan["appEstimate"] and plan["afterHours"])
        self.assertEqual((lot["age"], lot["early"], lot["unlock"]), (6, "2026-12-21", "2026-12-22"))
        self.assertEqual((v["trade"], v["confirm"]), ("2026-12-22", "2026-12-23"))
        self.assertEqual((v["cap"], lot["portion"], v["events"], v["next"]), (0, 0, [], None))
        self.assertEqual((plan["qty"], plan["value"]), (100, 112.34))
        old = project(f, stale=True)
        self.assertNotIn("appEstimate", old["plans"][0])
        self.assertTrue(old["plans"][0]["afterHours"])
        self.assertEqual((old["events"], old["cap"]), ([], 0))

    def test_after_hours_only_moves_the_open_lot_once(self):
        tx = [order("12-16", 40), order("12-17", 60)]
        f = deposit(40)
        v = project(f, tx)
        now, later = v["plans"]
        self.assertTrue(now["appEstimate"])
        self.assertEqual((now["qty"], later["qty"], later["day"]), (40, 60, "2026-12-23"))
        self.assertEqual(v["events"], [later])
        for qty in (0, 30, 100):
            f["shares"].update(total_shares=qty, available_shares=qty)
            result = project(f, tx)
            self.assertEqual(result["next"], "2026-12-22")
            self.assertFalse(any(p.get("appEstimate") for p in result["plans"]))

    def test_earlier_trade_date_and_other_contracts_do_not_unlock(self):
        f = deposit(code="024760")
        self.assertEqual(project(f)["next"], "2026-12-23")
        self.assertEqual(project(deposit(), [order("12-17", 100)])["next"], "2026-12-23")

    def test_no_open_stage_can_only_use_reconciled_ledger_for_future_dates(self):
        f = deposit(None)
        f["shares"].update(availability_reason_code="trade_fund_shares_no_current_redeemable_stage")
        v = project(f)
        self.assertIsNone(v["available"])
        self.assertEqual((v["cap"], v["events"][0]["qty"]), (0, 100))
        f["assetValue"] = "80"
        self.assertEqual(project(f)["events"], [])

    def test_day_seven_requires_open_verified_shares_and_fresh_data(self):
        f = deposit()
        when = "12-22T09:40"
        ready = project(f, when=when)
        self.assertEqual((ready["cap"], ready["status"], ready["events"]), (100, "ready", []))
        self.assertEqual(ready["lots"][0]["estimatedRate"], "0.00%")
        for stale, app, qty in [(True, False, 100), (False, True, 100), (False, False, None),
                                (False, False, 0), (False, False, 90)]:
            with self.subTest(stale=stale, app=app, qty=qty):
                f["shares"].update(total_shares=qty, available_shares=qty, requires_app_handling=app)
                v = project(f, stale=stale, when=when)
                self.assertEqual((v["cap"], v["events"], v["arrival"]), (0, [], {}))
                plan, = v["plans"]
                self.assertEqual((plan["kind"], plan["value"]), ("check", 100))
                self.assertEqual(v["lots"][0]["portion"], 0)

    def test_mixed_stages_and_pending_sale_are_counted_once(self):
        f = deposit(40)
        tx = [order("12-10", 50), order("12-16", 50), order("12-21", 10, "24", True)]
        for app in (True, False):
            f["shares"]["requires_app_handling"] = app
            v = project(f, tx)
            self.assertEqual(v["cap"], 0 if app else 40)
            self.assertEqual([(p["kind"], p["qty"]) for p in v["plans"]],
                             [("check" if app else "ready", 40), ("wait", 50)])
            self.assertEqual(v["events"][0]["parts"], [{"lot": 1, "qty": 50}])

    def test_weekend_holiday_and_confirmation_lag(self):
        f = deposit()
        f["rule"].update(lag=2, confirm="2026-12-23")
        v = project(f, [order("12-14", 100)], "12-18T16:00")
        self.assertEqual((v["next"], v["events"][0]["confirm"]), ("2026-12-21", "2026-12-23"))
        f["rule"].update(lag=1, confirm="2026-10-09")
        v = project(f, [order("09-28", 100)], "09-30T16:00")
        self.assertEqual(v["next"], "2026-10-08")

    def test_contract_offset_is_independent_of_progress_and_fee(self):
        self.assertEqual(project(deposit(code="024760"))["next"], "2026-12-23")
        f = deposit(code="000099", days=14)
        unverified = project(f)
        self.assertEqual((unverified["days"], unverified["cap"], unverified["events"]), (14, 0, []))
        with patch.dict(engine.DEPOSIT_TERMS, {"000099": (14, 13)}):
            self.assertEqual(project(f)["next"], "2026-12-29")
            f["rule"]["cycle"] = "7天"
            self.assertEqual(project(f)["events"], [])

    def test_conflicting_fees_keep_contract_date_without_quoting_zero(self):
        for overrides in [
            dict(fees=[]), dict(fees=[dict(rate="0.10%", time="")]),
            dict(fees=[dict(rate="0.00%", money="大于100万")]),
            dict(publicFees="--- 10.00%"), dict(publicFees="小于7天 1.50% 大于等于7天 0.00%"),
            dict(publicFees=""),
        ]:
            with self.subTest(overrides=overrides):
                f = deposit()
                f["rule"].update(overrides)
                v = project(f)
                self.assertEqual(v["lots"][0]["unlock"], "2026-12-22")
                self.assertEqual((v["zeroFee"], v["cap"], v["plans"]), (False, 0, []))

    def test_account_conflicts_or_suspension_stop_projection(self):
        for field, updates in [
            ("rule", {"status": "暂停赎回"}), ("shares", {"share_account_count": 2}),
            ("shares", {"has_on_way": True}), ("shares", {"bank_account_count": 2}),
            ("shares", {"availability_reason_code": "other"}),
        ]:
            f = deposit()
            f[field].update(updates)
            self.assertEqual(project(f)["plans"], [])

    def test_missing_next_year_calendar_marks_the_unlock_provisional(self):
        f = deposit()
        f["rule"]["confirm"] = "2026-12-30"
        v = project(f, [order("12-28", 100)], "12-29T09:40")
        event, = v["events"]
        self.assertTrue(event["provisional"])
        self.assertIsNone(event["confirm"])
        self.assertEqual(v["cap"], 0)
