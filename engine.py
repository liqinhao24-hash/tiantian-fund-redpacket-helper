"""Rebuild lots from confirmed shares. Projections never release blocked shares."""

import re
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal, InvalidOperation

from data import (
    BUY, DAY, SELL, amount, book_matches, cents, confirmed_day, delayed_sale_detail,
    trade_state, unique_funds,
)

MOVE = {"T1", "T2"}
ZERO = Decimal(0)
TRADE_CONFLICT = "交易状态不一致或尚未核实"
CONFIRM_MISMATCH = "平台确认日与估算不一致"


def num(s, default=ZERO):
    if s is None:
        return default
    try:
        x = Decimal(str(s).replace(",", "").rstrip("元份"))
        return x if x.is_finite() else default
    except InvalidOperation:
        return default


def money(x):
    return float(cents(x))


def cash(value, *, fee=False):
    x = amount(value, fee=fee)
    return money(x) if x is not None else None


class Market:
    def __init__(self, years):
        self.years = years
        self.closures = set()
        for year, ranges in years.items():
            for a, b, c, d in ranges or []:
                start, end = date(int(year), a, b), date(int(year), c, d)
                while start <= end:
                    self.closures.add(start)
                    start += DAY

    def open(self, d):
        return d.weekday() < 5 and d not in self.closures

    def shift(self, d, steps=0):
        while steps:
            delta = 1 if steps > 0 else -1
            d += DAY * delta
            if self.open(d):
                steps -= delta
        while not self.open(d):
            d += DAY
        return d

    def trusted(self, a, b):
        return all(self.years.get(str(y)) for y in range(a.year, b.year + 1))

    def trade(self, now):
        return self.shift(now.date() + (DAY if now.hour >= 15 else timedelta()))

    def window(self, bought, days, lag):
        # 先加自然日，再按交易日反推受理日和盘后提交日。跨周末示例见 docs/免赎时间与进度.md。
        safe = self.shift(bought + DAY * days)
        trade = max(self.shift(bought, 1), self.shift(safe, -lag))
        return self.shift(trade, -1), trade, safe


def fee_text(value):
    text = (
        re.sub(r"\s+|持有期限|持有时间|且|，", "", str(value or ""))
        .replace("大于等于", "≥")
        .replace("小于等于", "≤")
        .replace(">=", "≥")
        .replace("<=", "≤")
        .replace("小于", "<")
    )
    # A leading inclusive upper bound counts whole calendar days. Keep the
    # reversed lower bound in "7天 ≤ 持有期限" distinct from "持有期限 ≤ 6天".
    text = re.sub(r"^≤(\d{1,3})天", lambda m: f"<{int(m[1]) + 1}天", text)
    return re.sub(r"(\d+)天≤", r"≥\1天", text)


def checked_fees(rule):
    """Validate a contiguous day ladder against both sources before quoting a rate."""
    fees = rule.get("fees") or []
    if not fees:
        return [], "未返回赎回费率"
    if not isinstance(fees, list):
        return [], "无法识别赎回费率格式"
    public = fee_text(rule.get("publicFees"))
    if not public:
        return [], "缺少公开赎回费率，无法交叉核对"
    ladder = []
    lower = 0
    for i, tier in enumerate(fees):
        if not isinstance(tier, dict) or tier.get("money"):
            return [], "无法识别赎回费率分档"
        term = fee_text(tier.get("time"))
        rate = str(tier.get("rate") or "").strip()
        if not re.fullmatch(r"\d+(?:\.\d+)?%", rate):
            return [], "无法识别赎回费率格式"
        percent = Decimal(rate[:-1])
        m = re.fullmatch(r"(?:≥(\d{1,3})天)?(?:<(\d{1,3})天)?", term)
        if not m or not term:
            return [], "无法识别赎回费率的持有期限"
        if int(m[1] or 0) != lower:
            return [], "赎回费率分档不连续或重叠"
        upper = int(m[2]) if m[2] else None
        if upper is None:
            if i != len(fees) - 1 or percent or not lower:
                return [], "免赎期限或最终费率待核实"
        elif not (lower < upper <= 730 and 0 < percent <= 100):
            return [], "赎回费率或期限超出可核实范围"
        # Do not confuse <7 days with the upper bound of a different bracket.
        match = re.match(re.escape(term) + r"(\d+(?:\.\d+)?)%", public)
        if not match or Decimal(match[1]) != percent:
            return [], "平台费率与公开档案未能匹配"
        public = public[match.end() :]
        ladder.append((lower, rate))
        lower = upper
    if lower is not None or re.match("[≥<≤]", public):
        return [], "赎回费率分档不完整或未能匹配"
    return ladder, None


def fee_schedule(rule):
    return checked_fees(rule)[0]


def fee_days(rule):
    ladder = fee_schedule(rule)
    return ladder[-1][0] if ladder else None


# (minimum days, days from purchase confirmation to first redemption request).
# These are contract terms, not the fee ladder or T+n settlement. See docs/guide.md for sources.
DEPOSIT_TERMS = {
    "014437": (7, 6),  # 鹏华 C
    "029956": (7, 6),  # 鹏华 T
    "015644": (7, 6),  # 华夏
    "016362": (7, 6),  # 建信
    "021927": (7, 6),  # 融通
    "024760": (7, 7),  # 长江：确认日后的第七天
}


def deposit_terms(code, name, rule):
    """Keep progress even when an unreviewed contract has no known unlock date."""
    names = "|".join(re.sub(r"\s+", "", s or "") for s in (name, rule.get("name"), rule.get("fullName")))
    terms = DEPOSIT_TERMS.get(code)
    if not terms and "同业存单" not in names:
        return None, None
    if re.search("滚动|定开|定期开放|封闭|QDII", names, re.I):
        return None, None
    periods = {int(n) for n in re.findall(r"(?<!\d)([1-9]\d{0,2})天(?:最短)?持有", names)}
    if not periods:
        return None, None
    cycle = str(rule.get("cycle") or "").strip()
    if cycle and cycle != "--":
        match = re.fullmatch(r"([1-9]\d{0,2})\s*天", cycle)
        if not match:
            return None, None
        periods.add(int(match[1]))
    if terms:
        periods.add(terms[0])
    if len(periods) != 1:
        return None, None
    return terms or (periods.pop(), None)


