"""A fictional portfolio at a fixed time. No CLI, network, credentials or database."""

from datetime import datetime
from decimal import Decimal

from data import BASE_CLOSURES
from engine import dashboard

NOW = datetime.fromisoformat("2026-06-10T10:30:00+08:00")


def portfolio():
    funds, trades = [], []

    def add(code, name, nav, purchases, *, tiered=False, sell=0, buy=0):
        # Each purchase is (application day, confirmation day, shares, coupon).
        total = sum(qty for _, _, qty, _ in purchases)
        price = Decimal(nav)
        fees = [{"time": "持有期限 < 7天", "rate": "1.50%"}]
        if tiered:
            fees.append({"time": "7天 ≤ 持有期限 < 30天", "rate": "0.50%"})
        fees.append({"time": f"持有期限 ≥ {30 if tiered else 7}天", "rate": "0.00%"})
        funds.append(dict(
            fundCode=code, fundName=name, assetValue=str(price * total + buy),
            shares=dict(
                total_shares=total, available_shares=total - sell, has_on_way=bool(buy or sell),
                reference_nav=nav, reference_nav_date="2026-06-09", share_account_count=1,
            ),
            rule=dict(
                fifo=True, lag=1, min="1.00", keep="1.00", status="开放赎回",
                confirm="2026-06-11", arrival=dict(wallet="2026-06-11", bank="2026-06-12"),
                fees=fees, publicFees=" ".join(t["time"] + t["rate"] for t in fees),
            ),
        ))
        for applied, confirmed, qty, gift in purchases:
            amount = price * qty
            trades.append(dict(
                code=code, name=name, kind="22", at=f"2026-{applied} 11:00:00",
                confirmed=True, pending=False, confirmStatus="confirmed",
                confirmDate=f"2026-{confirmed}", confirmVol=str(qty),
                applyAmount=f"{amount}元", confirmAmount=str(amount),
                couponDiscountAmount=str(gift), actualPayAmount=str(amount - gift), charge="0",
            ))
        if sell:
            trades.append(dict(
                code=code, name=name, kind="8151", at="2026-06-10 09:45:00",
                confirmed=False, pending=True, confirmStatus="in_progress", applyAmount=f"{sell}份",
            ))
        if buy:
            trades.append(dict(
                code=code, name=name, kind="22", at="2026-06-10 10:05:00",
                confirmed=False, pending=True, confirmStatus="in_progress",
                applyAmount=f"{buy}元", couponDiscountAmount="2", actualPayAmount=str(buy - 2),
            ))

    add("900001", "演示 · 短债基金 A", "1.05", [
        ("05-21", "05-22", 1200, 5), ("06-04", "06-05", 400, 2),
    ], sell=200)
    add("900002", "演示 · 红利指数 C", "1.20", [
        ("06-01", "06-02", 500, 5), ("06-08", "06-09", 300, 3),
    ], tiered=True)
    add("900003", "演示 · 黄金主题 A", "1.50", [
        ("05-28", "05-29", 600, 4), ("06-05", "06-08", 200, 1),
    ], buy=300)
    add("900004", "演示 · 芯片指数 C", "0.95", [
        ("06-09", "06-10", 900, 6),
    ])
    return {
        "at": NOW.isoformat(), "started": NOW.isoformat(), "from": "2025-06-10",
        "funds": funds, "trades": trades, "accountTotal": "10000.00",
        "calendar": {"2026": BASE_CLOSURES[2026]},
    }


def view():
    return dict(
        demo=True, busy=False, limited=False, login=False, usage=None,
        progress="", problem="", data=dashboard(portfolio(), NOW),
    )
