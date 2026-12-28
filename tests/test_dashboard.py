"""Synthetic regression cases. No network, credentials or real holdings needed."""

from datetime import datetime, date
from unittest import TestCase
from unittest.mock import patch
from decimal import Decimal as D
from tempfile import TemporaryDirectory
from pathlib import Path
import data
import engine
import server


def at(s):
    return datetime.fromisoformat("2026-" + s + ":00+08:00")


def order(day, vol, kind="22", pending=False):
    return dict(
        code="000001",
        name="测试债券",
        at="2026-" + day + " 09:00:00",
        kind=kind,
        confirmDate=None if pending else "2026-" + day,
        confirmed=not pending,
        confirmStatus="in_progress" if pending else "confirmed",
        confirmVol=str(vol),
        pending=pending,
        applyAmount=str(vol) + ("份" if kind in engine.SELL else "元"),
        couponDiscountAmount="1.00",
        actualPayAmount="99.00",
        charge="-0.05",
        confirmAmount="100.00",
        businessType="买入",
    )


def fund(total, available=None):
    return dict(
        fundCode="000001",
        fundName="测试债券",
        assetValue="100",
        shares=dict(
            total_shares=total,
            available_shares=total if available is None else available,
            reference_nav="1.0000",
            share_account_count=1,
        ),
        rule=dict(
            fifo=True,
            lag=1,
            min="1.00",
            keep="1.00",
            status="开放赎回",
            confirm="2026-12-22",
            fees=[
                {"time": "持有期限 < 7天", "rate": "1.50%"},
                {"time": "持有期限 ≥ 7天", "rate": "0.00%"},
            ],
            publicFees="小于7天 1.50% 大于等于7天 0.00%",
        ),
    )