def flat_zero_fee(rule):
    """Both sources must explicitly quote a single unconditional zero rate."""
    fees = rule.get("fees") or []
    if not isinstance(fees, list) or len(fees) != 1 or not isinstance(fees[0], dict):
        return False
    tier = fees[0]
    return bool(
        not tier.get("money")
        and not tier.get("time")
        and re.fullmatch(r"0(?:\.0+)?%", str(tier.get("rate")).strip())
        and re.fullmatch(r"(?:---\s*)?0(?:\.0+)?%", str(rule.get("publicFees") or "").strip())
    )


def staged_balance_matches(row, pending, nav, total, remaining, held, available):
    """The platform can omit locked lots. Check the ledger without inferring open shares."""
    if row["shares"].get("scope") != "current_redeemable_stages":
        return False
    buys = sum((num(t["qty"]) for t in pending if t["type"] == "买入"), ZERO)
    if not book_matches(row, nav, total, buys):
        return False
    if held is None or available is None:
        return all(row["shares"].get(k) is None for k in ("total_shares", "available_shares"))
    return available <= held <= total and available <= remaining


def arrival_dates(rule, market, today, confirm, future=None):
    """Quote the platform's route-specific dates, projecting only verified trading-day gaps."""
    if rule.get("confirm") != str(confirm) or not market.trusted(today, confirm):
        return {}
    result = {}
    for route in ("wallet", "fast", "bank"):
        raw = (rule.get("arrival") or {}).get(route)
        try:
            d = date.fromisoformat(raw)
        except (ValueError, TypeError):
            continue
        if str(d) != raw or d < today or d > confirm + DAY * 30:
            continue
        if route != "fast" and d < confirm:
            continue
        if future is not None:
            # Fast arrival depends on eligibility and time of submission, not just T+n.
            if route == "fast" or not market.open(d) or not market.trusted(today, d):
                continue
            gap = sum(market.open(confirm + DAY * i) for i in range(1, (d - confirm).days + 1))
            d = market.shift(future, gap)
            if not market.trusted(today, d):
                continue
        result[route] = str(d)
    return result


def consume(lots, qty):
    for lot in lots:
        amount = min(qty, lot["left"])
        lot["left"] -= amount
        qty -= amount
        if not qty:
            break
    return qty


def order_cap(qty, available, minimum, keep):
    qty = min(available, qty)
    if qty <= 0 or minimum is None or qty < minimum:
        return ZERO
    if qty < available:
        if keep is None:
            return ZERO
        qty = min(qty, available - keep)
    qty = qty.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    return qty if qty >= minimum else ZERO


def redemption_plans(lots, cap, eligible, dated, available, minimum, keep):
    """Partition remaining shares once, in FIFO order, without altering the purchase lots."""
    amounts = [lot["left"] for lot in lots]
    index = 0

    def allocate(kind, qty, day=None, carry=ZERO):
        nonlocal index
        parts = []
        remaining = qty
        while remaining > 0:
            piece = min(remaining, amounts[index])
            parts.append({"lot": index, "qty": float(piece)})
            remaining -= piece
            amounts[index] -= piece
            if not amounts[index]:
                index += 1
        return dict(kind=kind, day=day, qty=qty, parts=parts, carry=float(carry))

    if cap:
        yield allocate("ready", cap)
    available -= cap
    carry = eligible - cap
    for day, added in sorted(dated.items()):
        # Each new order must meet the minimum on its own, even after a prior order.
        qty = order_cap(carry + added, available, minimum, keep)
        if qty:
            yield allocate("wait", qty, day, min(carry, qty))
            available -= qty
        carry += added - qty
    if available:
        yield allocate("small", available)


def separate_plans(lots, rows, minimum):
    """Estimate whole batches after reconciling their sum to available shares."""
    for i, (lot, item) in enumerate(zip(lots, rows, strict=True)):
        qty = lot["left"]
        # A tail on a different balance neither meets this batch's minimum
        # nor establishes how many shares must remain in the selected balance.
        day = None
        if qty < minimum or qty != cents(qty):
            kind = "small"
        else:
            kind = "ready" if item["eligible"] else "wait"
            if kind == "wait":
                day = date.fromisoformat(item["early"])
        yield dict(kind=kind, day=day, qty=qty, parts=[dict(lot=i, qty=float(qty))],
                   carry=0, batch=i)


