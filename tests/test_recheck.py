"""Offline regression coverage for missing rows, payment gaps, tiered fees and settlement."""

import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test_dashboard import at, fund, order
from test_safety import calculate, snapshot

import data
import engine
import skill_guard


def paid(day, size, key, kind="22", pending=False):
    return dict(order(day, size, kind, pending), order=key)


def multirate(limit):
    f = fund(100)
    f["rule"].update(
        fees=[
            {"time": "持有期限 < 7天", "rate": "1.50%"},
            {"time": f"7天 ≤ 持有期限 < {limit}天", "rate": "0.50%"},
            {"time": f"持有期限 ≥ {limit}天", "rate": "0.00%"},
        ],
        publicFees=f"小于7天 1.5% 大于等于7天小于{limit}天 0.50% 大于等于{limit}天 0.00%",
    )
    return f


class StagedExit(unittest.TestCase):
    today = date(2026, 12, 18)

    def setUp(self):
        self.row = fund(None)
        self.row.update(fundName="测试同业存单7天持有期", assetValue="1,123.40")
        self.row["shares"].update(
            scope="current_redeemable_stages", has_on_way=True,
            availability_reason_code="trade_fund_shares_no_current_redeemable_stage",
            reference_nav=None, share_account_count=0, bank_account_count=0,
        )
        self.row["rule"]["nav"] = "1.1234"
        self.buy = paid("12-01", 1000, "buy")
        self.sale = paid("12-15", "1,000.00", "sell", "8151", True)
        self.sale["confirmVol"] = None
        self.closed = dict(paid("12-18", 1000, "sell", "8151"), at=self.sale["at"])
        self.last = snapshot([self.row], [self.sale, self.buy])

    def check(self, *details):
        data.check_holdings(self.last, [], list(details), self.today)

    def test_full_exit_when_no_redeemable_stage_was_reported(self):
        self.check(self.closed, self.buy)
        self.assertIsNone(self.row["shares"]["total_shares"])
        self.assertTrue(self.sale["pending"])
        self.assertFalse(self.closed["pending"])

    def test_prior_sales_and_multiple_pending_orders(self):
        first = paid("12-01", 1200, "first")
        earlier = paid("12-10", 200, "earlier", "24")
        a, b = (paid("12-15", qty, key, "24", True) for qty, key in [(400, "a"), (600, "b")])
        one, two = (dict(t, pending=False, confirmed=True, confirmStatus="confirmed",
                         confirmDate="2026-12-18") for t in (a, b))
        self.last["trades"] = [first, earlier, a, b]
        self.check(one, two, first, earlier)
        with self.assertRaises(data.Unavailable):
            self.check(one, first, earlier)
        with self.assertRaises(data.Unavailable):
            self.check(dict(one, confirmVol="401"), dict(two, confirmVol="599"), first, earlier)

    def test_refuse_uncertain_or_changed_orders(self):
        for changes in (
            dict(order="different"), dict(code="000002"), dict(kind="24"), dict(error=True),
            dict(confirmVol="999.99"), dict(confirmVol="1000元"), dict(applyAmount="100%"),
            dict(confirmDate=None), dict(confirmDate="2026-12-19"), dict(confirmDate="2026-12-14"),
            dict(listStatus="部分确认成功"), dict(pending=True), dict(confirmed=False),
        ):
            with self.subTest(changes=changes), self.assertRaises(data.Unavailable):
                self.check(self.buy, dict(self.closed, **changes))
        for details in (
            [self.buy], [self.closed], [self.closed, self.closed, self.buy],
            [self.buy, self.closed, paid("12-17", 1, "extra", pending=True)],
            [self.buy, self.closed, paid("12-17", 10, "move", "T1")],
            [dict(self.buy, confirmVol="1001"), self.closed],
        ):
            with self.assertRaises(data.Unavailable):
                self.check(*details)

    def test_pending_sale_must_cover_entire_prior_balance(self):
        self.sale["applyAmount"] = "999份"
        with self.assertRaises(data.Unavailable):
            self.check(self.buy, dict(self.closed, applyAmount="999份", confirmVol="999"))
        with self.assertRaises(data.Unavailable):
            self.check(self.buy, self.closed)

    def test_missing_shares_alone_never_prove_liquidation(self):
        for changes in (
            dict(scope="all_share_accounts"), dict(availability_reason_code="unknown"),
            dict(available_shares=1), dict(has_on_way=False), dict(share_account_count=2),
            dict(bank_account_count=2), dict(total_shares="--"),
        ):
            with self.subTest(changes=changes), patch.dict(self.row["shares"], changes):
                with self.assertRaises(data.Unavailable):
                    self.check(self.buy, self.closed)
        for changes in (dict(duplicate=True), dict(assetValue="1123.43"), dict(rule={}),
                        dict(assetValue=None), dict(shares={})):
            with self.subTest(changes=changes), patch.dict(self.row, changes):
                with self.assertRaises(data.Unavailable):
                    self.check(self.buy, self.closed)
        self.row["assetValue"] = "1123.42"
        self.check(self.buy, self.closed)


