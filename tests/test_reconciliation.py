"""Redemption status and share reconciliation using synthetic, offline snapshots."""

from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import data
import engine
from test_dashboard import at, fund, order
from test_safety import snapshot


def account(remaining, book, pending=False):
    row = fund(remaining)
    row["assetValue"] = str(book)
    row["shares"].update(scope="all_share_accounts", bank_account_count=1, has_on_way=pending)
    row["rule"].update(confirm="2026-12-24", min="10", keep="10")
    return row


class FullExitTests(TestCase):
    def setUp(self):
        self.now = at("12-22T15:25")
        self.row = account("0", "110.00", True)
        self.row["shares"].update(reference_nav="1.1000", share_account_count=0, bank_account_count=0)
        self.buy = dict(order("12-15", 100), order="buy")
        self.sale = dict(order("12-18", 100, "8151", True), order="sale",
                         listStatus="申请成功", detailStatus="活期宝充值受理成功", confirmVol=None)
        self.detail = dict(self.sale, confirmed=True, confirmStatus="confirmed",
                           confirmVol="100.00", confirmDate="2026-12-22", confirmAmount="110.00",
                           detailStatus="赎回金额确认、充值确认、开始计算收益")
        self.last = snapshot([self.row], [self.buy, self.sale])

    def check(self, *details):
        data.check_holdings(self.last, [], list(details), self.now.date())

    def test_reconciled_exit_keeps_original_status_and_other_funds_live(self):
        original = deepcopy((self.last, self.detail))
        self.check(self.buy, self.detail)
        self.assertEqual(original, (self.last, self.detail))
        self.assertEqual(data.trade_state(self.detail), "review")
        other = dict(account(100, 100), fundCode="000002")
        other_buy = dict(order("12-10", 100), code="000002")
        snap = snapshot([other], [other_buy, self.buy, self.detail])
        snap["started"] = snap["at"] = self.now.isoformat()
        view = engine.dashboard(snap, self.now)
        self.assertFalse(view["stale"])
        self.assertEqual([(f["code"], f["cap"]) for f in view["funds"]], [("000002", 100)])
        self.assertEqual(view["couponOmissions"], {"状态待核实": 1})
        self.assertTrue(all(t["buy"] for t in view["coupons"]))
        review, = view["position"]["reviewSales"]
        self.assertTrue(review["detailConfirmed"])
        self.assertIsNone(view["position"]["sells"])
        self.assertIsNone(view["position"]["projected"])

    def test_same_proof_for_reserved_gross_and_staged_shares(self):
        self.row["shares"]["total_shares"] = "100"
        self.check(self.detail, self.buy)
        self.row["shares"].update(
            scope="current_redeemable_stages", total_shares=None, available_shares=None,
            availability_reason_code="trade_fund_shares_no_current_redeemable_stage",
        )
        self.check(self.detail, self.buy)
        with self.assertRaises(data.Unavailable):
            self.check(self.buy, dict(self.detail, confirmVol="99"))

    def test_conflict_alone_cannot_explain_missing_holding(self):
        for changes in (
            dict(confirmed=False), dict(confirmStatus="partial"), dict(detailStatus="部分确认成功"),
            dict(detailStatus="处理中"), dict(listStatus="已撤单"), dict(order="other"),
            dict(confirmDate=None), dict(confirmDate="2026-12-23"), dict(confirmDate="2026-12-17"),
            dict(at="2026-12-17 10:00:00"), dict(applyAmount="100元"), dict(confirmVol="99"),
            dict(error=True), dict(kind="22"),
        ):
            with self.subTest(changes=changes), self.assertRaises(data.Unavailable):
                self.check(self.buy, dict(self.detail, **changes))
        for changes in (
            dict(total_shares=99), dict(available_shares=1), dict(scope=None),
            dict(has_on_way=False), dict(share_account_count=2), dict(reference_nav="1.09"),
        ):
            with self.subTest(changes=changes), patch.dict(self.row["shares"], changes):
                with self.assertRaises(data.Unavailable):
                    self.check(self.buy, self.detail)
        with self.assertRaises(data.Unavailable):
            self.check(self.detail)
        with self.assertRaises(data.Unavailable):
            self.check(self.detail, self.buy, dict(self.buy, order="extra"))
        self.buy["confirmDate"] = "2026-12-21"
        with self.assertRaises(data.Unavailable):
            self.check(self.buy, self.detail)

    def test_missing_holding_rechecks_cached_pending_sale_until_list_catches_up(self):
        buys = dict(tradeId="b", fundCode="000001", fundName="测试", businessCode="22",
                    tradeTime=self.buy["at"], onWay=False, statusText="成功")
        sale = dict(buys, tradeId="s", businessCode="8151", tradeTime=self.sale["at"],
                    onWay=True, statusText="申请成功")
        source = {"b": self.buy, "s": self.sale}
        reads = []

        def query(skill, action, params):
            if action == "holding_list":
                return {"holding_list_result": []}
            self.assertEqual(action, "trade_detail")
            key = params["body"]["tradeId"]
            reads.append(key)
            t = source[key]
            return {"trade_detail_result": dict(t, tradeId=key, fundCode=t["code"],
                                                 statusText=t.get("detailStatus", "成功"))}

        with (
            TemporaryDirectory() as tmp,
            patch.object(data, "ROOT", Path(tmp)),
            patch.object(data, "DB", Path(tmp) / "test.db"),
            patch.object(data, "clock", return_value=self.now),
            patch.object(data, "account", return_value="demo"),
            patch.object(data.skill_guard, "check_installation"),
            patch.object(data, "history", return_value=[buys, sale]),
            patch.object(data, "refresh_calendar"),
            patch.object(data, "invoke", side_effect=query),
        ):
            old = snapshot([self.row], [data.parse_detail(t, "demo") for t in (buys, sale)])
            data.save("owner", "demo")
            data.save("snapshot", old)
            persisted = data.load("snapshot")
            with self.assertRaises(data.Unavailable):
                data.synchronize(lambda _: None, force=True)
            self.assertEqual(data.load("snapshot"), persisted)
            source["s"] = self.detail
            for _ in range(2):
                current = data.synchronize(lambda _: None, force=True)
                self.assertEqual(current["funds"], [])
                self.assertEqual(data.trade_state(current["trades"][0]), "review")
            sale.update(onWay=False, statusText="成功")
            final = data.synchronize(lambda _: None, force=True)
            self.assertEqual(data.trade_state(final["trades"][0]), "confirmed")
            view = engine.dashboard(final, self.now)
            self.assertNotIn("reviewSales", view["position"])
            self.assertEqual([t["amount"] for t in view["coupons"] if not t["buy"]], [110])
            self.assertEqual(reads.count("b"), 1)
            self.assertEqual(reads.count("s"), 5)


