"""Paid redemptions are hypothetical and independent of the fee-free schedule."""

import unittest

import engine
from test_dashboard import at, fund, order
from test_recheck import multirate
from test_safety import calculate, snapshot


class EarlyEstimateTests(unittest.TestCase):
    def test_strict_comparison_after_rounding_to_fen(self):
        f = multirate(30)
        f["shares"]["reference_nav"] = "1.01"  # 101.00 × 0.50% = 0.505 → 0.51
        for coupon in (None, "", "0", "0.50", "0.51", "0.52"):
            with self.subTest(coupon=coupon):
                t = dict(order("12-15", 100), couponDiscountAmount=coupon)
                lot = calculate([f], [t])["funds"][0]["lots"][0]
                self.assertEqual("earlyEstimate" in lot, coupon == "0.52")
        self.assertEqual(lot["earlyEstimate"]["balance"], 0.01)

    def test_reward_is_the_coupon_less_the_fee_for_the_applicable_tier(self):
        f = multirate(30)
        f["rule"]["fees"][1]["rate"] = "0.10%"
        f["rule"]["publicFees"] = f["rule"]["publicFees"].replace("0.50%", "0.10%")
        f["shares"].update(total_shares="800.00", available_shares="800.00", reference_nav="1.2500")
        buy = dict(order("12-15", "800.00"), couponDiscountAmount="3", actualPayAmount="997")
        result = calculate([f], [buy])["funds"][0]
        e = result["lots"][0]["earlyEstimate"]
        self.assertEqual((e["start"], e["confirm"], e["billing"]), (None, "2026-12-22", 7))
        self.assertEqual((e["rate"], e["fee"], e["balance"]), ("0.10%", 1.00, 2.00))
        self.assertNotIn("profit", e)
        self.assertNotIn("daily", e)
        self.assertEqual((result["cap"], result["lots"][0]["portion"]), (0, 0))

    def test_future_tier_is_separate_from_current_rate_and_free_calendar(self):
        f = multirate(30)
        buy = order("12-16", 100)
        result = calculate([f], [buy])["funds"][0]
        lot = result["lots"][0]
        self.assertEqual(lot["estimatedRate"], "1.50%")
        e = lot["earlyEstimate"]
        self.assertEqual((e["start"], e["confirm"], e["rate"]), ("2026-12-21", "2026-12-23", "0.50%"))
        self.assertNotEqual(lot["early"], e["start"])
        control = calculate([f], [dict(buy, couponDiscountAmount="0")])["funds"][0]
        self.assertEqual(result["events"], control["events"])
        self.assertEqual(result["cap"], control["cap"])

    def test_weekend_and_thirty_day_cutoff_use_confirmation(self):
        for dt, billing, expected in (("11-23", 29, True), ("11-22", 30, False), ("11-20", 32, False)):
            lot = calculate([multirate(30)], [order(dt, 100)])["funds"][0]["lots"][0]
            self.assertEqual(lot["billing"], billing)
            self.assertEqual("earlyEstimate" in lot, expected)
        f = multirate(30)
        f["rule"]["confirm"] = "2026-12-21"
        s = snapshot([f], [order("12-13", 100)])
        s["started"] = at("12-18T14:59").isoformat()
        e = engine.dashboard(s, at("12-18T14:59"))["funds"][0]["lots"][0]["earlyEstimate"]
        self.assertEqual((e["confirm"], e["billing"]), ("2026-12-21", 8))

    def test_partial_and_reserved_shares_only_compare_their_share_of_the_coupon(self):
        for pending in (False, True):
            f = multirate(30)
            f["shares"].update(total_shares=100 if pending else 40, available_shares=40)
            sale = order("12-18", 60, "24", pending)
            buy = order("12-10", 100)
            lot = calculate([f], [buy, sale])["funds"][0]["lots"][0]
            e = lot["earlyEstimate"]
            self.assertEqual((lot["coupon"], e["coupon"], e["fee"], e["balance"]), (1, 0.4, 0.2, 0.2))
            buy["couponDiscountAmount"] = "0.50"
            self.assertNotIn("earlyEstimate", calculate([f], [buy, sale])["funds"][0]["lots"][0])

    def test_reward_is_independent_of_payment(self):
        for paid in (None, "101.00", "99.00"):
            t = dict(order("12-15", 100), actualPayAmount=paid)
            e = calculate([multirate(30)], [t])["funds"][0]["lots"][0]["earlyEstimate"]
            self.assertEqual(e["balance"], 0.50)

    def test_skip_free_wrong_or_unverified_tiers_and_stale_results(self):
        tx = [order("12-15", 100)]
        for f in (fund(100), multirate(60)):
            self.assertNotIn("earlyEstimate", calculate([f], tx)["funds"][0]["lots"][0])
        for key, value in (("publicFees", ""), ("min", "101"), ("status", "暂停赎回")):
            f = multirate(30)
            f["rule"][key] = value
            self.assertNotIn("earlyEstimate", calculate([f], tx)["funds"][0]["lots"][0])
        f = multirate(30)
        f["shares"]["reference_nav"] = None
        self.assertNotIn("earlyEstimate", calculate([f], tx)["funds"][0]["lots"][0])
        s = snapshot([multirate(30)], tx)
        expired = engine.dashboard(s, at("12-18T15:22"))
        self.assertNotIn("earlyEstimate", expired["funds"][0]["lots"][0])

    def test_fifo_does_not_pool_red_packets_across_purchases(self):
        f = multirate(30)
        tx = [order("11-20", 20), order("12-14", 60), dict(order("12-15", 20), couponDiscountAmount="0.10")]
        a, b, c = calculate([f], tx)["funds"][0]["lots"]
        self.assertNotIn("earlyEstimate", a)
        self.assertEqual(b["earlyEstimate"]["prior"], 20)
        self.assertNotIn("earlyEstimate", c)
        f["rule"]["keep"] = "30"
        self.assertNotIn("earlyEstimate", calculate([f], tx)["funds"][0]["lots"][1])