class Coverage(unittest.TestCase):
    def test_comparison_is_by_order_and_intersection(self):
        now = date(2026, 12, 18)
        last = {
            "trades": [
                paid("12-01", 100, "A"),
                paid("12-12", 100, "B"),
                paid("12-16", 10, "C", pending=True),
            ]
        }
        with self.assertRaises(data.Unavailable):
            data.check_history(last, {"A", "C", "D"}, date(2026, 12, 1), now)
        data.check_history(last, {"B"}, date(2026, 12, 2), now)
        data.check_history(last, {"A", "B"}, date(2026, 12, 1), now)

    def test_other_activity_and_partial_sales_cannot_explain_disappearing_fund(self):
        today = date(2026, 12, 18)
        old = paid("12-01", 100, "a")
        last = snapshot([fund(100)], [old])
        other = dict(fund(200), fundCode="000002")
        for sale in (
            paid("12-17", 10, "b", "24"),
            paid("12-17", 100, "b", "24", True),
            dict(paid("12-17", 100, "b", "24"), code="000002"),
            paid("12-21", 100, "b", "24"),
        ):
            with self.assertRaises(data.Unavailable):
                data.check_holdings(last, [other], [old, sale], today)
        data.check_holdings(last, [], [old, paid("12-17", 100, "b", "24")], today)

    def test_all_reserved_and_cancelled_initial_buy(self):
        today = date(2026, 12, 18)
        sell = paid("12-15", 100, "q", "8151", True)
        last = snapshot([fund(0)], [sell])
        data.check_holdings(last, [], [paid("12-18", 100, "q", "8151")], today)
        with self.assertRaises(data.Unavailable):
            data.check_holdings(last, [], [paid("12-18", 50, "q", "8151")], today)
        buy = paid("12-15", 100, "p", pending=True)
        last = snapshot([fund(0)], [buy])
        cancelled = dict(buy, pending=False, confirmStatus="cancelled", listStatus="已撤单")
        data.check_holdings(last, [], [cancelled], today)
        with self.assertRaises(data.Unavailable):
            data.check_holdings(last, [], [], today)

    def test_partial_status_text_even_when_detail_is_still_in_progress(self):
        original = order("12-18", 100, "22", True)
        for field in ("listStatus", "detailStatus"):
            for text in ("部分确认成功", "部分确认", "部 分 成 功"):
                v = calculate([], [dict(original, **{field: text})])
                self.assertEqual(v["coupons"], [])
                self.assertIsNone(v["position"]["buys"])
                self.assertEqual(v["couponOmissions"], {"状态待核实": 1})
        for label in ("申请成功", "已受理(支付完成)", "已受理（支付完成）"):
            self.assertEqual(data.trade_state(dict(original, listStatus=label)), "pending")

    def test_detail_text_conflicts_are_excluded(self):
        for text in ("已确认", "确认成功", "已撤单", "确认失败"):
            item = dict(order("12-18", 100, "22", True), listStatus="申请成功", detailStatus=text)
            self.assertEqual(data.trade_state(item), "review")
        good = dict(
            order("12-18", 100, "22", True), listStatus="申请成功", detailStatus="申请受理成功"
        )
        self.assertEqual(data.trade_state(good), "pending")

    def test_status_and_payment_are_independent(self):
        old = dict(
            order("11-06", 100, "39"),
            confirmDate="2026-11-09",
            actualPayAmount=None,
            couponDiscountAmount=None,
        )
        late = dict(order("12-11", 100, "39", True), at="2026-12-11 16:00:00")
        report = engine.coupons([old, late])
        self.assertEqual(
            [(r["pending"], r["date"], r["paid"], r["discount"]) for r in report],
            [(True, "2026-12-11", 99, 1), (False, "2026-11-09", None, None)],
        )

    def test_optional_retry_only_once_keeps_verified_fields_and_never_retries_zero(self):
        row = {
            "tradeId": "x",
            "fundCode": "000001",
            "statusText": "成功",
            "onWay": False,
            "tradeTime": "2026-12-01 09:00:00",
            "fundName": "测试",
            "businessCode": "22",
        }
        detail = dict(order("12-02", 100), fundCode="000001", tradeId="x", actualPayAmount=None)
        with (
            TemporaryDirectory() as tmp,
            patch.object(data, "ROOT", Path(tmp)),
            patch.object(data, "DB", Path(tmp) / "tmp.db"),
            patch.object(data, "clock", return_value=at("12-18T09:40")) as clock,
            patch.object(data, "invoke", return_value={"trade_detail_result": detail}) as read,
        ):
            t = data.parse_detail(row, "fake")
            self.assertTrue(data.needs_payment(t))
            data.parse_detail(row, "fake", True)
            self.assertEqual(read.call_count, 1)
            clock.return_value = at("12-21T09:40")
            read.side_effect = data.Unavailable
            cached = data.parse_detail(row, "fake", True)
            self.assertTrue(cached["confirmed"])
            self.assertEqual(cached["couponDiscountAmount"], "1.00")
            data.parse_detail(row, "fake", True)
            self.assertEqual(read.call_count, 2)
            clock.return_value = at("12-22T09:40")
            read.side_effect = None
            detail.update(actualPayAmount=0, couponDiscountAmount=None)
            final = data.parse_detail(row, "fake", True)
            self.assertFalse(data.needs_payment(final))
            self.assertEqual(final["couponDiscountAmount"], "1.00")
            self.assertEqual(final["actualPayAmount"], 0)

    def test_payment_rechecks_rotate_and_respect_cap(self):
        rows = [dict(paid("12-01", 10, str(i)), actualPayAmount=None) for i in range(6)]
        rows[0]["paymentChecked"] = "2026-12-18"
        rows[1]["paymentChecked"] = "2026-12-17"
        keys = data.payment_rechecks({"trades": rows}, at("12-18T09:40"), set("012345"))
        self.assertEqual(keys, {"2", "3", "4"})

    def test_account_reconciliation_and_denominator(self):
        payload = {"total": "1,000.00", "fund": "100.00"}
        with patch.object(data, "invoke", return_value={"holding_total_result": payload}):
            total = data.account_total([fund(100)])
            p = {"book": 100, "remaining": 60, "projected": 90}
            self.assertEqual(
                engine.allocation(p, total), {"total": 1000, "remaining": 6, "projected": 9}
            )
            for x in (0, None, "--", -5, 50):
                self.assertIsNone(engine.allocation(p, x))
            payload["fund"] = "149"
            with self.assertRaises(data.Unavailable):
                data.account_total([fund(100)])