class LedgerTests(TestCase):
    def setUp(self):
        self.m = engine.Market({"2026": data.BASE_CLOSURES[2026]})
        self.now = at("12-18T15:01")

    def calc(self, f, tx, stale=False):
        return engine.one_fund(f, tx, self.m, self.now, stale)

    def test_two_weekends_and_submission_cutoff(self):
        # 与 ../docs/免赎时间与进度.md 和 test_web.cjs 的跨周末用例共用日期。
        # 06/05 计价，06/08 确认。起点只取确认日。
        tx = [dict(order("06-08", 100), at="2026-06-05 11:00:00")]
        for now, trade, confirm, age, billing, ready in [
            ("06-10T09:00", "06-10", "06-11", 3, 3, False),
            ("06-11T14:59", "06-11", "06-12", 4, 4, False),
            ("06-11T15:00", "06-12", "06-15", 4, 7, True),
            ("06-11T15:01", "06-12", "06-15", 4, 7, True),
        ]:
            with self.subTest(now=now):
                self.now = at(now)
                f = fund(100)
                f["rule"]["confirm"] = "2026-" + confirm
                result = self.calc(f, tx)
                self.assertEqual(result["issues"], [])
                self.assertEqual((result["trade"], result["confirm"]), ("2026-" + trade, "2026-" + confirm))
                lot, plan = result["lots"][0], result["plans"][0]
                self.assertEqual((lot["date"], lot["age"], lot["billing"]), ("2026-06-08", age, billing))
                self.assertEqual((lot["early"], lot["first"], lot["safe"]),
                                 ("2026-06-11", "2026-06-12", "2026-06-15"))
                self.assertEqual(lot["estimatedRate"], "0.00%" if ready else "1.50%")
                self.assertEqual(plan["kind"], "ready" if ready else "wait")
                if not ready:
                    self.assertEqual((plan["day"], plan["trade"], plan["confirm"]),
                                     ("2026-06-11", "2026-06-12", "2026-06-15"))

    def test_before_after_friday(self):
        f = fund(10)
        tx = [order("12-15", 10)]
        self.now = at("12-18T14:59")
        f["rule"]["confirm"] = "2026-12-21"
        self.assertEqual(self.calc(f, tx)["cap"], 0)
        self.now = at("12-18T15:01")
        self.assertEqual(self.calc(f, tx)["cap"], 0)  # cached confirmation time no longer applies
        f["rule"]["confirm"] = "2026-12-22"
        v = self.calc(f, tx)
        self.assertEqual(v["cap"], 10)
        self.assertEqual((v["lots"][0]["age"], v["lots"][0]["billing"]), (4, 7))

    def test_early_safe(self):
        lot = self.calc(fund(10), [order("12-16", 10)])["lots"][0]
        self.assertEqual(
            (lot["early"], lot["first"], lot["safe"]), ("2026-12-21", "2026-12-22", "2026-12-23")
        )
        self.assertEqual(lot["estimatedRate"], "1.50%")

    def test_holiday(self):
        self.assertEqual(self.m.trade(at("09-30T15:01")), date(2026, 10, 8))
        self.assertEqual(self.m.shift(date(2026, 10, 8), -1), date(2026, 9, 30))
        self.assertFalse(self.m.trusted(date(2026, 12, 31), date(2027, 1, 2)))

    def test_fifo_and_minimum(self):
        tx = [
            order("12-10", "100.25"),
            order("12-16", "120.50"),
            order("12-18", "100", "8151"),
            order("12-18", "240.25"),
        ]
        f = self.calc(fund("361.00"), tx)
        self.assertEqual([lot["volume"] for lot in f["lots"]], [0.25, 120.50, 240.25])
        self.assertEqual((f["cap"], f["status"]), (0, "small"))
        self.assertEqual([e["qty"] for e in f["events"]], [120.75, 240.25])
        for stale in (False, True):
            with self.subTest(stale=stale):
                v = self.calc(fund("361.00"), tx, stale)
                self.assertEqual(v["plans"], v["events"])
                a, b = v["plans"]
                self.assertEqual((a["day"], a["qty"], a["carry"]), ("2026-12-21", 120.75, 0.25))
                self.assertEqual(a["parts"], [{"lot": 0, "qty": 0.25}, {"lot": 1, "qty": 120.50}])
                self.assertEqual((b["day"], b["qty"], b["carry"]), ("2026-12-23", 240.25, 0))
                self.assertEqual(b["parts"], [{"lot": 2, "qty": 240.25}])
                self.assertEqual([l["portion"] for l in v["lots"]], [0, 0, 0])

        self.now = at("12-21T15:01")
        row = fund("361.00")
        row["rule"]["confirm"] = "2026-12-23"
        v = self.calc(row, tx)
        self.assertEqual(v["cap"], 120.75)
        self.assertEqual([l["portion"] for l in v["lots"]], [0.25, 120.50, 0])
        self.assertEqual([p["kind"] for p in v["plans"]], ["ready", "wait"])
        self.assertEqual([e["qty"] for e in v["events"]], [240.25])
        old = self.calc(row, tx, True)
        self.assertEqual((old["cap"], old["plans"]), (0, old["events"]))
        self.assertEqual([p["qty"] for p in old["plans"]], [240.25])

    def test_wait_for_first_order_that_can_include_multiple_tiny_lots(self):
        tx = [order("12-10", "0.3"), order("12-16", "0.4"), order("12-17", 2)]
        v = self.calc(fund("2.7"), tx)
        (p,) = v["plans"]
        self.assertEqual((v["next"], p["day"]), ("2026-12-22", "2026-12-22"))
        self.assertEqual((p["qty"], p["carry"]), (2.7, 0.7))
        self.assertEqual(len(p["parts"]), 3)
        v = self.calc(fund("0.7"), tx[:2])
        self.assertEqual((v["next"], v["events"]), (None, []))
        self.assertEqual([(p["kind"], p["qty"]) for p in v["plans"]], [("small", 0.7)])

    def test_minimum_applies_to_each_new_order_after_earlier_redemptions(self):
        row = fund("32.5")
        row["rule"]["min"] = "10"
        tx = [order("12-10", 20), order("12-16", "0.5"), order("12-17", 6), order("12-18", 6)]
        v = self.calc(row, tx)
        self.assertEqual(v["cap"], 20)
        (e,) = v["events"]
        self.assertEqual((e["day"], e["qty"], e["carry"]), ("2026-12-23", 12.5, 6.5))
        self.assertEqual([p["qty"] for p in v["plans"]], [20, 12.5])

    def test_fifo_split_with_minimum_retained_and_same_day_purchases(self):
        tx = [order("12-10", "9.50"), order("12-17", "0.20"), order("12-17", "0.30")]
        v = self.calc(fund(10), tx)
        current, future = v["plans"]
        self.assertEqual((current["qty"], future["qty"], future["carry"]), (9, 1, 0.5))
        self.assertEqual([p["qty"] for p in future["parts"]], [0.5, 0.2, 0.3])
        self.assertEqual(v["lots"][0]["volume"], 9.5)
        self.assertEqual(v["events"], [future])

    def test_pending_both_directions(self):
        f = fund("301.50", "201.50")
        f["rule"]["min"] = "10.00"
        tx = [
            order("12-15", "100.50"),
            order("12-17", "201.00"),
            order("12-17", 250, "22", True),
            order("12-18", 100, "8151", True),
        ]
        v = self.calc(f, tx)
        self.assertEqual((v["eligible"], v["cap"], len(v["pending"])), (0.50, 0, 2))
        self.assertEqual([(p["qty"], p["carry"]) for p in v["plans"]], [(201.50, 0.50)])

    def test_preserve_minimum(self):
        self.assertEqual(engine.order_cap(D("9.5"), D(10), D(1), D(1)), 9)
        self.assertEqual(engine.order_cap(D(10), D(10), D(1), D(1)), 10)
        self.assertEqual(engine.order_cap(D(9), D(10), D(1), None), 0)

    def test_mix_only_mature(self):
        tx = [order("12-10", 20), order("12-18", 30)]
        v = self.calc(fund(50), tx)
        self.assertEqual([lot["portion"] for lot in v["lots"]], [20, 0])
        self.assertEqual(v["events"][0]["qty"], 30)

    def test_transfer_does_not_restart_age(self):
        tx = [order("12-10", 20), order("12-16", 20, "T1"), order("12-16", 20, "T2")]
        self.assertEqual(self.calc(fund(20), tx)["cap"], 20)
        tx.append(order("12-18", 20, "T1", True))
        self.assertEqual(self.calc(fund(20), tx)["cap"], 0)

    def test_transfer_confirmed_but_dated_next_monday(self):
        tx = [order("12-08", 20), order("12-21", 20, "T1"), order("12-21", 20, "T2")]
        self.now = at("12-19T01:00")
        v = self.calc(fund(20), tx)
        self.assertEqual((v["cap"], v["status"], v["lots"][0]["age"]), (0, "review", 12))
        self.assertIn("12/21", v["reason"])
        self.assertIsNone(v["lots"][0]["estimatedRate"])
        self.now = at("12-21T09:00")
        self.assertEqual(self.calc(fund(20), tx)["cap"], 20)

    def test_position_after_both_kinds_of_applications(self):
        f = fund(100, 60)
        f["assetValue"] = "130"
        tx = [order("12-10", 100), order("12-18", 40, "8151", True), order("12-18", 30, "22", True)]
        snap = dict(
            funds=[f],
            trades=tx,
            calendar=self.m.years,
            started=self.now.isoformat(),
            at=self.now.isoformat(),
            **{"from": "2026-01-01"},
        )
        v = engine.dashboard(snap, self.now, broken=True)
        self.assertEqual(
            v["position"], dict(book=130, remaining=60, projected=90, buys=30, sells=40)
        )
        self.assertEqual(v["funds"][0]["cap"], 0)
        self.assertIsNone(v["funds"][0]["lots"][0]["estimatedRate"])
        f["assetValue"] = "98"
        self.assertIsNone(engine.dashboard(snap, self.now)["position"]["remaining"])

    def test_unknown_missing_paused_stale(self):
        tx = [order("12-10", 10)]
        for field, val in [
            ("fees", []),
            ("min", None),
            ("status", "暂停赎回"),
            ("publicFees", "大于等于30天 0.00%"),
        ]:
            f = fund(10)
            f["rule"][field] = val
            self.assertEqual(self.calc(f, tx)["cap"], 0)
        self.assertEqual(self.calc(fund(10), tx, True)["cap"], 0)
        self.assertEqual(self.calc(fund(11), tx)["cap"], 0)
        self.assertEqual(self.calc(fund(10), tx + [dict(order("12-12", 2), error=True)])["cap"], 0)

    def test_lock(self):
        f = fund(None)
        f.update(fundCode="015644", fundName="同业存单7天持有期")
        f["shares"]["scope"] = "current_redeemable_stages"
        f["rule"]["fees"] = [{"time": "", "rate": "0.00%"}]
        f["rule"]["publicFees"] = "--- 0.00%"
        v = self.calc(f, [order("12-16", 10)])
        self.assertEqual((v["status"], v["cap"]), ("locked", 0))

    def test_fee_direction_and_coupon(self):
        rows = engine.coupons([order("12-10", 10), order("12-18", 10, "22", True)])
        self.assertEqual(
            [(x["pending"], x["discount"], x["fee"]) for x in rows],
            [(True, 1, 0.05), (False, 1, 0.05)],
        )

    def test_no_mutation_allowed(self):
        with self.assertRaises(ValueError):
            data.invoke("TTFUND_AI_FUND_TRADE", "redeem_fund", {})

    def test_correctness_over_success_flag(self):
        def payload(**kwargs):
            return dict(code=0, data=dict(raw_result=dict(body=dict(success=True, **kwargs))))

        for action in ("holding_list", "trade_list", "trade_detail", "fund_shares", "query"):
            with (
                self.subTest(action=action),
                self.assertRaisesRegex(data.Unavailable, "平台提示网络异常"),
            ):
                data.checked_body(
                    payload(firstError="网络不给力，请稍后重试", **{action + "_result": None}),
                    action,
                )
        for faulty in ({"trades": None, "totalCount": 0}, {"trades": [], "totalCount": "bad"}):
            with self.assertRaises(data.Unavailable):
                data.checked_body(payload(trade_list_result=faulty), "trade_list")
        with self.assertRaises(data.Unavailable):
            data.checked_body(
                payload(firstError="网络不给力", holding_list_result=[]), "holding_list"
            )
        v = data.checked_body(payload(holding_list_result=[]), "holding_list")
        self.assertEqual(v["holding_list_result"], [])
        empty = dict(trades=[], totalCount=0)
        self.assertEqual(
            data.checked_body(payload(trade_list_result=empty), "trade_list")["trade_list_result"],
            empty,
        )
        data.checked_body(
            payload(data=dict(fund_code="015644", total_shares=None, available_shares=None)),
            "fund_shares",
        )

    def test_local_counts_only_when_invoked(self):
        with (
            TemporaryDirectory() as td,
            patch.object(data, "DB", Path(td) / "test.db"),
            patch.object(data, "ROOT", Path(td)),
            patch("data.pace"),
            patch("data.call") as call,
            patch("data.clock", return_value=self.now) as clock,
        ):
            call.return_value = {
                "code": 0,
                "data": {"raw_result": {"body": dict(success=True, trade_list_result=None)}},
            }
            with self.assertRaises(data.Unavailable):
                data.history(self.now.date(), self.now.date())
            call.return_value["data"]["raw_result"]["body"]["trade_list_result"] = dict(
                trades=[], totalCount=0
            )
            data.history(self.now.date(), self.now.date())
            data.save("blocked:TRADE_QUERY", str(self.now.date()))
            with self.assertRaises(data.Quota):
                data.history(self.now.date(), self.now.date())
            self.assertEqual(
                (data.usage()["attempts"], data.usage()["valid"], call.call_count), (2, 1, 2)
            )
            clock.return_value = self.now + data.DAY
            self.assertEqual(data.usage()["attempts"], 0)

    def test_sync_failure_keeps_snapshot_without_extra_retries(self):
        svc = server.Service()
        saved = {"started": self.now.isoformat()}
        updated = dict(saved, at=self.now.isoformat(), calendar=self.m.years,
                       trades=[], funds=[], **{"from": "2026-01-01"})
        svc.snap = saved
        with (
            patch.object(svc, "check"),
            patch("data.limited", return_value=False),
            patch("data.clock", return_value=self.now) as clock,
            patch(
                "data.synchronize", side_effect=[data.Unavailable("暂缺持仓。"), updated]
            ),
            patch.object(svc, "start") as restart,
        ):
            svc.run("scheduled")
            self.assertIs(svc.snap, saved)
            self.assertIn("上次记录", svc.problem)
            for moment in ("12-18T15:06", "12-18T15:16", "12-18T15:31", "12-19T09:40"):
                clock.return_value = at(moment)
                svc.refresh()
                svc.refresh(view=True)
            restart.assert_not_called()
            svc.run("manual")
            self.assertEqual((svc.snap, svc.problem), (updated, ""))
            self.assertEqual(svc.prepared[1]["audit"]["lots"], 0)

    def test_quota(self):
        with (
            TemporaryDirectory() as td,
            patch.object(data, "DB", Path(td) / "test.db"),
            patch.object(data, "ROOT", Path(td)),
        ):
            with patch("channel.cli") as proc:
                proc.return_value.returncode = 1
                proc.return_value.stderr = "HTTP 429: skill 每日调用次数已达上限"
                proc.return_value.stdout = ""
                with self.assertRaises(data.Quota):
                    data.call("invoke", "TRADE_QUERY")
                with self.assertRaises(data.Quota):
                    data.synchronize(lambda _: None)
                self.assertEqual(proc.call_count, 1)
                with patch("data.clock", return_value=data.clock() + data.DAY):
                    self.assertFalse(data.limited())

    def test_beijing_weekday_schedule(self):
        svc = server.Service()
        with (
            patch.object(svc, "check"),
            patch("data.clock") as clock,
            patch.object(svc, "start") as start,
        ):
            for day in range(14, 21):  # Monday to Sunday
                for minute in ("00:00", "09:00", "09:39", "09:40", "09:41", "14:30",
                               "15:00", "15:05", "15:10", "15:11", "20:30", "23:59"):
                    with self.subTest(day=day, minute=minute):
                        start.reset_mock()
                        clock.return_value = at(f"12-{day}T{minute}")
                        svc.refresh(view=True)
                        start.assert_not_called()
                        svc.refresh()
                        if day <= 18 and minute in ("09:40", "15:10"):
                            start.assert_called_once_with("scheduled")
                        else:
                            start.assert_not_called()
                svc.snap = {"started": at(f"12-{day}T15:10").isoformat()}

    def test_slot_runs_once_across_restart_and_manual_still_works(self):
        with (
            TemporaryDirectory() as td,
            patch.object(data, "DB", Path(td) / "test.db"),
            patch.object(data, "ROOT", Path(td)),
            patch("data.clock", return_value=at("12-18T09:40")) as clock,
            patch("server.time.monotonic", return_value=1000) as timer,
            patch("server.threading.Thread") as worker,
        ):
            server.Service().refresh()
            self.assertEqual(worker.call_count, 1)
            clock.return_value = clock.return_value.replace(second=40)
            timer.return_value += 40
            svc = server.Service()
            svc.refresh()
            self.assertEqual(worker.call_count, 1)
            clock.return_value = at("12-18T15:10")
            svc.refresh()
            self.assertEqual(worker.call_count, 2)
            clock.return_value = at("12-19T09:40")
            server.Service().start("manual")
            self.assertEqual(worker.call_args.kwargs["args"], ("manual",))
            self.assertEqual(worker.call_count, 3)

    def test_resume_after_next_day(self):
        """A new day clears the cached block. Retry failed details, reuse completed ones."""
        from contextlib import ExitStack

        with TemporaryDirectory() as td, ExitStack() as stack:
            for k, v in (("DB", Path(td) / "test.db"), ("ROOT", Path(td))):
                stack.enter_context(patch.object(data, k, v))
            stack.enter_context(patch("data.account", return_value="synthetic"))
            stack.enter_context(patch("data.skill_guard.check_installation"))
            stack.enter_context(patch("data.refresh_calendar"))
            stack.enter_context(patch("data.fund_data", return_value={}))
            clock = stack.enter_context(patch("data.clock", return_value=at("12-18T14:30")))
            calls = []

            def gateway(skill, action, q):
                if action == "holding_list":
                    return {"holding_list_result": []}
                if action == "trade_list":
                    trades = [
                        dict(
                            tradeId=identifier,
                            fundCode="000001",
                            fundName="test",
                            onWay=False,
                            businessCode="22",
                            statusText="成功",
                            tradeTime="2026-12-10 09:00:00",
                        )
                        for identifier in ["A", "B"]
                    ]
                    return {"trade_list_result": {"trades": trades, "totalCount": len(trades)}}
                identifier = q["body"]["tradeId"]
                calls.append(identifier)
                if identifier == "B" and clock.return_value.day == 18:
                    data.save("blocked:TRADE_QUERY", "2026-12-18")
                    raise data.Quota
                return {
                    "trade_detail_result": dict(
                        order("12-11", 20), fundCode="000001", tradeId=identifier
                    )
                }

            stack.enter_context(patch("data.invoke", side_effect=gateway))
            v = data.synchronize(lambda _: None)
            self.assertEqual(sum(bool(t.get("error")) for t in v["trades"]), 1)
            with self.assertRaises(data.Quota):
                data.synchronize(lambda _: None)
            clock.return_value = at("12-19T00:05")
            v = data.synchronize(lambda _: None)
            self.assertEqual((len(v["trades"]), calls.count("A"), calls.count("B")), (2, 1, 2))
            self.assertFalse(any(t.get("error") for t in v["trades"]))
            stored = data.load("snapshot")
            with patch("data.history", return_value=[]), self.assertRaises(data.Unavailable):
                data.synchronize(lambda _: None)
            self.assertEqual(data.load("snapshot"), stored)
            with (
                patch("data.parse_detail", side_effect=data.SyncError),
                self.assertRaises(data.Unavailable),
            ):
                data.synchronize(lambda _: None)
            self.assertEqual(data.load("snapshot"), stored)