class ReconciliationTests(TestCase):
    def setUp(self):
        self.now = at("12-22T15:25")
        self.sale = dict(order("12-22", 100, "8151"), at="2026-12-18 16:30:00",
                         pending=True, listStatus="申请成功", businessType="卖出(极速)",
                         detailStatus="赎回金额确认、充值确认、开始计算收益")
        self.orders = [
            order("12-15", "100.71"), order("12-17", 80), order("12-21", 90), self.sale,
        ]
        self.net_orders = [
            order("12-16", 100), order("12-21", 100, "T1"), order("12-21", 100, "T2"),
            order("12-22", 120, "39"), order("12-21", 100, "8151", True),
        ]

    def view(self, row, trades=None, later=0):
        snap = snapshot([row], self.orders if trades is None else trades)
        snap["started"] = snap["at"] = self.now.isoformat()
        before = deepcopy(snap)
        view = engine.dashboard(snap, self.now + timedelta(minutes=later))
        self.assertEqual(snap, before)
        return view

    def test_sync_sale_splits_fifo_without_promoting_unverified_trade(self):
        v = self.view(account("170.71", "170.71"))
        (f,) = v["funds"]
        self.assertEqual((f["status"], f["balance"]["kind"]), ("sync", "sync"))
        self.assertEqual((f["cap"], f["pending"], f["events"], f["arrival"]), (0, [], [], {}))
        self.assertEqual([l["volume"] for l in f["lots"]], [.71, 80, 90])
        self.assertTrue(all(not l["portion"] and l["estimatedRate"] is None for l in f["lots"]))
        first, later = f["plans"]
        self.assertEqual((first["kind"], first["value"], first["qty"]), ("check", 80.71, 80.71))
        self.assertEqual(first["parts"], [{"lot": 0, "qty": .71}, {"lot": 1, "qty": 80}])
        self.assertEqual((later["day"], later["qty"]), ("2026-12-24", 90))
        self.assertTrue(first["sync"] and later["sync"])
        self.assertEqual(v["calendar"][2]["syncEvents"], [later])
        self.assertFalse(any(day["events"] for day in v["calendar"]))
        self.assertEqual(data.trade_state(self.sale), "review")
        self.assertTrue(all(t["buy"] for t in v["coupons"]))
        self.assertEqual(v["couponOmissions"], {"状态待核实": 1})
        self.assertEqual(len(v["position"]["reviewSales"]), 1)
        self.assertIsNone(v["position"]["sells"])
        self.assertIsNone(v["position"]["projected"])

    def test_current_eligibility_is_independent_of_previous_sale_reporting(self):
        row = account("170.71", "170.71")
        row["shares"]["requires_app_handling"] = False
        row["rule"]["period"] = "20261222pm"
        v = self.view(row)
        (f,) = v["funds"]
        first, later = f["plans"]
        self.assertTrue(first["canApply"])
        self.assertFalse(later.get("canApply"))
        self.assertEqual([l["estimatedRate"] for l in f["lots"]], ["0.00%", "0.00%", "1.50%"])
        self.assertEqual((f["cap"], f["events"], f["pending"]), (0, [], []))
        self.assertEqual(len(v["position"]["reviewSales"]), 1)
        self.assertEqual(v["couponOmissions"], {"状态待核实": 1})
        self.assertFalse(self.view(row, later=21)["funds"][0]["plans"][0]["canApply"])
        for group, key, value in (
            ("shares", "requires_app_handling", True), ("shares", "requires_app_handling", None),
            ("rule", "status", "暂停赎回"), ("rule", "period", "20261222am"),
            ("rule", "confirm", "2026-12-23"), ("rule", "publicFees", None),
            ("rule", "min", "90"), ("shares", "available_shares", "170.70"),
        ):
            with self.subTest(key=key, value=value):
                bad = deepcopy(row)
                bad[group][key] = value
                result = self.view(bad)["funds"][0]
                self.assertFalse(any(p.get("canApply") for p in result["plans"]))
                self.assertEqual(result["cap"], 0)

    def test_sync_recovers_once_and_never_releases_stale_value(self):
        row = account("170.71", "170.71")
        stale = self.view(row, later=21)["funds"][0]
        self.assertEqual(stale["cap"], 0)
        self.assertIsNone(stale["plans"][0]["value"])
        self.sale.update(pending=False, listStatus="成功")
        v = self.view(row)
        (f,) = v["funds"]
        self.assertEqual((f["status"], f["cap"], f["balance"]), ("ready", 80.71, None))
        self.assertEqual([p["qty"] for p in f["plans"]], [80.71, 90])
        self.assertEqual(v["calendar"][2]["syncEvents"], [])
        self.assertEqual(len(v["calendar"][2]["events"]), 1)
        self.assertNotIn("reviewSales", v["position"])
        self.assertEqual(v["position"]["remaining"], 170.71)

    def test_mismatch_reports_the_residual_after_candidate_not_the_whole_sale(self):
        row = account("169.71", "170.71")
        f = self.view(row)["funds"][0]
        self.assertEqual((f["status"], f["cap"], f["plans"]), ("review", 0, []))
        self.assertEqual(f["balance"], dict(kind="gap", field="available", expected=170.71,
                                            actual=169.71, difference=1))
        row["shares"].update(available_shares="170.71")
        self.assertEqual(self.view(row)["funds"][0]["balance"]["field"], "total")

    def test_unverified_redemptions_stay_blocked(self):
        row = account("170.71", "170.71")
        for change in (
            dict(kind="22"), dict(listStatus="已撤单"), dict(detailStatus="部分确认"),
            dict(detailStatus="处理中"), dict(detailStatus=None), dict(confirmed=False),
            dict(confirmStatus="cancelled"), dict(confirmDate="2026-12-23"),
            dict(confirmDate="2026-12-17"), dict(confirmDate=None), dict(applyAmount="100元"),
            dict(applyAmount="100%"), dict(confirmVol="99"), dict(confirmVol=None),
            dict(at="2026-12-14 09:00:00"),
        ):
            with self.subTest(change=change):
                tx = self.orders[:-1] + [dict(self.sale, **change)]
                f = self.view(row, tx)["funds"][0]
                self.assertEqual((f["cap"], f["status"], f["plans"]), (0, "review", []))
        for extra in (self.sale, order("12-21", 1, "22", True), dict(order("12-01", 1), error=True)):
            f = self.view(row, self.orders + [extra])["funds"][0]
            self.assertEqual((f["cap"], f["plans"]), (0, []))

    def test_net_and_gross_pending_totals_give_same_remaining_lot(self):
        row = account(120, 220, True)
        for gross in (True, False):
            with self.subTest(gross=gross):
                row["shares"]["total_shares"] = 220 if gross else 120
                v = self.view(row, self.net_orders)
                (f,) = v["funds"]
                self.assertEqual((f["issues"], f["status"], f["next"]), ([], "wait", "2026-12-25"))
                self.assertEqual([(l["volume"], l["age"]) for l in f["lots"]], [(120, 1)])
                self.assertEqual([p["qty"] for p in f["events"]], [120])
                self.assertEqual((v["position"]["sells"], v["position"]["remaining"]), (100, 120))
                if gross:
                    self.assertIsNone(f["balance"])
                else:
                    self.assertEqual(f["balance"], dict(kind="net", deducted=100, total=220, remaining=120))
        self.net_orders[-1].update(confirmed=True, pending=False, confirmStatus="confirmed",
                                   confirmDate="2026-12-22")
        v = self.view(account(120, 120), self.net_orders)
        self.assertIsNone(v["funds"][0]["balance"])
        self.assertEqual((v["position"]["sells"], v["position"]["remaining"]), (0, 120))

    def test_ambiguous_account_or_book_does_not_override_checks(self):
        for row, trades in ((account(120, 220, True), self.net_orders),
                            (account("170.71", "170.71"), self.orders)):
            for field, value in (
                ("bank_account_count", 2), ("share_account_count", 2), ("scope", None),
                ("reference_nav", None), ("has_on_way", not row["shares"]["has_on_way"]),
                ("requires_app_handling", True), ("available_shares", None),
            ):
                with self.subTest(field=field, value=value):
                    bad = deepcopy(row)
                    bad["shares"][field] = value
                    f = self.view(bad, trades)["funds"][0]
                    self.assertEqual((f["cap"], f["plans"], f["status"]), (0, [], "review"))
            with self.subTest(total=row["assetValue"]):
                bad = dict(row, assetValue=str(float(row["assetValue"]) + .04))
                f = self.view(bad, trades)["funds"][0]
                self.assertEqual((f["plans"], f["balance"]["field"]), ([], "book"))

    def test_net_reservations_are_not_counted_twice_with_multiple_orders(self):
        tx = [order("12-10", 100), order("12-17", 20, "24", True),
              order("12-18", 30, "8151", True), order("12-18", 10, "39", True)]
        v = self.view(account(50, 110, True), tx)
        (f,) = v["funds"]
        self.assertEqual((f["balance"]["deducted"], f["cap"]), (50, 50))
        self.assertEqual((v["position"]["sells"], v["position"]["projected"]), (50, 60))