def reconstruct(trades):
    lots = []
    issues = []
    by_move = defaultdict(lambda: ZERO)
    wait = []
    for t in sorted(trades, key=lambda x: (str(x.get("confirmDate") or "9999"), x["at"])):
        k = str(t["kind"])
        state = trade_state(t)
        if state == "missing":
            issues.append("部分交易详情缺失")
            continue
        if state == "inactive":
            continue
        if state == "review":
            issues.append(TRADE_CONFLICT)
            continue
        if state == "pending":
            wait.append(t)
            continue
        if k == "143" and "现金" in (t.get("businessType") or ""):
            continue
        vol = amount(t.get("confirmVol"), "份")
        day = confirmed_day(t)
        if day is None or not vol:
            issues.append("缺少确认日期或份额")
        elif k in MOVE:
            by_move[(t["at"], vol)] += 1 if k == "T1" else -1
        elif k in BUY:
            lots.append(
                {
                    "bought": day,
                    "left": vol,
                    "original": vol,
                    "coupon": amount(t.get("couponDiscountAmount")),
                }
            )
        elif k in SELL:
            consume(lots, vol)
        else:
            issues.append("存在需要核实的转换或分红")
    if any(by_move.values()):
        issues.append("划转批次未匹配")
    total = sum((lot["left"] for lot in lots), ZERO)
    reserved = ZERO
    pending = []
    moving = False
    for t in wait:
        k = str(t["kind"])
        if k in MOVE:
            if not moving:
                qty = amount(t.get("applyAmount"), "份", required=True)
                pending.append(
                    {"type": "划转", "qty": float(qty) if qty else None, "date": t["at"][:10]}
                )
            moving = True
            continue
        if k not in BUY | SELL:
            issues.append("其他在途业务")
            continue
        raw = str(t.get("applyAmount") or "").strip()
        qty = amount(raw, "份", required=True) if k in SELL else amount(raw)
        if not qty:
            issues.append("赎回份额待核对" if k in SELL else "买入申请金额待核对")
        elif k in SELL:
            if consume(lots, qty):
                issues.append("赎回份额待核对")
            reserved += qty
        pending.append(
            {
                "type": "买入" if k in BUY else "赎回",
                "qty": float(qty) if qty else None,
                "ratio": raw if k in SELL and re.fullmatch(r"\d+(?:\.\d+)?[%％]", raw) else None,
                "at": t["at"],
                "date": t["at"][:10],
                "coupon": cash(t.get("couponDiscountAmount")) if k in BUY else None,
                "transfer": t.get("transfer") if k in SELL else None,
            }
        )
    return [lot for lot in lots if lot["left"] > 0], total, reserved, moving, pending, issues


def add_early_estimates(lots, rows, ladder, market, now, lag, nav, available, minimum, keep):
    """Only model the verified paid [7, 30) tier. Never change fee-free quantities."""
    if not nav or len(ladder) < 2 or ladder[-2][0] != 7 or ladder[-1][0] != 30:
        return
    rate = ladder[-2][1]
    fraction = Decimal(rate[:-1]) / 100
    trade = market.trade(now)
    through = ZERO
    for lot, row in zip(lots, rows):
        qty = lot["left"]
        through += qty
        if row["billing"] >= 30 or not lot["coupon"]:
            continue
        # Reaching this lot also consumes all earlier outstanding shares.
        if order_cap(through, available, minimum, keep) != through:
            continue
        coupon = cents(lot["coupon"] * qty / lot["original"])
        gross = cents(qty * nav)
        fee = cents(gross * fraction)
        if coupon <= fee:
            continue
        start, first, _ = market.window(lot["bought"], 7, lag)
        confirm = market.shift(max(trade, first), lag)
        billing = (confirm - lot["bought"]).days
        if not 7 <= billing < 30 or not market.trusted(now.date(), confirm):
            continue
        row["earlyEstimate"] = {
            "start": str(start) if first > trade else None,
            "confirm": str(confirm),
            "billing": billing,
            "rate": rate,
            "coupon": float(coupon),
            "fee": float(fee),
            "balance": float(coupon - fee),
            "prior": float(through - qty),
        }


def delayed_sale(trades, today):
    """Only a single, fully confirmed redemption can explain a lagging list."""
    conflicts = [t for t in trades if trade_state(t) == "review"]
    if len(conflicts) != 1:
        return None
    return delayed_sale_detail(conflicts[0], today)


def sale_balance(row, trades, lots, total, reserved, pending, issues, held, available, nav, today):
    """Reconcile full-account shares without changing the raw order or its cached state."""
    sh = row["shares"]
    if held is None or available is None or sh.get("scope") != "all_share_accounts":
        return None
    remaining = total - reserved
    sale = None
    if issues == [TRADE_CONFLICT] and not pending:
        sale = delayed_sale(trades, today)
        if not sale:
            return None
        applied, confirmed, qty = sale
        # No other reservations. Later purchases cannot fund this earlier sale.
        if sum((lot["left"] for lot in lots if lot["bought"] <= applied), ZERO) < qty:
            return None
        remaining -= qty
    elif issues:
        return None
    elif (held == total and available == remaining) or (reserved == total and held == available == 0):
        return None

    if available != remaining:
        return dict(kind="gap", field="available", expected=float(remaining),
                    actual=float(available), difference=float(abs(remaining - available)))
    if held != remaining:
        return dict(kind="gap", field="total", expected=float(remaining),
                    actual=float(held), difference=float(abs(remaining - held)))
    if (
        remaining <= 0 or not nav or sh.get("has_on_way") is not bool(reserved)
        or sh.get("share_account_count") != 1 or sh.get("bank_account_count") != 1
        or not row.get("rule", {}).get("fifo")
    ):
        return None
    # The book still contains pending applications. A confirmed sale is already gone.
    book = amount(row.get("assetValue"))
    buys = sum((num(t["qty"]) for t in pending if t["type"] == "买入"), ZERO)
    expected = cents((remaining + reserved) * nav) + buys
    if book is None:
        return None
    if abs(book - expected) > Decimal("0.02"):
        return dict(kind="gap", field="book", expected=float(expected),
                    actual=float(book), difference=float(abs(book - expected)))
    if sale:
        return dict(kind="sync", applied=str(applied), confirmed=str(confirmed),
                    deducted=float(qty), total=float(total), remaining=float(remaining))
    return dict(kind="net", deducted=float(reserved), total=float(total), remaining=float(remaining))


