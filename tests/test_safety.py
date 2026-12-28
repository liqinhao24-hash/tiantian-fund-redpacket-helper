"""Offline regressions for ambiguous holdings, applications, payments and CLI changes."""

import hashlib
import json
import subprocess
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import data
import engine
import skill_guard
from test_dashboard import at, fund, order


def snapshot(funds, trades):
    now = at("12-18T15:01")
    return dict(
        funds=funds,
        trades=trades,
        calendar={"2026": data.BASE_CLOSURES[2026]},
        started=now.isoformat(),
        at=now.isoformat(),
        **{"from": "2025-12-18"},
    )


def calculate(funds, trades):
    snap = snapshot(funds, trades)
    before = json.dumps(snap)
    out = engine.dashboard(snap, at("12-18T15:01"))
    assert before == json.dumps(snap)
    json.dumps(out, allow_nan=False)
    return out


class SafetyTests(TestCase):
    def test_redemption_keeps_original_application_time_through_confirmation(self):
        first = dict(order("12-17", 20, "8151", True), at="2026-12-17 14:00:01")
        second = dict(order("12-17", 30, "8151", True), at="2026-12-17 14:00:02")
        f = fund(100, 50)
        f["shares"]["reference_nav"] = "1.1111"
        v = calculate([f], [order("12-10", 100), second, first])
        self.assertEqual(
            [(t["at"], t["value"]) for t in v["funds"][0]["pending"]],
            [(first["at"], 22.22), (second["at"], 33.33)],
        )
        sale = dict(order("12-18", 20, "8151"), at=first["at"], charge="0", confirmAmount="22.31")
        cancelled = dict(second, pending=False, confirmStatus="cancelled")
        report = calculate([], [sale, cancelled])
        (entry,) = report["coupons"]
        self.assertEqual((entry["at"], entry["date"], entry["amount"]), (first["at"], "2026-12-18", 22.31))
        self.assertFalse(entry["pending"])
        self.assertEqual(report["funds"], [])

    def test_duplicate_holding_never_duplicates_a_lot_event_or_application(self):
        rows = [fund(100), fund(100), dict(fund(100), fundCode="000002")]
        tx = [
            order("12-10", 75),
            order("12-18", 25),
            order("12-18", 5, "22", True),
            dict(order("12-10", 100), code="000002"),
        ]
        for source in (rows, data.unique_funds(rows)):
            v = calculate(source, tx)
            a, b = v["funds"]
            self.assertEqual((a["status"], a["cap"], b["cap"]), ("review", 0, 100))
            self.assertIn("多条持仓", a["reason"])
            self.assertEqual((len(a["pending"]), v["position"]["buys"]), (1, 5))
            self.assertFalse(any(x["events"] for x in v["calendar"]))
            self.assertIsNone(v["position"]["book"])
            self.assertIsNone(v["position"]["projected"])
            self.assertTrue(
                all(lot["portion"] == 0 and lot["estimatedRate"] is None for lot in a["lots"])
            )

    def test_invalid_counts_or_unverified_multi_account_scope_block_exemption(self):
        for value in (None, 0, 2, "1", True):
            with self.subTest(value=value):
                f = fund(100)
                f["shares"]["share_account_count"] = value
                v = calculate([f], [order("12-10", 100)])["funds"][0]
                self.assertEqual((v["cap"], v["events"], v["next"]), (0, [], None))
        f = fund(100)
        f["shares"]["bank_account_count"] = 2
        self.assertEqual(calculate([f], [order("12-10", 100)])["funds"][0]["cap"], 0)

    def test_full_scope_separates_ready_and_upcoming_purchases_after_transfer(self):
        tx = [order("12-10", 60, "39"), order("12-16", 60, "T1"),
              order("12-16", 60, "T2"), order("12-16", 40, "39")]
        for accounts, banks in [(2, 1), (2, 2), (1, 2), (2, None)]:
            with self.subTest(accounts=accounts, banks=banks):
                row = fund(100)
                row["shares"].update(scope="all_share_accounts", share_account_count=accounts,
                                     bank_account_count=banks)
                result = calculate([row], tx)
                (f,) = result["funds"]
                self.assertEqual((f["status"], f["issues"], f["cap"], f["freeValue"]),
                                 ("ready", [], 60, 60))
                self.assertEqual([(p["kind"], p["qty"], p["batch"]) for p in f["plans"]],
                                 [("ready", 60, 0), ("wait", 40, 1)])
                self.assertEqual([l["portion"] for l in f["lots"]], [60, 0])
                self.assertEqual([l["estimatedRate"] for l in f["lots"]], ["0.00%", "1.50%"])
                self.assertEqual([p for day in result["calendar"] for p in day["events"]],
                                 [f["plans"][1]])
                self.assertEqual(f["next"], "2026-12-21")

    def test_multiple_plans_on_same_day_have_distinct_values_and_totals(self):
        row = fund(4)
        row["shares"].update(scope="all_share_accounts", share_account_count=2,
                             bank_account_count=2, reference_nav="1.005")
        for bought, state, value in [("12-10", "ready", 4.03), ("12-18", "wait", 0)]:
            with self.subTest(bought=bought):
                tx = [order(bought, 1), order(bought, 3)]
                f = calculate([row], tx)["funds"][0]
                self.assertEqual([(p["kind"], p["batch"], p["value"]) for p in f["plans"]],
                                 [(state, 0, 1.01), (state, 1, 3.02)])
                self.assertEqual(f["freeValue"], value)
                self.assertEqual(f["events"], f["plans"] if state == "wait" else [])

    def test_separate_plans_respect_minimum_reservations_and_stale_data(self):
        row = fund(100, 80)
        row["shares"].update(scope="all_share_accounts", share_account_count=2,
                             bank_account_count=2, has_on_way=True)
        tx = [order("12-10", "20.5"), order("12-11", 30), order("12-18", "49.5"),
              order("12-18", 20, "8151", True)]
        f = calculate([row], tx)["funds"][0]
        self.assertEqual([(p["kind"], p["qty"]) for p in f["plans"]],
                         [("small", .5), ("ready", 30), ("wait", 49.5)])
        self.assertEqual((f["cap"], f["freeValue"]), (30, 30))
        old = engine.dashboard(snapshot([row], tx), at("12-18T15:25"))["funds"][0]
        self.assertEqual(old["cap"], 0)
        self.assertEqual([p["kind"] for p in old["plans"]], ["small", "check", "wait"])
        self.assertTrue(old["plans"][1]["refresh"])
        self.assertEqual([p["qty"] for p in old["events"]], [49.5])
        for change in [dict(available_shares=81), dict(scope="current_redeemable_stages"),
                       dict(requires_app_handling=True)]:
            bad = dict(row, shares=dict(row["shares"], **change))
            blocked = calculate([bad], tx)["funds"][0]
            self.assertEqual((blocked["cap"], blocked["plans"]), (0, []))

    def test_new_purchase_is_counted_once_until_holding_appears(self):
        tx = [order("12-10", 99), order("12-18", 70, "22", True), order("12-18", 30, "39", True)]
        v = calculate([], tx)
        (f,) = v["funds"]
        self.assertTrue(f["unmatched"])
        self.assertEqual((f["book"], f["lots"], f["cap"], len(f["pending"])), (None, [], 0, 2))
        self.assertEqual((v["position"]["book"], v["position"]["buys"]), (0, 100))
        self.assertIsNone(v["position"]["projected"])
        v = calculate([fund(0)], tx[1:])
        self.assertFalse(v["funds"][0]["unmatched"])
        self.assertEqual(v["position"]["buys"], 100)
        self.assertEqual(v["position"]["projected"], 100)

    def test_percentage_is_neither_shares_nor_money(self):
        for raw in ("50%", "25.00％", "全部", "100元", "0份", None, "-2份", "NaN", "1,2份"):
            with self.subTest(raw=raw):
                sell = dict(order("12-18", 50, "8151", True), applyAmount=raw)
                v = calculate([fund(100)], [order("12-10", 100), sell])
                (f,) = v["funds"]
                (p,) = f["pending"]
                self.assertIsNone(p["qty"])
                self.assertIsNone(p["value"])
                self.assertEqual((f["cap"], f["events"]), (0, []))
                self.assertTrue(
                    all(v["position"][k] is None for k in ("sells", "remaining", "projected"))
                )
                if raw == "50%":
                    self.assertEqual(p["ratio"], raw)
                self.assertIsNone(v["coupons"][0]["amount"])

    def test_malformed_buy_is_not_zero(self):
        t = dict(order("12-18", 10, "39", True), applyAmount="--")
        v = calculate([], [t])
        self.assertIsNone(v["position"]["buys"])
        self.assertIsNone(v["funds"][0]["pending"][0]["qty"])

    def test_confirmed_zero_and_missing_values(self):
        t = order("12-10", 100)
        for raw, expected in [
            (0, 0),
            ("0.00", 0),
            ("0元", 0),
            ("1,200.01", 1200.01),
            ("--", None),
            ("0份", None),
            ("bad", None),
            (None, None),
        ]:
            with self.subTest(raw=raw):
                row = dict(t, actualPayAmount=raw, couponDiscountAmount=raw, charge=raw)
                v = calculate([fund(100)], [row])
                (c,) = v["coupons"]
                self.assertEqual([c[k] for k in ("paid", "discount", "fee")], [expected] * 3)
                self.assertEqual(v["funds"][0]["lots"][0]["coupon"], expected)
        self.assertIsNone(engine.coupons([dict(t, confirmAmount=None)])[0]["amount"])

    def test_conflicting_or_uncertain_order_is_excluded_everywhere(self):
        pending = order("12-18", 10, "22", True)
        confirmed = order("12-10", 10)
        for t in (
            dict(pending, confirmStatus="failed"),
            dict(pending, confirmStatus="cancelled"),
            dict(pending, confirmStatus="partial"),
            dict(pending, confirmStatus="unknown"),
            dict(pending, confirmed=True),
            dict(confirmed, pending=True),
            dict(confirmed, confirmed=False),
            dict(confirmed, listStatus="撤单成功"),
            dict(confirmed, listStatus="确认中"),
            dict(pending, listStatus="成功"),
            dict(confirmed, confirmStatus="in_progress"),
            dict(confirmed, confirmed="false"),
        ):
            with self.subTest(t=t):
                v = calculate([fund(100)], [order("12-10", 100), t])
                (f,) = v["funds"]
                self.assertEqual((f["cap"], f["pending"], f["events"]), (0, [], []))
                self.assertEqual(len(v["coupons"]), 1)
                self.assertEqual(v["couponOmissions"], {"状态待核实": 1})
                self.assertIsNone(v["position"]["projected"])

    def test_consistent_inactive_orders_do_not_block_valid_lots(self):
        tx = [order("12-10", 100)]
        for status, label in (("cancelled", "已撤单"), ("failed", "失败")):
            tx.append(
                dict(order("12-18", 100), confirmed=False, confirmStatus=status, listStatus=label)
            )
        v = calculate([fund(100)], tx)
        self.assertEqual(
            (v["funds"][0]["cap"], len(v["coupons"]), v["couponOmissions"]), (100, 1, {})
        )

    def test_failed_detail_does_not_hide_an_unrelated_pending_purchase(self):
        buy = order("12-18", 120, "22", True)
        for status in ("failed", "cancelled"):
            t = dict(buy, confirmStatus=status, code="000002")
            v = calculate([], [buy, t])
            self.assertEqual(v["position"]["buys"], 120)
            self.assertEqual((len(v["funds"]), len(v["coupons"])), (1, 1))
            self.assertEqual(v["couponOmissions"], {"状态待核实": 1})

    def test_only_valid_confirm_dates_determine_period(self):
        t = order("11-30", 100)
        for day in (None, "", "2026-02-29", "20261201", 20261201, "2026-12-19"):
            with self.subTest(day=day):
                v = calculate([fund(100)], [dict(t, confirmDate=day)])
                self.assertEqual((v["coupons"], v["funds"][0]["cap"]), ([], 0))
                self.assertEqual(sum(v["couponOmissions"].values()), 1)
        confirmed = dict(t, confirmDate="2026-12-01")
        pending = dict(order("12-18", 45, "22", True), confirmDate="2027-01-01")
        rows = engine.coupons([confirmed, pending])
        self.assertEqual(
            [(t["date"], t["pending"], t["amount"]) for t in rows],
            [("2026-12-18", True, 45), ("2026-12-01", False, 100)],
        )

    def test_missing_pending_detail_blocks_estimates(self):
        tx = [order("12-10", 100), dict(order("11-01", 40, "8151", True), error=True)]
        v = calculate([fund(100)], tx)
        self.assertEqual(v["funds"][0]["cap"], 0)
        self.assertIsNone(v["position"]["sells"])
        self.assertEqual(v["couponOmissions"], {"详情缺失": 1})