class FeeAndCash(unittest.TestCase):
    def test_inclusive_day_upper_bound_needs_continuous_matching_rates(self):
        f = fund(100)
        rule = f["rule"]
        rule["fees"][0]["time"] = "持有期限 ≤ 6天"
        for upper in ("小于等于6天", "小于7天"):
            rule["publicFees"] = f"{upper} 1.50% 大于等于7天 0.00%"
            for bought, rate, cap in [("12-16", "1.50%", 0), ("12-15", "0.00%", 100)]:
                v = calculate([f], [order(bought, 100)])["funds"][0]
                self.assertEqual((v["days"], v["lots"][0]["estimatedRate"], v["cap"]),
                                 (7, rate, cap))
        for public in ("小于等于5天 1.50%", "小于等于7天 1.50%", "小于等于6天 0.50%"):
            rule["publicFees"] = public + " 大于等于7天 0.00%"
            self.assertEqual(engine.fee_schedule(rule), [])
        for end in (5, 7):
            rule["fees"][0]["time"] = f"持有期限 ≤ {end}天"
            rule["publicFees"] = f"小于等于{end}天 1.50% 大于等于7天 0.00%"
            self.assertEqual(engine.fee_schedule(rule), [])

    def test_long_holds_boundaries_and_tiers(self):
        for limit, buy in ((30, "11-20"), (60, "10-21")):
            # Both limits land on Sunday 12/20. The first eligible confirmation is Monday.
            for when, confirm, expected in [
                ("12-17T14:59", "12-18", 0),
                ("12-17T15:01", "12-21", 100),
                ("12-18T14:59", "12-21", 100),
            ]:
                f = multirate(limit)
                f["rule"]["confirm"] = "2026-" + confirm
                m = engine.Market({"2026": data.BASE_CLOSURES[2026]})
                r = engine.one_fund(f, [order(buy, 100)], m, at(when), False)
                self.assertEqual((r["cap"], r["days"]), (expected, limit))
                self.assertEqual(r["lots"][0]["estimatedRate"], "0.00%" if expected else "0.50%")
                self.assertEqual(r["lots"][0]["early"], "2026-12-17")
                self.assertEqual(r["lots"][0]["safe"], "2026-12-21")
        for bought, rate in [("12-16", "1.50%"), ("12-15", "0.50%"), ("11-20", "0.00%")]:
            f = calculate([multirate(30)], [order(bought, 100)])["funds"][0]
            self.assertEqual(f["lots"][0]["estimatedRate"], rate)

    def test_conflicting_or_non_contiguous_fees_block(self):
        for field, value in [
            ("time", "6天 ≤ 持有期限 < 30天"),
            ("time", "8天 ≤ 持有期限 < 30天"),
            ("rate", "1.00%"),
            ("money", "大于100元"),
        ]:
            f = multirate(30)
            f["rule"]["fees"][1][field] = value
            r = calculate([f], [order("11-01", 100)])["funds"][0]
            self.assertEqual((r["cap"], r["events"], r["lots"][0]["estimatedRate"]), (0, [], None))

    def test_arrival_routes_and_weekend_projection(self):
        f = fund(100)
        f["rule"]["arrival"] = {"wallet": "2026-12-22", "bank": "2026-12-23", "fast": "2026-12-18"}
        r = calculate([f], [order("12-18", 100)])["funds"][0]
        self.assertEqual(r["arrival"], f["rule"]["arrival"])
        e = r["events"][0]
        self.assertEqual(e["confirm"], "2026-12-25")
        self.assertEqual(e["arrival"], {"wallet": "2026-12-25", "bank": "2026-12-28"})
        s = snapshot([f], [order("12-18", 100)])
        old = engine.dashboard(s, at("12-18T15:22"))["funds"][0]
        self.assertFalse(old["arrival"] or old["events"][0]["arrival"])

    def test_calendar_matching_and_filtering(self):
        sale = paid("12-18", 10, "sale", "24", True)
        row = {
            "fundCode": "000001",
            "appTime": sale["at"],
            "transferTime": "2026-12-22 12:00:00",
            "transferStateText": "预计到账",
            "cashBankInfo": "never expose",
        }
        for rows, found in [
            ([row], True),
            ([row, row], False),
            ([], False),
            ([dict(row, appTime="2026-12-18 08:00:00")], False),
            ([dict(row, existedExceptionTransferState=True)], False),
        ]:
            result = {"cash_calendar_result": {"totalCount": len(rows), "trades": rows}}
            item = dict(sale)
            with patch.object(data, "invoke", return_value=result) as mock:
                data.cash_transfers([item], at("12-18T15:01"))
                self.assertTrue(skill_guard.valid_request(*mock.call_args.args))
            self.assertEqual("transfer" in item, found)
            if found:
                self.assertEqual(
                    item["transfer"], {"state": "预计到账", "time": "2026-12-22 12:00"}
                )

    def test_only_narrow_read_parameters(self):
        q = {"month": "2026-12", "pageType": "2", "cashType": "1", "pageIndex": 1, "pageSize": 20}
        self.assertTrue(skill_guard.valid_request("ACCOUNT_HOLDING", "holding_total", {}))
        self.assertFalse(
            skill_guard.valid_request("ACCOUNT_HOLDING", "holding_total", {"body": {}})
        )
        for invalid in (
            {"month": "2026-13"},
            {"pageType": "1"},
            {"cashType": "5"},
            {"statu": "0"},
            {"pageIndex": True},
        ):
            self.assertFalse(
                skill_guard.valid_request(
                    "TRADE_QUERY", "cash_calendar", {"body": dict(q, **invalid)}
                )
            )

    def test_unverified_calendar_then_published_holiday(self):
        f = multirate(30)
        s = snapshot([f], [order("12-02", 100)])
        early = engine.dashboard(s, at("12-18T15:01"))["funds"][0]
        self.assertTrue(early["lots"][0]["provisional"])
        self.assertIsNone(early["events"][0]["confirm"])
        s["calendar"]["2027"] = [[1, 1, 1, 3]]  # simulated only
        later = engine.dashboard(s, at("12-18T15:01"))["funds"][0]
        self.assertFalse(later["lots"][0]["provisional"])
        self.assertEqual(later["lots"][0]["safe"], "2027-01-04")

    def test_mature_staged_product_requires_positive_open_shares(self):
        f = dict(fund(100), fundCode="015644", fundName="测试7天持有期")
        f["shares"].update(scope="current_redeemable_stages")
        f["rule"].update(fees=[{"time": "", "rate": "0.00%"}], publicFees="--- 0.00%")
        t = dict(order("12-10", 100), code="015644")
        self.assertEqual(calculate([f], [t])["funds"][0]["cap"], 100)
        f["shares"].update(available_shares=None, total_shares=None)
        self.assertEqual(calculate([f], [t])["funds"][0]["cap"], 0)

    def test_intentional_expiry_at_twenty_minutes_and_cutoff(self):
        s = snapshot([fund(100)], [order("12-03", 100)])
        for start, check, stale in [
            ("09:40", "10:00", False),
            ("09:40", "10:01", True),
            ("14:59", "15:00", True),
            ("15:10", "15:31", True),
        ]:
            s["started"] = at("12-18T" + start).isoformat()
            self.assertEqual(engine.dashboard(s, at("12-18T" + check))["stale"], stale)

    def test_cutoff_keeps_only_waiting_progress_until_refresh(self):
        row = fund("200.45")
        row["rule"].update(confirm="2026-12-24", period="20261223am")
        s = snapshot([row], [order("12-10", "0.45"), order("12-21", 100), order("12-23", 100)])
        s["started"] = s["at"] = at("12-23T09:40").isoformat()
        now = at("12-23T15:00")
        view = engine.dashboard(s, now)
        f = view["funds"][0]
        self.assertTrue(view["stale"])
        self.assertEqual(f["waitingProgress"], [
            {"day": "2026-12-24", "lots": [0, 1]},
            {"day": "2026-12-28", "lots": [2]},
        ])
        self.assertEqual((f["cap"], f["plans"], f["events"], f["status"]), (0, [], [], "review"))
        self.assertFalse(any(day["events"] for day in view["calendar"]))
        self.assertTrue(all(not lot["portion"] and lot["estimatedRate"] is None for lot in f["lots"]))
        midnight = engine.dashboard(s, at("12-24T00:00"))["funds"][0]
        self.assertEqual(midnight["waitingProgress"], f["waitingProgress"])
        self.assertNotIn("waitingProgress", engine.dashboard(s, at("12-24T15:00"))["funds"][0])
        self.assertNotIn("waitingProgress", engine.dashboard(s, now, broken=True)["funds"][0])
        row["rule"]["confirm"] = "2026-12-22"
        self.assertFalse(engine.dashboard(s, now)["funds"][0].get("waitingProgress"))
        row["rule"].update(confirm="2026-12-25", period="20261223pm")
        s["started"] = s["at"] = at("12-23T15:10").isoformat()
        fresh = engine.dashboard(s, at("12-23T15:10"))["funds"][0]
        self.assertNotIn("waitingProgress", fresh)
        self.assertEqual([p["day"] for p in fresh["plans"]], ["2026-12-24", "2026-12-28"])