def one_fund(row, trades, market, now, stale, snapshot_day=None):
    today = now.date()
    code = row["fundCode"]
    name = row["fundName"]
    rule = row.get("rule", {})
    sh = row.get("shares", {})
    ladder, fee_issue = checked_fees(rule)
    days = ladder[-1][0] if ladder else None
    lag = rule.get("lag")
    nav = amount(sh.get("reference_nav")) or amount(rule.get("nav")) or ZERO
    av = amount(sh.get("available_shares"), "份")
    held = amount(sh.get("total_shares"), "份")
    minimum, keep = amount(rule.get("min"), "份"), amount(rule.get("keep"), "份")
    # 128112 prospectus (2026-06), purchase/redemption limits, p. 135.
    fallback = None
    if code == "128112" and minimum is None and rule.get("fifo") and today.year == 2026:
        minimum = Decimal("0.01")
        if keep is None:
            keep = ZERO
        fallback = "https://pdf.dfcfw.com/pdf/H2_AN202606121823487323_1.pdf#page=135"
    lots, total, reserved, moving, pending, issues = reconstruct(trades)
    if row.get("duplicate"):
        issues.insert(0, "同一基金有多条持仓，需核对份额账户")
        av = None
    for t in trades:
        confirm = confirmed_day(t)
        if trade_state(t) == "confirmed" and confirm and confirm > today:
            label = "划转" if t["kind"] in MOVE else "交易"
            issues.append(f"{label}确认日为 {confirm:%m/%d}，届时请刷新核对份额")
    # Under FIFO, an older missing record cannot alter the suffix of known purchases
    # when the whole outstanding balance is reconciled to that suffix.
    if (
        lots
        and held == total
        and av == total - reserved
        and not moving
        and rule.get("fifo")
        and not reserved
        and not any(t.get("error") and t.get("pending") for t in trades)
    ):
        unknown = [t["at"][:10] for t in trades if t.get("error")]
        if unknown and max(unknown) < str(lots[0]["bought"] - DAY * 14):
            issues = [i for i in issues if i != "部分交易详情缺失"]
    partial_scope = sh.get("scope") == "current_redeemable_stages"
    blocked = sh.get("availability_reason_code")
    locked = bool(blocked) or (partial_scope and not av)
    app_check = bool(sh.get("requires_app_handling"))
    hold_days, offset = deposit_terms(code, name, rule)
    staged = hold_days is not None
    zero_fee = staged and flat_zero_fee(rule)
    holdproduct = staged or code in DEPOSIT_TERMS or re.search(
        "持有期|天持有|封闭|定开|滚动|QDII",
        name + (rule.get("fullName") or "") + (rule.get("risk") or ""),
        re.IGNORECASE,
    )
    if staged:
        days = hold_days
        if offset is None:
            issues.append("最早开放日需核对基金合同")
        if not zero_fee:
            issues.append("到期赎回费率待核实")
    if moving:
        issues.append("账户划转中，待核对可用份额")
    no_stage = partial_scope and not av and blocked in (
        None, "", "trade_fund_shares_no_current_redeemable_stage"
    )
    if locked and not (staged and no_stage):
        issues.append("当前未查到开放可赎分期")
    if not sh:
        issues.append("可赎份额查询失败")
    if app_check and not locked and not staged:
        issues.append("需要在天天基金核实")
    accounts = sh.get("share_account_count")
    banks = sh.get("bank_account_count")
    multiple = any(type(n) is int and n > 1 for n in (accounts, banks))
    separate = multiple and not holdproduct and sh.get("scope") == "all_share_accounts"
    if (av or (staged and accounts)) and (type(accounts) is not int or accounts < 1):
        issues.append("份额账户数量待核实")
    if (av or (staged and banks)) and banks is not None and (type(banks) is not int or banks < 1):
        issues.append("关联银行卡数量待核实")
    if multiple and not separate and (av or staged):
        issues.append("可赎分期需分账户核实" if staged else "份额查询范围待核实")
    if sh.get("scope") not in (None, "all_share_accounts", "current_redeemable_stages"):
        issues.append("份额查询范围待核实")
    if sh.get("has_on_way") and not pending:
        issues.append("存在未匹配的在途交易")
    balance = None
    if not (holdproduct or moving or locked or row.get("duplicate") or row.get("unmatched") or not sh):
        balance = sale_balance(
            row, trades, lots, total, reserved, pending, issues, held, av, nav,
            min(snapshot_day or today, today),
        )
    sync = bool(balance and balance["kind"] == "sync")
    if sync:
        # The FIFO ledger is local to this projection. Never promote the order in
        # payment, history, or pending totals until the list catches up.
        consume(lots, total - av)
        lots = [lot for lot in lots if lot["left"] > 0]
        total = av
        issues.remove(TRADE_CONFLICT)
    remaining = total - reserved
    aligned = (held == total and av == remaining) or (reserved == total and held == av == 0)
    if balance and balance["kind"] == "net":
        aligned = True
    if staged and not aligned and partial_scope:
        aligned = staged_balance_matches(row, pending, nav, total, remaining, held, av)
    if not moving and (staged or not locked) and not aligned:
        issues.append("账面金额与批次未对齐" if balance and balance.get("field") == "book"
                      else "批次与可用份额未对齐")
    if not rule or rule.get("status") != "开放赎回":
        issues.append(rule.get("status") or "赎回状态待核实")
    if holdproduct and not staged:
        days = None
        issues.append("特殊开放规则，以产品实际开放为准")
    if days is None and not holdproduct:
        issues.append(fee_issue)
    if not rule.get("fifo") or lag not in (1, 2, 3):
        issues.append("确认时点或份额顺序待核实")
    if minimum is None:
        issues.append("未公布最低赎回份额")
    trade = market.trade(now)
    conf = market.shift(trade, lag if lag in (1, 2, 3) else 1)
    if not market.trusted(today, conf):
        issues.append("交易日历等待公告")
    if rule.get("confirm") != str(conf) and not (staged and stale):
        issues.append(CONFIRM_MISMATCH)
    if row.get("unmatched"):
        # Only an application exists. Do not fabricate a book value, shares or rules.
        issues = ["在途申请尚未匹配持仓，等待平台更新"]
        if any(t["qty"] is None for t in pending):
            issues.append("部分申请金额或份额待核对")

    plans = []
    events = []
    out = []
    eligible = ZERO
    # Staged forecasts use all confirmed, unsold lots. Only a verified open
    # quantity can become a ready plan, even if the API anticipates tomorrow.
    usable = remaining if staged else av or ZERO
    # An order placed after close may be accepted on the unlock date. A T+1
    # confirmation, a fund-wide "open" flag or a balance alone cannot prove this.
    unlocks = {
        lot["bought"]: market.shift(lot["bought"] + DAY * offset)
        for lot in lots if offset is not None
    }
    due = sum(
        (lot["left"] for lot in lots if lot["bought"] in unlocks and unlocks[lot["bought"]] <= trade),
        ZERO,
    )
    stage_matches = (
        staged and partial_scope and not issues and not locked
        and accounts == 1 and banks == 1 and not sh.get("has_on_way")
        and not pending and due > 0 and av == due and held in (total, due)
        and market.trusted(today, conf)
    )
    # Do not extrapolate a one-evening window across a weekend or holiday.
    observed_pm = (
        rule.get("period") == today.strftime("%Y%m%dpm")
        and rule.get("confirm") == str(conf)
    )
    after_hours = (
        stage_matches and market.open(today) and now.hour >= 15
        and trade == today + DAY and trade in unlocks.values() and (not stale or observed_pm)
    )
    dated = defaultdict(lambda: ZERO)
    for lot in lots:
        dt, qty = lot["bought"], lot["left"]
        unlock = unlocks.get(dt)
        # age 包含今天，billing 不含预计赎回确认日。两者都从申购确认日起算。
        # 盘后 age 可能仍是 4，billing 已变为 7。见 docs/免赎时间与进度.md。
        item = {
            "date": str(dt),
            "volume": float(qty),
            "initial": float(lot["original"]),
            "coupon": money(lot["coupon"]) if lot["coupon"] is not None else None,
            "age": max(0, (today - dt).days + 1),
            "billing": (conf - dt).days,
            "value": money(qty * nav) if nav else None,
            "portion": 0,
        }
        if unlock:
            item.update(unlock=str(unlock), provisional=not market.trusted(dt, unlock))
        if not issues and days and lag in (1, 2, 3):
            if unlock:
                first = safe = unlock
                advance = after_hours and unlock == trade
                early = today if advance else unlock
                ok = today >= unlock or advance
                item["afterHours"] = advance
            else:
                early, first, safe = market.window(dt, days, lag)
                ok = (conf - dt).days >= days and trade >= first
            if ok:
                eligible += qty
            else:
                dated[early] += qty
            item.update(
                early=str(early),
                first=str(first),
                safe=str(safe),
                eligible=ok,
                provisional=not market.trusted(dt if staged else min(today, early), safe),
            )
        item["estimatedRate"] = None
        if item.get("eligible") and not issues and not stale:
            item["estimatedRate"] = "0.00%"
        elif not staged and not issues and not stale and days and 0 <= item["billing"] < days:
            item["estimatedRate"] = next(
                (rate for left, rate in reversed(ladder) if left <= item["billing"]), None
            )
        out.append(item)
    raw = min(eligible, usable)
    cap = order_cap(raw, usable, minimum, keep)
    if not separate and raw > 0 and raw < usable and keep is None:
        issues.append("部分赎回最低保留份额未知")
    if separate and not issues:
        schedule = list(separate_plans(lots, out, minimum))
        cap = sum((p["qty"] for p in schedule if p["kind"] == "ready"), ZERO)
    else:
        schedule = redemption_plans(lots, cap, raw, dated, usable, minimum, keep)
    needs_refresh = stale and cap > 0
    review_open = staged and cap > 0 and (
        stale or locked or app_check or after_hours
        or av not in (eligible, remaining)
        or held not in (total, eligible + reserved, eligible)
        or any(item.get("provisional") and item.get("eligible") for item in out)
    )
    if not issues:
        # Reserve today's shares even on a stale snapshot so future dates never count them twice.
        for plan in schedule:
            qty = plan["qty"]
            plan["qty"] = float(qty)
            if sync:
                plan["sync"] = True
            if plan["kind"] == "ready" and sync:
                plan.update(kind="check", value=None if stale else money(qty * nav))
                # An open, reconciled share balance supports a submission estimate.
                # The earlier sale stays unverified for accounting until its list updates.
                period = today.strftime("%Y%m%d") + ("pm" if now.hour >= 15 else "am")
                plan["canApply"] = (
                    not stale and rule.get("period") == period
                    and sh.get("requires_app_handling") is False
                    and all(out[p["lot"]]["eligible"] and not out[p["lot"]]["provisional"]
                            for p in plan["parts"])
                )
            elif plan["kind"] == "ready" and review_open:
                plan.update(kind="check", value=money(qty * nav) if nav else None)
                plan["afterHours"] = any(out[p["lot"]]["afterHours"] for p in plan["parts"])
                if not stale and stage_matches and eligible == due and not any(
                    out[p["lot"]]["provisional"] for p in plan["parts"]
                ):
                    # Estimate only. Keep the verified cap, portions and direct
                    # order status separate from a platform-dependent request.
                    plan["appEstimate"] = True
            elif plan["kind"] == "ready":
                if stale:
                    if separate:
                        plan.update(kind="check", refresh=True, value=None)
                        plans.append(plan)
                    continue
                if separate:
                    plan["value"] = money(qty * nav) if nav else None
                for part in plan["parts"]:
                    out[part["lot"]]["portion"] = part["qty"]
            elif plan["kind"] == "wait":
                # 未来计划按计划提交日计算确认日，不能复用此刻申请的 conf。见 docs/免赎时间与进度.md。
                d = plan["day"]
                accepted = d if staged else market.shift(d, 1)
                future_confirm = market.shift(accepted, lag)
                provisional = not market.trusted(today, future_confirm)
                plan.update(
                    day=str(d),
                    trade=str(accepted),
                    confirm=None if provisional else str(future_confirm),
                    arrival=(
                        {} if provisional or stale or sync
                        else arrival_dates(rule, market, today, conf, future_confirm)
                    ),
                    staged=staged,
                    value=money(qty * nav) if nav else None,
                    code=code,
                    name=name,
                    provisional=provisional,
                )
                if not sync:
                    events.append(plan)
            plans.append(plan)
    if review_open:
        issues.append("刷新后核对开放份额" if stale else "请在天天基金 App 核实可赎份额")
    if issues or stale or sync:
        cap = ZERO
        if not any(p.get("canApply") for p in plans):
            for item in out:
                item["estimatedRate"] = None
    elif not staged and not separate:
        add_early_estimates(lots, out, ladder, market, now, lag, nav, usable, minimum, keep)
    if row.get("unmatched") and all(t["type"] == "买入" and t["qty"] for t in pending):
        state, reason = "pending", issues[0]
    elif not lots and pending and not usable and not moving and not issues:
        state = "pending"
        reason = "、".join(dict.fromkeys(x["type"] + "待确认" for x in pending))
    elif moving:
        state, reason = "pending", issues[0]
    elif locked and issues and not review_open:
        state, reason = "locked", issues[0]
    elif issues or not lots:
        state, reason = "review", issues[0] if issues else "批次待核对"
    elif sync:
        state, reason = "sync", "赎回详情已确认，交易列表仍在途。估值暂不计入免赎合计。"
    elif needs_refresh:
        state, reason = "review", "等待刷新后核对份额"
    elif cap > 0:
        state, reason = "ready", ("可用份额均达标" if cap == usable else "部分达标，勿超出免赎份额")
    elif raw > 0:
        state = "small"
        reason = "单笔份额未满足起赎要求" if separate else (
            f"达标 {raw:,.2f} 份，最低 {minimum:,.2f} 份" if raw < minimum else "未达到最低保留份额"
        )
    elif staged:
        state, reason = "locked", "持有期内不可赎回，解锁后免赎回费"
    else:
        state, reason = "wait", "未满免赎期限"
    free_value = money(cap * nav) if nav else None
    if separate and cap and nav:
        free_value = float(sum(num(p["value"]) for p in plans if p["kind"] == "ready"))
    return {
        "code": code,
        "name": name,
        "book": cash(row["assetValue"]),
        "unmatched": bool(row.get("unmatched")),
        "lots": out,
        "pending": pending,
        "available": None if av is None else float(av),
        "balance": balance,
        "cap": float(cap),
        "eligible": float(eligible),
        "freeValue": free_value,
        "separate": separate,
        "nav": float(nav) if nav else None,
        "navDate": sh.get("reference_nav_date") or rule.get("navDate"),
        "min": str(minimum) if minimum is not None else None,
        "keep": str(keep) if keep is not None else None,
        "fallback": fallback,
        "staged": staged,
        "appCheck": staged and app_check,
        "unlockOffset": offset,
        "zeroFee": zero_fee,
        "status": state,
        "reason": reason,
        "issues": list(dict.fromkeys(issues)),
        "days": days,
        "fees": [t for t in rule["fees"] if isinstance(t, dict)]
                if isinstance(rule.get("fees"), list) else [],
        "trade": str(trade),
        "confirm": str(conf) if lag else None,
        "arrival": {} if issues or stale or sync or (staged and not cap) else arrival_dates(rule, market, today, conf),
        "next": events[0]["day"] if events and (staged or not stale) else None,
        "plans": plans,
        "events": events,
        "checked": rule.get("checked"),
        "category": rule.get("risk", "基金"),
    }