class CompatibilityTests(TestCase):
    def test_sync_checks_read_shapes_and_retries_conflicting_details(self):
        tx = dict(
            tradeId="test",
            fundCode="000001",
            fundName="测试",
            businessCode="22",
            tradeTime="2026-12-18 10:00:00",
            statusText="已受理",
            onWay=True,
        )
        detail = dict(
            order("12-18", 10, "22", True),
            tradeId="test",
            fundCode="000001",
            confirmStatus="failed",
        )
        row = dict(fundCode="000001", fundName="测试", assetValue="10")
        seen = []

        def fake_cli(cmd, skill, flag, action, body_flag, body):
            self.assertEqual((cmd, flag, body_flag), ("invoke", "--action", "--body"))
            seen.append(action)
            payload = {
                "holding_list": dict(holding_list_result=[row, row]),
                "holding_total": dict(holding_total_result=dict(total="100", fund="20")),
                "trade_list": dict(trade_list_result=dict(trades=[tx], totalCount=1)),
                "trade_detail": dict(trade_detail_result=detail),
                "fund_shares": dict(
                    data=dict(fund_code="000001", total_shares=0, available_shares=0)
                ),
                "query": dict(
                    data=[dict(FCODE="000001")],
                    expansion=dict(trade_info=dict(status={}, fee_rates={}, time_markers={})),
                ),
            }[action]
            return dict(code=0, data=dict(raw_result=dict(body=dict(success=True, **payload))))

        now = at("12-18T15:01")
        with (
            TemporaryDirectory() as td,
            patch.object(data, "DB", Path(td) / "test.db"),
            patch.object(data, "ROOT", Path(td)),
            patch("data.account", return_value="test"),
            patch("data.clock", return_value=now),
            patch("data.skill_guard.check_installation"),
            patch("data.pace"),
            patch("data.page", return_value=""),
            patch("data.refresh_calendar"),
            patch("data.call", side_effect=fake_cli),
        ):
            snap = data.synchronize(lambda _: None, force=True)
            self.assertCountEqual(
                seen,
                [
                    "holding_list",
                    "holding_total",
                    "trade_list",
                    "trade_detail",
                    "fund_shares",
                    "query",
                ],
            )
            self.assertTrue(snap["funds"][0]["duplicate"])
            self.assertEqual(engine.dashboard(snap, now)["coupons"], [])
            detail["confirmStatus"] = "in_progress"
            snap = data.synchronize(lambda _: None, force=True)
            self.assertEqual(seen.count("trade_detail"), 2)
            self.assertEqual(engine.dashboard(snap, now)["position"]["buys"], 10)

    def test_request_contract_rejects_before_any_call(self):
        q = dict(
            tradeType="fund",
            dateType="7",
            startDate="2026-12-01",
            endDate="2026-12-18",
            statu="0",
            busType="0",
            pageSize=500,
        )
        self.assertTrue(skill_guard.valid_request("TRADE_QUERY", "trade_list", {"body": q}))
        with patch("data.call") as call, patch("data.limited") as limited:
            for invalid in (
                dict(status="0"),
                dict(statu=0),
                dict(pageSize=True),
                dict(pageSize=501),
                dict(startDate="2026-12-19"),
                dict(startDate="20261201"),
                dict(endDate="2026-02-29"),
                dict(dateType="3"),
                dict(action="add"),
            ):
                with self.assertRaises(data.Unavailable):
                    data.invoke("TRADE_QUERY", "trade_list", {"body": dict(q, **invalid)})
            for skill, action, request in [
                ("ACCOUNT_HOLDING", "holding_list", {"body": {}}),
                ("TRADE_QUERY", "trade_detail", {"body": q}),
                ("TTFUND_AI_FUND_TRADE", "fund_shares", {"fund_code": "1"}),
                ("TTFUND_BASE_INFOS", "query", {"fcode": "000001", "nav_range": "3n"}),
            ]:
                with self.assertRaises(data.Unavailable):
                    data.invoke(skill, action, request)
            call.assert_not_called()
            limited.assert_not_called()

    def test_installation_changes_stop_sync_before_account_or_business_calls(self):
        with (
            patch("data.limited", return_value=False),
            patch("data.account") as account,
            patch("data.invoke") as invoke,
            patch("channel.cli", return_value=subprocess.CompletedProcess([], 0, "9.9.9")),
        ):
            with self.assertRaisesRegex(data.Unavailable, "版本变化"):
                data.synchronize(lambda _: None)
            account.assert_not_called()
            invoke.assert_not_called()

    def test_manifest_and_document_are_both_checked(self):
        with TemporaryDirectory() as td:
            root = Path(td).resolve()
            folder = root / "TEST/1"
            folder.mkdir(parents=True)
            path = folder / "SKILL.md"
            path.write_text("reviewed")
            archive = folder / "package.zip"
            with zipfile.ZipFile(archive, "w") as z:
                z.write(path, "SKILL.md")
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            baseline = {"TEST": ("1", digest, hashlib.sha256(path.read_bytes()).hexdigest())}
            pkg = dict(
                skill_id="TEST",
                env="prod",
                status="enabled",
                version="1",
                install_path=str(folder), package_name="demo", files=["SKILL.md"],
                sha256=digest,
            )

            manifest = folder / "package-manifest.json"
            manifest.write_text(json.dumps(pkg))
            pins = {"TEST": hashlib.sha256(manifest.read_bytes()).hexdigest()}

            def check(entries):
                with (
                    patch.object(skill_guard, "REVIEWED", baseline),
                    patch.object(skill_guard, "MANIFEST_SHA256", pins),
                    patch.object(skill_guard, "SKILLS", root),
                    patch("channel.cli", side_effect=[
                        subprocess.CompletedProcess([], 0, skill_guard.CLI_VERSION),
                        subprocess.CompletedProcess([], 0, json.dumps(dict(skills=entries))),
                    ]),
                ):
                    skill_guard.check_installation()

            check([pkg])
            for entries in (
                [],
                [pkg, pkg],
                [dict(pkg, version="2")],
                [dict(pkg, env="test")],
                [dict(pkg, status="disabled")],
                [dict(pkg, sha256="other")],
            ):
                with self.assertRaises(skill_guard.Incompatible):
                    check(entries)
            manifest.write_text("{}")
            with self.assertRaises(skill_guard.Incompatible):
                check([pkg])
            manifest.write_text(json.dumps(pkg))
            path.write_text("changed")
            with self.assertRaises(skill_guard.Incompatible):
                check([pkg])