def audit_plans(f, stale, today):
    """Cross-check the projected rows against the unsold lots, before any roll-up."""
    lots, plans = f["lots"], f["plans"]
    if f["unmatched"]:
        return None
    if not lots and not plans and not f["available"] and not f["cap"]:
        # A pending purchase or a full exit can explain the whole book. Do
        # not let just any pending order mask an unrelated missing balance.
        amounts = [t["qty"] if t["type"] == "买入" else t["value"] for t in f["pending"]]
        if (f["book"] is not None and None not in amounts
                and abs(num(f["book"]) - sum(map(num, amounts), ZERO)) <= Decimal("0.02")):
            return None
    volumes = [num(lot["volume"]) for lot in lots]
    remaining = sum(volumes, ZERO)
    totals = dict.fromkeys(("ready", "wait", "small", "check"), ZERO)
    used = [ZERO] * len(lots)
    ready = [ZERO] * len(lots)
    errors, warnings, gaps = [], [], []
    blocked = bool(f["issues"]) and not plans
    if (not blocked and not f["staged"] and f["available"] is not None
            and num(f["available"]) != remaining):
        errors.append("批次剩余合计与平台可用份额不符")
    # An expired view intentionally hides the former ready row. A blocked fund
    # still needs a visible reason, without claiming that the queue lost it.
    refresh_only = {"等待刷新后核对份额", "刷新后核对开放份额", CONFIRM_MISMATCH}
    warnings.extend(issue for issue in f["issues"] if not (stale and issue in refresh_only)
                    and not (issue == "请在天天基金 App 核实可赎份额"
                             and any(p.get("appEstimate") for p in plans)))
    if not lots:
        warnings.append("有持仓，未找到对应买入批次")
    elif not plans and not blocked and not stale:
        errors.append("有剩余份额但没有免赎计划")
    if not f["nav"] and lots:
        warnings.append("缺少参考净值，暂不估算金额")

    calendar_plans = []
    for p in plans:
        kind = p.get("kind") if isinstance(p, dict) else None
        if kind not in totals or not isinstance(p.get("parts"), list) or not p["parts"]:
            errors.append("计划缺少有效的批次明细")
            continue
        if kind == "wait" and not p.get("sync"):
            calendar_plans.append(p)
        allocated = ZERO
        for part in p["parts"]:
            i = part.get("lot") if isinstance(part, dict) else None
            qty = amount(part.get("qty"), "份") if isinstance(part, dict) else None
            if type(i) is not int or not 0 <= i < len(lots) or not qty:
                errors.append("计划引用的批次或份额无效")
                continue
            used[i] += qty
            allocated += qty
            if kind == "ready":
                ready[i] += qty
            if kind == "wait" and (not isinstance(p.get("day"), str)
                                   or p["day"] < lots[i].get("early", "")
                                   or p["day"] < str(today) or p.get("code") != f["code"]):
                errors.append("等待计划的日期缺失或早于免赎时间")
        if allocated != amount(p.get("qty"), "份"):
            errors.append("计划份额与所列批次合计不符")
        totals[kind] += allocated

    for i, (qty, assigned) in enumerate(zip(volumes, used)):
        delta = qty - assigned
        if delta > 0 and (blocked or (stale and lots[i].get("eligible"))):
            totals["check"] += delta
        elif delta:
            errors.append("剩余批次未完整排期" if delta > 0 else "同一批次份额重复计入")
            gaps.append(dict(lot=i, difference=float(delta)))
        if ready[i] != num(lots[i]["portion"]):
            errors.append("批次免赎份额与当前计划不符")
    if totals["ready"] != num(f["cap"]):
        errors.append("当前免赎合计与计划不符")
    if calendar_plans != f["events"]:
        errors.append("等待计划与赎回日历不符")

    # Recompute eligibility from confirmation dates and the minimum, independent
    # of the generated eligible flags. A valid carried tail is not a missing order.
    if (lots and not stale and not f["issues"] and f["status"] != "sync"
            and f["days"] and f["confirm"]):
        confirm = date.fromisoformat(f["confirm"])
        minimum = num(f["min"], None)
        if f["staged"]:
            mature = [q if l["unlock"] <= str(today) else ZERO for l, q in zip(lots, volumes)]
        else:
            mature = [qty if (confirm - date.fromisoformat(lot["date"])).days >= f["days"]
                      and f["trade"] > lot["date"] else ZERO for lot, qty in zip(lots, volumes)]
        if f["separate"]:
            expected = [q if minimum is not None and q >= minimum and q == cents(q) else ZERO
                        for q in mature]
        else:
            left = order_cap(sum(mature, ZERO), remaining, minimum, num(f["keep"], None))
            expected = []
            for q in mature:
                expected.append(min(q, left))
                left -= expected[-1]
        if any(a < b for a, b in zip(ready, expected)):
            errors.append("已达标的份额未列入可免赎计划")
        if any(a > b for a, b in zip(ready, expected)):
            errors.append("可免赎计划超出批次达标份额")
    if errors:
        # Quarantine only this fund. Keep the source lots and the signed gaps
        # for inspection. No duplicate row may survive in cards or the calendar.
        totals.update(ready=ZERO, wait=ZERO, small=ZERO, check=remaining)
        f.update(status="review", reason=errors[0], plans=[], events=[], cap=0,
                 freeValue=None, arrival={}, next=None, eligible=0)
        f["issues"] = list(dict.fromkeys(errors + f["issues"]))
        f.pop("waitingProgress", None)
        for lot in lots:
            lot.update(portion=0, estimatedRate=None)
            lot.pop("earlyEstimate", None)
    return dict(remaining=float(remaining) if lots else None,
                **{k: float(v) for k, v in totals.items()},
                gaps=gaps, failed=bool(errors), warnings=list(dict.fromkeys(errors + warnings)))


def coupon_report(trades, today=None, deferred=()):
    result = []
    omitted = defaultdict(int)
    for t in trades:
        kind = str(t["kind"])
        if kind not in BUY | SELL:
            continue
        state = trade_state(t)
        if state == "inactive":
            continue
        if state in ("missing", "review"):
            omitted["详情缺失" if state == "missing" else "状态待核实"] += 1
            continue
        pending = state == "pending"
        if pending and t["code"] in deferred:
            omitted["赎回待核对"] += 1
            continue
        day = confirmed_day(t)
        if not pending and (not day or (today and day > today)):
            omitted["确认日期缺失或无效" if not day else "确认日未到"] += 1
            continue
        buy = kind in BUY
        result.append(
            {
                "date": t["at"][:10] if pending else str(day),
                "at": t["at"],
                "code": t["code"],
                "name": t["name"],
                "pending": pending,
                "buy": buy,
                "amount": None
                if pending and not buy
                else cash(t.get("applyAmount" if pending else "confirmAmount")),
                "discount": cash(t.get("couponDiscountAmount")) if buy else 0,
                "paid": cash(t.get("actualPayAmount")) if buy else None,
                "fee": cash(t.get("charge"), fee=True),
            }
        )
    result.sort(key=lambda t: (t["date"], t["at"]), reverse=True)
    return result, dict(omitted)


def coupons(trades):
    return coupon_report(trades)[0]


def position(funds, trades, asof):
    """Reconcile lots to assets independently from known pending cash flows."""
    book = buys = sells = remaining = ZERO
    codes = {f["code"] for f in funds}
    book_known = len(codes) == len(funds)
    buys_known = sells_known = True
    review_sales = []
    valid = True
    for t in trades:
        state = trade_state(t)
        if state == "review" or (
            t.get("pending") and (state == "missing" or t["code"] not in codes)
        ):
            valid = False
            # A failed/cancelled detail cannot contribute a pending amount, even
            # if the list has not caught up. Keep the conflict visible for review.
            if t.get("pending") and t.get("confirmStatus") not in ("failed", "cancelled"):
                if str(t["kind"]) in BUY:
                    buys_known = False
                if str(t["kind"]) in SELL:
                    sells_known = False
                    review_sales.append(dict(
                        code=t["code"], name=t.get("name"), date=t["at"][:10],
                        detailConfirmed=bool(delayed_sale_detail(t, asof)),
                    ))
    for f in funds:
        if f.get("unmatched"):
            valid = False
        elif f["book"] is None:
            book_known = False
        value = num(f["book"])
        book += value
        nav = num(f["nav"])
        buy = sell = ZERO
        for t in f["pending"]:
            if t["type"] == "买入":
                if t["qty"] is None:
                    buys_known = False
                else:
                    buy += num(t["qty"])
            elif t["type"] == "赎回":
                if t["value"] is None:
                    sells_known = False
                else:
                    sell += num(t["value"])
            else:
                valid = False
        qty = sum((num(lot["volume"]) for lot in f["lots"]), ZERO)
        kept = num(money(qty * nav))
        # Rounding may differ by one cent between separate sales and the full position.
        if (qty and not nav) or abs(value - buy - sell - kept) > Decimal("0.02"):
            valid = False
        buys += buy
        sells += sell
        remaining += kept
    valid = valid and book_known and buys_known and sells_known
    return {
        "book": money(book) if book_known else None,
        "remaining": money(remaining) if valid else None,
        "projected": money(remaining + buys) if valid else None,
        "buys": money(buys) if buys_known else None,
        "sells": money(sells) if sells_known else None,
        # A subtotal may be shown with a warning. Never use it for allocation.
        **({"reviewSales": review_sales} if review_sales else {}),
    }


def allocation(position, account_total):
    total = amount(account_total)
    if not total or position["book"] is None or num(position["book"]) > total:
        return None

    def ratio(name):
        value = position[name]
        if value is None or not ZERO <= num(value) <= total:
            return None
        return money(num(value) * 100 / total)

    return {"total": money(total), "remaining": ratio("remaining"), "projected": ratio("projected")}


SNAPSHOT_AGE = timedelta(minutes=20)


def expired(snap, now):
    start = datetime.fromisoformat(snap["started"])
    return (
        now - start > SNAPSHOT_AGE
        or now < start
        or start.date() != now.date()
        or (start.hour < 15 <= now.hour)
    )


def plan_calendar(funds, market, today):
    timeline = []
    sync_events = defaultdict(list)
    for f in funds:
        for plan in f["plans"]:
            if plan.get("sync") and plan["kind"] == "wait":
                sync_events[plan["day"]].append(plan)
    for j in range(30):
        dt = today + j * DAY
        timeline.append(
            {
                "day": str(dt),
                "open": market.open(dt),
                "known": market.trusted(dt, dt),
                "events": [e for f in funds for e in f["events"] if e["day"] == str(dt)],
                "syncEvents": sync_events[str(dt)],
            }
        )
    return timeline


def dashboard(snap, now, broken=False):
    """Check lots and fees for a given calculation time, including a cutoff during sync."""
    start = datetime.fromisoformat(snap["started"])
    today = now.date()
    deferred = snap.get("deferred", {})
    market = Market(snap["calendar"])
    stale = broken or expired(snap, now)
    grouped = defaultdict(list)
    for t in snap["trades"]:
        grouped[t["code"]].append(t)
    # 用受理日判断是否刚跨过一次收盘。错过盘后同步时，零点仍保留相同的进度。
    trade = market.trade(now)
    from_previous_trade_day = stale and not broken and market.shift(market.trade(start), 1) == trade
    funds = []
    for row in unique_funds(snap["funds"]):
        trades = grouped.pop(row["fundCode"], [])
        f = one_fund(row, trades, market, now, stale, start.date())
        # 盘后受理日切换，上午快照的确认日会失效。只保留当时可核实的等待进度，
        # 不把旧计划、金额或可申请状态带入当前计算和日历。
        if from_previous_trade_day and f["issues"] == [CONFIRM_MISMATCH]:
            prior = one_fund(row, trades, market, start, stale=True, snapshot_day=start.date())
            f["waitingProgress"] = [
                {"day": p["day"], "lots": [part["lot"] for part in p["parts"]]}
                for p in prior["plans"]
                if p["kind"] == "wait" and p["day"] >= str(today) and not p["provisional"]
                and not any(prior["lots"][part["lot"]]["provisional"] for part in p["parts"])
            ]
        funds.append(f)
    for code, trades in grouped.items():
        if code in deferred:
            # An unresolved exit is not a new holding or another pending sale.
            continue
        pending = [
            t for t in trades if trade_state(t) == "pending" and str(t["kind"]) in BUY | SELL
        ]
        if pending:
            row = {
                "fundCode": code,
                "fundName": pending[0]["name"],
                "assetValue": None,
                "unmatched": True,
            }
            funds.append(one_fund(row, pending, market, now, stale))
    for f in funds:
        if stale and f["status"] == "review" and not f["issues"]:
            f["issues"] = ["等待刷新后核对份额"]
        # Round each application to cents before computing totals.
        for t in f["pending"]:
            t["value"] = (
                money(num(t["qty"]) * num(f["nav"]))
                if f["nav"] and t["type"] == "赎回" and t["qty"] is not None
                else None
            )
        f["audit"] = audit_plans(f, stale, today)
    entries, omitted = coupon_report(snap["trades"], today, deferred)
    p = position(funds, snap["trades"], min(today, start.date()))
    if deferred:
        p.update(book=None, remaining=None, projected=None, sells=None)
    return {
        "asof": snap["at"],
        "audit": dict(funds=sum(bool(f["audit"]) for f in funds),
                      lots=sum(len(f["lots"]) for f in funds if f["audit"]),
                      flagged=[f["code"] for f in funds if f["audit"] and f["audit"]["warnings"]]),
        "pendingChecks": sorted(deferred),
        "lastComplete": snap.get("lastComplete", snap["at"]),
        "now": now.isoformat(timespec="seconds"),
        "stale": stale,
        "funds": funds,
        "position": p,
        "allocation": allocation(p, snap.get("accountTotal")),
        "closed": not market.open(today),
        "trade": str(trade),
        "calendar": plan_calendar(funds, market, today),
        "coupons": entries,
        "couponOmissions": omitted,
        "historyStart": snap["from"],
        "errors": sum(bool(t.get("error")) for t in snap["trades"]),
    }
