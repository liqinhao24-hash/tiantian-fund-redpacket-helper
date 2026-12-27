"""Only financial read operations are allowed. Never expose raw results or IDs to the browser."""

from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
import subprocess
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from paths import STATE, WINDOWS

import skill_guard
import channel

if WINDOWS:
    # The dashboard's current and trailing-year timestamps use Beijing time.
    ZONE = timezone(timedelta(hours=8), "Asia/Shanghai")
else:
    from zoneinfo import ZoneInfo
    ZONE = ZoneInfo("Asia/Shanghai")
ROOT = STATE
DB = ROOT / "account.sqlite3"
DAY = timedelta(days=1)
ALLOWED = skill_guard.ALLOWED
BUY = {"22", "39"}
SELL = {"8151", "890", "24"}


class LoginRequired(Exception):
    pass


class ExpiredLogin(LoginRequired):
    """The CLI can still find a stored session even though it has expired."""


class Quota(Exception):
    pass


def limited(skill="TRADE_QUERY"):
    return load("blocked:" + skill) == str(clock().date())


class SyncError(Exception):
    pass


class Unavailable(Exception):
    """Missing business result. A transport-level success does not suffice."""


def clock():
    return datetime.now(ZONE)


def connect():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(DB, timeout=12)
    db.execute(
        "CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated INTEGER)"
    )
    return db


def load(key, default=None, age=None):
    with closing(connect()) as db:
        row = db.execute("SELECT value,updated FROM cache WHERE key=?", (key,)).fetchone()
    if row and (age is None or time.time() - row[1] < age):
        return json.loads(row[0])
    return default


def save(key, value):
    with closing(connect()) as db, db:
        if key == "snapshot":
            # A complete refresh or an account change invalidates any partial view.
            db.execute("DELETE FROM cache WHERE key='partial_snapshot'")
        db.execute(
            "INSERT OR REPLACE INTO cache VALUES(?,?,?)",
            (key, json.dumps(value, ensure_ascii=False), int(time.time())),
        )


def latest_snapshot():
    return load("partial_snapshot") or load("snapshot")


def record_query(started, action, valid):
    """Count local TRADE_QUERY invocations, never identifiers or query parameters."""
    with closing(connect()) as db, db:
        db.execute(
            """CREATE TABLE IF NOT EXISTS usage (
            day TEXT, action TEXT, attempts INTEGER, valid INTEGER, since TEXT,
            PRIMARY KEY (day, action))"""
        )
        db.execute(
            """INSERT INTO usage VALUES(?,?,1,?,?)
            ON CONFLICT(day, action) DO UPDATE SET attempts=attempts+1, valid=valid+excluded.valid""",
            (str(started.date()), action, int(valid), started.isoformat(timespec="seconds")),
        )


def usage():
    with closing(connect()) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='usage'"
        ).fetchone():
            return None
        since = db.execute("SELECT MIN(since) FROM usage").fetchone()[0]
        counts = db.execute(
            "SELECT action, attempts, valid FROM usage WHERE day=?", (str(clock().date()),)
        ).fetchall()
    return dict(
        since=since,
        attempts=sum(n for _, n, _ in counts),
        valid=sum(v for _, _, v in counts),
        **{a: n for a, n, _ in counts},
    )


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def call(*args):
    # The broker independently requires both flags on every business request.
    if args[0] == "invoke":
        version = skill_guard.REVIEWED[args[1]][0]
        args = (*args, "--skill-version", version, "--no-auto-update")
    try:
        res = channel.cli(*args)
    except PermissionError as exc:
        raise Unavailable("本机隔离或完整性检查未通过，已停止本次同步。") from exc
    raw = res.stdout + res.stderr
    try:
        result = json.loads(res.stdout)
    except ValueError:
        result = None
    if args[0] == "invoke":
        skill_guard.check_update_response(args[1], result, res.stderr)
    if re.search(
        "cli_login_required|登录态失效|登录态已过期|用户信息校验失败|token expired|请重新登录|token 失效",
        raw,
        re.IGNORECASE,
    ):
        raise LoginRequired
    if "429" in raw and "每日调用次数" in raw and args[0] == "invoke":
        save("blocked:" + args[1], str(clock().date()))
        raise Quota
    if res.returncode:
        raise SyncError("天天基金查询失败")
    if result is None:
        raise SyncError("天天基金返回格式异常")
    return result


def account():
    a = call("status", "--json")["auth"]
    u = a.get("current_user") or {}
    identity = [u.get(k) for k in ("customer_no_masked", "user_id_masked", "passport_id_masked")]
    if a.get("has_token") and u.get("is_expired"):
        raise ExpiredLogin
    if not a.get("has_token") or not any(identity):
        raise LoginRequired
    return digest(json.dumps(identity))


_gate = threading.Lock()
_next = 0.0


def pace(interval):
    global _next
    with _gate:
        time.sleep(max(0, _next - time.monotonic()))
        _next = time.monotonic() + interval


def checked_body(obj, action):
    body = obj
    for key in ("data", "raw_result", "body"):
        body = body.get(key) if isinstance(body, dict) else None
    if not isinstance(body, dict) or obj.get("code") != 0 or body.get("success") is not True:
        raise SyncError("天天基金查询未成功")
    result = body.get(action + "_result")
    data = body.get("data")
    if action == "holding_list":
        valid = isinstance(result, list) and (bool(result) or not body.get("firstError"))
        label = "持仓"
    elif action == "holding_total":
        valid = isinstance(result, dict) and {"total", "fund"} <= result.keys()
        label = "账户总资产"
    elif action == "cash_calendar":
        valid = isinstance(result, dict) and isinstance(result.get("trades"), list)
        label = "赎回到账日历"
    elif action == "trade_list":
        valid = (
            isinstance(result, dict)
            and isinstance(result.get("trades"), list)
            and str(result.get("totalCount")).isdigit()
            and (bool(result["trades"]) or not body.get("firstError"))
        )
        label = "交易列表"
    elif action == "trade_detail":
        valid = (
            isinstance(result, dict)
            and {"tradeId", "fundCode", "confirmed", "confirmStatus"} <= result.keys()
        )
        label = "交易详情"
    elif action == "fund_shares":
        valid = (
            isinstance(data, dict)
            and {"fund_code", "total_shares", "available_shares"} <= data.keys()
        )
        label = "基金份额"
    elif action == "query":
        ext = body.get("expansion")
        valid = (
            isinstance(data, list)
            and data
            and isinstance(data[0], dict)
            and isinstance(ext, dict)
            and isinstance(ext.get("trade_info"), dict)
            and {"status", "fee_rates", "time_markers"} <= ext["trade_info"].keys()
        )
        label = "基金交易规则"
    else:
        raise ValueError("未知查询")
    if not valid:
        message = "天天基金暂未返回有效的" + label + "数据。"
        if "网络不给力" in str(body.get("firstError")):
            message += "平台提示网络异常。"
        raise Unavailable(message)
    return body


def invoke(skill, action, params):
    if action not in ALLOWED.get(skill, ()):
        raise ValueError("非只读操作")
    if not skill_guard.valid_request(skill, action, params):
        raise Unavailable(f"{skill} 的 {action} 查询参数不符合已核对的格式。")
    for i in range(2):
        try:
            if limited(skill):
                raise Quota
            pace(2.18 if action == "trade_detail" else 0.35)
            if limited(skill):
                raise Quota
            started = clock()
            valid = False
            try:
                obj = call(
                    "invoke",
                    skill,
                    "--action",
                    action,
                    "--body",
                    json.dumps(params, separators=(",", ":")),
                )
                body = checked_body(obj, action)
                valid = True
                return body
            finally:
                if skill == "TRADE_QUERY":
                    record_query(started, action, valid)
        except (subprocess.TimeoutExpired, SyncError):
            if i:
                raise
            time.sleep(4)


def page(url):
    raw = channel.ask("public", url=url)
    return re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]*>", " ", raw)))


# Official SSE 2026 closing notice, supplemented by the published yearly schedule.
BASE_CLOSURES = {
    2026: [
        (1, 1, 1, 3),
        (2, 15, 2, 23),
        (4, 4, 4, 6),
        (5, 1, 5, 5),
        (6, 19, 6, 21),
        (9, 25, 9, 27),
        (10, 1, 10, 7),
    ]
}


def refresh_calendar():
    if load("sse_checked", age=12 * 3600):
        return
    try:
        text = page("https://www.sse.com.cn/disclosure/dealinstruc/closed/")
        m = re.search(r"(20\d\d)年休市安排", text)
        if not m:
            return
        year = int(m[1])
        block = text[m.end() :].split("相关公告")[0][:2000]
        spans = []
        for item in re.finditer(
            r"(\d+)月(\d+)日（星期.）(?:至(\d+)月(\d+)日（星期.）)?休市", block
        ):
            a, b, c, d = item.groups()
            spans.append([int(a), int(b), int(c or a), int(d or b)])
        # Require all seven named holidays, including years with a joint autumn break.
        expected = ("元旦", "春节", "清明", "劳动", "端午", "中秋", "国庆")
        labels = re.findall(r"([^\s，。；：:]+)[：:]\s*\d+月", block)
        complete = all(any(name in label for label in labels) for name in expected)
        previous = None
        for a, b, c, d in spans:
            start, end = date(year, a, b), date(year, c, d)
            if start > end or (previous and previous >= start) or (end - start).days > 15:
                return
            previous = end
        if (
            complete
            and 6 <= len(spans) == len(labels) <= 9
            and spans[0][:2] == [1, 1]
            and any(a <= 10 <= c for a, _, c, _ in spans)
        ):
            save("sse:" + str(year), spans)
            save("sse_checked", True)
    except (OSError, subprocess.SubprocessError, ValueError):
        pass


def calendar_data(year):
    return {str(y): load("sse:" + str(y), BASE_CLOSURES.get(y)) for y in range(year - 1, year + 2)}


def terms(code, now, force):
    key = "rule:" + code
    old = load(key, age=4 * 3600)
    period = now.strftime("%Y%m%d") + ("pm" if now.hour >= 15 else "am")
    if not force and old and old["period"] == period and old.get("lag"):
        return old
    b = invoke("TTFUND_BASE_INFOS", "query", {"fcode": code, "nav_range": "y"})
    trade = b["expansion"]["trade_info"]
    obj = b["data"][0]
    if obj["FCODE"] != code:
        raise SyncError("基金代码未匹配")
    markers = trade["time_markers"]
    rule = {
        "period": period,
        "status": trade["status"].get("redeem_status"),
        "fees": trade["fee_rates"].get("redeem") or [],
        "confirm": markers.get("share_confirm_date"),
        "arrival": {
            route: markers.get(field)
            for route, field in (
                ("wallet", "wallet_arrival_date"),
                ("fast", "wallet_fast_arrival_date"),
                ("bank", "bank_card_arrival_date"),
            )
        },
        "nav": obj.get("DWJZ"),
        "navDate": obj.get("FSRQ"),
        "name": obj.get("SHORTNAME") or "",
        "fullName": obj.get("FULLNAME") or "",
        "cycle": obj.get("CYCLE") or "",
        "risk": obj.get("FTYPE") or "",
        "checked": clock().isoformat(timespec="seconds"),
    }
    # Public product terms only. No account or trade identifiers sent.
    try:
        s = page("https://fundf10.eastmoney.com/jjfl_" + code + ".html")
        for k, label in [("min", "最小赎回份额"), ("keep", "部分赎回最低保留份额")]:
            m = re.search(label + r"\s*([\d,.]+)\s*份", s)
            if m:
                rule[k] = m[1].replace(",", "")
        m = re.search(r"卖出确认日\s*T\s*\+\s*(\d+)", s)
        rule["lag"] = int(m[1]) if m else None
        rule["fifo"] = "先进先出" in s
        rule["publicFees"] = (
            s.split("适用期限 赎回费率")[-1].split("友情提示")[0][:600]
            if "适用期限 赎回费率" in s
            else ""
        )
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    save(key, rule)
    return rule


def fund_data(row, now, force, prior=None):
    code = row["fundCode"]
    try:
        if prior is not None:
            x = dict(prior, fund_code=code)
        else:
            x = invoke("TTFUND_AI_FUND_TRADE", "fund_shares", {"fund_code": code})["data"]
        if x["fund_code"] != code:
            raise SyncError("份额代码不符")
        row["shares"] = {
            k: x.get(k)
            for k in (
                "total_shares",
                "available_shares",
                "availability_reason_code",
                "reference_nav",
                "reference_nav_date",
                "share_account_count",
                "bank_account_count",
                "has_on_way",
                "requires_app_handling",
                "scope",
            )
        }
    except (LoginRequired, Unavailable):
        raise
    except (SyncError, Quota, subprocess.TimeoutExpired):
        row["shares"] = {}
    try:
        row["rule"] = terms(code, now, force)
    except (LoginRequired, Unavailable):
        raise
    except (SyncError, Quota, subprocess.TimeoutExpired):
        row["rule"] = {}
    return row


def history(start, end):
    q = {
        "tradeType": "fund",
        "dateType": "7",
        "startDate": str(start),
        "endDate": str(end),
        "statu": "0",
        "busType": "0",
        "pageSize": 500,
    }
    result = invoke("TRADE_QUERY", "trade_list", {"body": q})["trade_list_result"]
    rows = result["trades"]
    if len(rows) >= 500 or int(result["totalCount"]) > len(rows):
        if start >= end:
            raise SyncError("单日流水超过查询上限")
        middle = start + (end - start) // 2
        return history(start, middle) + history(middle + DAY, end)
    return rows


def trade_state(t):
    """One classification for FIFO, pending applications, and payment statistics."""
    if t.get("error"):
        return "missing"
    pending, confirmed = t.get("pending"), t.get("confirmed")
    status = t.get("confirmStatus")
    label = re.sub(r"\s+", "", str(t.get("listStatus") or ""))
    detail = re.sub(r"\s+", "", str(t.get("detailStatus") or ""))
    if "部分" in label or "部分" in detail:
        return "review"
    rejected = any(x in text for text in (label, detail) for x in ("失败", "撤单", "已撤"))
    final_labels = ("成功", "确认成功", "已确认", "已确认成功", "交易成功")
    success = label in final_labels
    if status in ("failed", "cancelled") and confirmed is False and pending is False:
        return "review" if success or detail in final_labels else "inactive"
    if rejected:
        return "review"
    if status == "confirmed" and confirmed is True and pending is False:
        if (label and not success) or detail in ("在途", "待确认", "确认中", "处理中"):
            return "review"
        return "confirmed"
    if status == "in_progress" and confirmed is False and pending is True:
        if detail in final_labels or (
            label
            and not re.fullmatch(
                r"(?:申请成功|已受理|申请受理成功|受理成功|已提交|申请已提交|待确认|待处理|确认中|处理中|在途|支付完成|已支付|交易中)(?:[（(](?:支付完成|已支付|待确认|确认中)[）)])?",
                label,
            )
        ):
            return "review"
        return "pending"
    return "review"


def confirmed_day(t):
    # 申购批次从平台确认日起算。缺失时不能拿申请日或净值日补齐，见 docs/免赎时间与进度.md。
    raw = t.get("confirmDate")
    try:
        day = date.fromisoformat(raw)
        return day if str(day) == raw else None
    except (TypeError, ValueError):
        return None


def unique_funds(rows):
    """A fund-level share query cannot allocate lots across repeated holding rows."""
    funds = {}
    for row in rows:
        code = row["fundCode"]
        if code in funds:
            funds[code] = dict(funds[code], duplicate=True, assetValue=None)
        else:
            funds[code] = row
    return list(funds.values())


def needs_payment(t):
    return (
        str(t["kind"]) in BUY
        and trade_state(t) == "confirmed"
        and any(
            str(t.get(k) or "").strip() in ("", "--") and t.get(k) != 0
            for k in ("actualPayAmount", "couponDiscountAmount")
        )
    )


def payment_rechecks(last, now, current):
    # Rotate through old gaps, without starting another sync or rereading every order.
    today = str(now.date())
    gaps = [
        t
        for t in last.get("trades", ())
        if t.get("order") in current and needs_payment(t) and t.get("paymentChecked") != today
    ]
    gaps.sort(key=lambda t: (t.get("paymentChecked") or "", t["at"]))
    return {t["order"] for t in gaps[:3]}


def parse_detail(t, owner, recheck=False, *, refresh_sale=False):
    key = "detail:" + owner + ":" + digest(t["tradeId"])
    d = load(key, age=14400 if t["onWay"] else None)
    required = (
        refresh_sale
        or not d
        or t["onWay"] != d.get("wasPending", False)
        or t["statusText"] != d.get("listStatus")
        or trade_state(dict(d, pending=t["onWay"])) == "review"
        or (d.get("confirmed") and not confirmed_day(d))
    )
    today = str(clock().date())
    if required or (recheck and d.get("paymentChecked") != today):
        q = {
            "tradeType": "fund",
            "tradeId": t["tradeId"],
            "dateType": "1",
            "statu": "0",
            "busType": "0",
            "pageSize": 500,
        }
        try:
            detail = invoke("TRADE_QUERY", "trade_detail", {"body": q})["trade_detail_result"]
        except (SyncError, Unavailable, subprocess.TimeoutExpired):
            if required:
                raise
            # A failed optional retry must not discard a previously verified confirmation.
            d["paymentChecked"] = today
            save(key, d)
            return trade_row(d, t)
        if detail.get("fundCode") != t["fundCode"] or detail.get("tradeId") != t["tradeId"]:
            raise SyncError("交易详情未匹配")
        if detail.get("businessCode") is not None and str(detail["businessCode"]) != str(
            t["businessCode"]
        ):
            raise Unavailable("交易列表与详情的业务类型不一致。")
        previous = d
        d = {
            k: detail.get(k)
            for k in (
                "confirmStatus",
                "confirmed",
                "confirmDate",
                "applyAmount",
                "confirmVol",
                "confirmAmount",
                "couponDiscountAmount",
                "actualPayAmount",
                "charge",
                "businessType",
            )
        }
        d["listStatus"] = t["statusText"]
        d["detailStatus"] = detail.get("statusText")
        d["wasPending"] = bool(t["onWay"])
        state = trade_state(dict(d, pending=t["onWay"]))
        if state == "confirmed" and str(t["businessCode"]) in BUY:
            d["paymentChecked"] = today
            if not required and all(
                d.get(k) == previous.get(k) for k in ("confirmDate", "confirmVol", "confirmAmount")
            ):
                for k in ("actualPayAmount", "couponDiscountAmount"):
                    if d.get(k) in (None, "", "--") and previous.get(k) is not None:
                        d[k] = previous[k]
        if state in ("pending", "inactive") or (state == "confirmed" and confirmed_day(d)):
            save(key, d)
    return trade_row(d, t)


def trade_row(d, t):
    return dict(
        d,
        code=t["fundCode"],
        name=t["fundName"],
        kind=str(t["businessCode"]),
        at=t["tradeTime"],
        pending=t["onWay"],
        order=digest(t["tradeId"])[:16],
    )


def check_history(last, orders, start, end):
    """Only compare confirmed applications still inside the requested date range."""
    lost = [
        t
        for t in last.get("trades", ())
        if t.get("confirmed") is True
        and str(start) <= t["at"][:10] <= str(end)
        and t.get("order")
        and t["order"] not in orders
    ]
    if lost:
        raise Unavailable(f"同一查询期内少了 {len(lost)} 笔已确认流水，暂不更新。")


def decimal_value(raw):
    try:
        n = Decimal(str(raw).strip().rstrip("元份").replace(",", ""))
        if n.is_finite() and 0 <= n and n.adjusted() <= 18:
            return n
    except InvalidOperation:
        pass
    return None


def cents(x):
    return x.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def amount(value, unit="元", *, required=False, fee=False):
    """Decimal with a checked unit. Unknown and percentage values never become zero."""
    raw = str(value).strip()
    if raw.endswith(unit):
        raw = raw[:-1].strip()
    elif required:
        return None
    if not re.fullmatch(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?", raw):
        return None
    x = Decimal(raw.replace(",", ""))
    if x.adjusted() > 18:
        return None
    if fee:
        return abs(x)
    return x if x >= 0 else None


def delayed_sale_detail(t, today):
    """Validate a full confirmation while the list still shows the order in transit."""
    confirmed = confirmed_day(t)
    qty = amount(t.get("applyAmount"), "份", required=True)
    if (
        t.get("error") or str(t["kind"]) not in SELL or t.get("pending") is not True
        or t.get("confirmed") is not True or t.get("confirmStatus") != "confirmed"
        or t.get("listStatus") not in ("申请成功", "已受理", "申请受理成功", "确认中", "待确认", "在途")
        or t.get("detailStatus") not in (
            "赎回金额确认、充值确认、开始计算收益", "赎回金额确认", "赎回确认成功",
            "确认成功", "已确认", "已确认成功", "交易成功", "成功",
        )
        or not confirmed or confirmed > today or not qty
        or qty != amount(t.get("confirmVol"), "份")
    ):
        return None
    try:
        applied = date.fromisoformat(t["at"][:10])
    except (ValueError, TypeError):
        return None
    if applied > confirmed:
        return None
    return applied, confirmed, qty


def book_matches(row, nav, total, buys=Decimal(0)):
    book = amount(row.get("assetValue"))
    if not nav or book is None:
        return False
    try:
        return abs(book - buys - cents(total * nav)) <= Decimal("0.02")
    except InvalidOperation:
        return False


def full_exit_matches(row, previous, current, today):
    """Reconcile a missing holding without promoting a list/detail conflict to confirmed."""
    sh = row.get("shares", {})
    counts = (sh.get("share_account_count"), sh.get("bank_account_count"))
    if (
        row.get("duplicate")
        or sh.get("has_on_way") is not True
        or any(type(n) is not int or n not in (0, 1) for n in counts)
    ):
        return False
    if sh.get("scope") == "current_redeemable_stages":
        if (
            sh.get("availability_reason_code") != "trade_fund_shares_no_current_redeemable_stage"
            or sh.get("total_shares") is not None
            or sh.get("available_shares") is not None
        ):
            return False
    elif sh.get("scope") == "all_share_accounts":
        if amount(sh.get("available_shares"), "份") != 0 or sh.get("availability_reason_code"):
            return False
    else:
        return False

    # Only the original pending sales may change. Match every order exactly once.
    old = {t["order"]: t for t in previous}
    if len(old) != len(previous) or len(old) != len(current) or not all(old):
        return False

    def effective_time(t):
        # A later purchase cannot fund an earlier redemption application.
        return (t["at"][:10] if t["kind"] in SELL else str(t.get("confirmDate")), t["at"])

    balance = redeemed = Decimal(0)
    for t in sorted(current, key=effective_time):
        prior = old.pop(t["order"], None)
        kind = t["kind"]
        if not prior or prior["kind"] != kind or prior["at"] != t["at"]:
            return False
        before, after = trade_state(prior), trade_state(t)
        if before == after == "inactive":
            continue
        day = confirmed_day(t)
        qty = amount(t.get("confirmVol"), "份")
        try:
            applied = date.fromisoformat(t["at"][:10])
        except (TypeError, ValueError):
            return False
        if kind not in BUY | SELL or not qty:
            return False
        if not day or not applied <= day <= today:
            return False
        if kind in SELL and prior.get("pending") is True:
            if after != "confirmed" and not delayed_sale_detail(t, today):
                return False
            if before != "pending" and delayed_sale_detail(prior, today) != (applied, day, qty):
                return False
            if any(amount(r.get("applyAmount"), "份", required=True) != qty for r in (prior, t)):
                return False
            redeemed += qty
        elif (
            before != "confirmed"
            or after != "confirmed"
            or confirmed_day(prior) != day
            or amount(prior.get("confirmVol"), "份") != qty
        ):
            return False
        balance += qty if kind in BUY else -qty
        if balance < 0:
            return False

    # The prior book still included the shares even if they were already reserved.
    if sh.get("scope") == "all_share_accounts" and amount(sh.get("total_shares"), "份") not in (
        0, redeemed
    ):
        return False
    nav = amount(sh.get("reference_nav")) or amount(row.get("rule", {}).get("nav"))
    return redeemed > 0 and balance == 0 and book_matches(row, nav, redeemed)


def check_exit(row, previous, current, today):
    """Require evidence of liquidation or cancellation for one missing holding."""
    code = row["fundCode"]
    prior = decimal_value(row.get("shares", {}).get("total_shares"))
    conflict = any(t["kind"] in SELL and trade_state(t) == "review" for t in current)
    if prior is None or conflict:
        if full_exit_matches(row, previous, current, today):
            return
        if conflict:
            raise Unavailable(f"{code} 赎回列表与详情不一致，清仓份额或金额未能核实。")
        raise Unavailable(f"{code} 持仓消失，上次总份额缺失，暂无法核实清仓。")
    if any(t["kind"] in SELL and trade_state(t) == "pending" for t in current):
        raise Unavailable(f"{code} 持仓列表已无记录，赎回仍在途，暂无法核实清仓。")
    old = {t["order"]: t for t in previous}
    pending_buys = {k for k, t in old.items() if t["kind"] in BUY and t.get("pending")}
    pending_sells = {k for k, t in old.items() if t["kind"] in SELL and t.get("pending")}
    sold = bought = Decimal(0)
    closed = {}
    for t in current:
        k = t["order"]
        if trade_state(t) == "inactive":
            pending_buys.discard(k)
            continue
        if trade_state(old.get(k, {})) == "confirmed":
            continue
        day = confirmed_day(t)
        qty = decimal_value(t.get("confirmVol"))
        if trade_state(t) != "confirmed" or not day or day > today or not qty:
            continue
        if t["kind"] in SELL:
            sold += qty
            closed[k] = qty
        elif t["kind"] in BUY:
            bought += qty
            pending_buys.discard(k)
    if not pending_buys and not row.get("duplicate"):
        if prior and sold == prior + bought:
            return
        if prior == 0 and not bought:
            # Some platforms reserve the full pending sale and report zero shares.
            if (
                pending_sells
                and pending_sells <= closed.keys()
                and all(
                    decimal_value(old[k].get("applyAmount")) == closed[k] for k in pending_sells
                )
            ):
                return
            if not pending_sells and any(
                t["kind"] in BUY and t.get("pending") for t in old.values()
            ):
                return
    raise Unavailable(f"{code} 持仓消失，未核实清仓或撤单，暂不更新。")


def same_pending_sale(previous, current):
    """Only isolate a known pending redemption. Never infer a completed sale here."""
    old = {t["order"]: t for t in previous}
    if not old or not all(old) or len(old) != len(previous) or len(old) != len(current):
        return False
    waiting = False
    for t in current:
        before = old.pop(t["order"], None)
        if not before or before["kind"] != t["kind"] or before["at"] != t["at"]:
            return False
        if t.get("pending") and t["kind"] in SELL:
            qty = amount(before.get("applyAmount"), "份", required=True)
            if (
                trade_state(before) != "pending" or trade_state(t) != "pending"
                or not qty
                or amount(t.get("applyAmount"), "份", required=True) != qty
            ):
                return False
            waiting = True
        elif trade_state(t) == trade_state(before) == "confirmed":
            if confirmed_day(t) != confirmed_day(before) or t.get("confirmVol") != before.get("confirmVol"):
                return False
        elif trade_state(t) != "inactive" or trade_state(before) != "inactive":
            return False
    return waiting


def check_holdings(last, funds, details, today, *, allow_partial=False):
    """Revisit unresolved holdings using the original evidence, even across restarts."""
    present = {f["fundCode"] for f in funds}
    checks = dict(last.get("deferred", {}))
    for row in last.get("funds", ()):
        code = row["fundCode"]
        if code not in present:
            checks[code] = dict(row=row, trades=[t for t in last["trades"] if t["code"] == code])
    deferred = {}
    for code, evidence in checks.items():
        if code in present:
            continue
        row, previous = evidence["row"], evidence["trades"]
        current = [t for t in details if t["code"] == code]
        try:
            check_exit(row, previous, current, today)
        except Unavailable:
            if not allow_partial or row.get("duplicate") or not same_pending_sale(previous, current):
                raise
            deferred[code] = evidence
    return deferred


def account_total(funds):
    """Return only totals from this synchronization. Never reuse a previous denominator."""
    try:
        raw = invoke("ACCOUNT_HOLDING", "holding_total", {})["holding_total_result"]
    except (Unavailable, SyncError, Quota, subprocess.TimeoutExpired):
        return None
    total, component = decimal_value(raw.get("total")), decimal_value(raw.get("fund"))
    values = [decimal_value(f.get("assetValue")) for f in funds]
    if component is None or None in values:
        return None
    if abs(sum(values) - component) > Decimal("0.02"):
        raise Unavailable("平台基金总额与逐只持仓金额不符，暂不更新。")
    return str(total) if total and total >= component else None


def cash_transfers(details, now):
    """Keep only unambiguous sale matches. Never store account or transfer identifiers."""
    pending = [t for t in details if t["kind"] in SELL and trade_state(t) == "pending"]
    if not pending:
        return
    months = [now.strftime("%Y-%m")]
    if (now + DAY * 10).month != now.month:
        months.append((now.replace(day=28) + DAY * 4).strftime("%Y-%m"))
    rows = []
    for month in months:
        q = {"month": month, "pageType": "2", "cashType": "1", "pageIndex": 1, "pageSize": 20}
        try:
            result = invoke("TRADE_QUERY", "cash_calendar", {"body": q})["cash_calendar_result"]
        except (Unavailable, SyncError, Quota, subprocess.TimeoutExpired):
            return
        if not str(result.get("totalCount")).isdigit() or int(result["totalCount"]) != len(
            result["trades"]
        ):
            return
        rows.extend(result["trades"])

    def key(code, stamp):
        return code, str(stamp).replace("T", " ").strip()

    for t in pending:
        target = key(t["code"], t["at"])
        if sum(key(p["code"], p["at"]) == target for p in pending) != 1:
            continue
        matches = [
            r
            for r in rows
            if isinstance(r, dict) and key(r.get("fundCode"), r.get("appTime")) == target
        ]
        if len(matches) != 1:
            continue
        r = matches[0]
        stamp = str(r.get("transferTime") or "").replace("T", " ").strip()
        if r.get("existedExceptionTransferState") or not re.fullmatch(
            r"\d{4}-\d\d-\d\d(?: \d\d:\d\d(?::\d\d)?)?", stamp
        ):
            continue
        try:
            if datetime.fromisoformat(stamp).date() < date.fromisoformat(t["at"][:10]):
                continue
        except ValueError:
            continue
        state = str(r.get("transferStateText") or "")
        label = (
            state
            if state in ("已到账", "预计到账", "划款中", "待到账", "已划款", "未到账", "待划款")
            else "划款时间"
        )
        t["transfer"] = {"time": stamp[:16], "state": label}


def synchronize(progress, force=False):
    if limited():
        raise Quota
    progress("核对本机天天基金版本")
    try:
        skill_guard.check_installation()
    except skill_guard.Incompatible as exc:
        raise Unavailable(str(exc)) from exc
    owner = account()
    if owner != load("owner"):
        save("snapshot", None)
        save("owner", owner)
    now = clock()
    start = min(date(now.year, 1, 1), now.date() - timedelta(days=365))
    progress("核对持仓与交易申请")
    rows = invoke("ACCOUNT_HOLDING", "holding_list", {})["holding_list_result"]
    for row in rows:
        if row.get("pType", row.get("ptype")) == "fund" and (
            not re.fullmatch("[0-9]{6}", str(row.get("fundCode", "")))
            or decimal_value(row.get("assetValue")) is None
        ):
            raise Unavailable("基金持仓的代码或金额不完整，暂不更新。")
    funds = unique_funds(
        [
            {k: r[k] for k in ("fundCode", "fundName", "assetValue")}
            for r in rows
            if r.get("pType", r.get("ptype")) in (None, "fund")
            and re.fullmatch(r"[0-9]{6}", r.get("fundCode") or "")
            and decimal_value(r.get("assetValue"))
        ]
    )
    recent = history(start, now.date())
    active = {r["fundCode"] for r in funds}
    trades = {}
    for t in recent:
        if (
            not isinstance(t.get("tradeId"), str)
            or not t["tradeId"].strip()
            or not re.fullmatch("[0-9]{6}", t.get("fundCode") or "")
            or type(t.get("onWay")) is not bool
        ):
            raise Unavailable("交易列表缺少有效的交易标识、基金代码或在途状态。")
        if t["tradeId"] in trades and t != trades[t["tradeId"]]:
            raise Unavailable("同一笔交易返回了不一致的记录。")
        trades[t["tradeId"]] = t
    # Intraday automatic refresh reuses unchanged shares for at most two hours.
    # Manual sync, new trade, changed asset, calendar boundary or scheduled slot forces a fresh query.
    last = latest_snapshot() or {}
    orders = {digest(k)[:16] for k in trades}
    check_history(last, orders, start, now.date())
    rechecks = payment_rechecks(last, now, orders)
    if not trades and any(
        t.get("confirmed") and str(start) <= t["at"][:10] <= str(now.date())
        for t in last.get("trades", ())
    ):
        raise Unavailable("交易列表为空，与查询期内已确认的流水不符。")
    signatures = defaultdict(list)
    for t in trades.values():
        signatures[t["fundCode"]].append((t["tradeId"], t["statusText"], t["onWay"]))
    keys = {code: digest(json.dumps(sorted(entries))) for code, entries in signatures.items()}
    old = {f["fundCode"]: f for f in last.get("funds", [])}
    old.update({code: item["row"] for code, item in last.get("deferred", {}).items()})
    total = account_total(funds) if funds else None

    def reuse(f):
        c = f["fundCode"]
        prev = old.get(c, {})
        if (
            not force
            and c not in last.get("deferred", {})
            and prev.get("shares")
            and prev.get("assetValue") == f["assetValue"]
            and c in keys
            and last.get("signatures", {}).get(c) == keys[c]
        ):
            at = datetime.fromisoformat(prev.get("shareTime") or "2000-01-01T00:00:00+08:00")
            if (
                at.date() == now.date()
                and (at.hour < 15) == (now.hour < 15)
                and 0 <= (now - at).total_seconds() < 7200
            ):
                f["shareTime"] = prev["shareTime"]
                return prev["shares"]
        f["shareTime"] = now.isoformat(timespec="seconds")
        return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(fund_data, f, now, force, reuse(f)): ("f", f) for f in funds}
        for t in sorted(trades.values(), key=lambda t: t["fundCode"] not in active):
            # A disappearing holding is newer evidence than a cached pending detail.
            refresh_sale = (
                t["fundCode"] not in active and t["onWay"] and str(t["businessCode"]) in SELL
            )
            recheck = digest(t["tradeId"])[:16] in rechecks
            job = pool.submit(parse_detail, t, owner, recheck, refresh_sale=refresh_sale)
            jobs[job] = ("t", t)
        details = []
        for i, job in enumerate(as_completed(jobs), 1):
            kind, item = jobs[job]
            try:
                res = job.result()
                if kind == "t":
                    details.append(res)
            except (LoginRequired, Unavailable, skill_guard.Incompatible):
                for j in jobs:
                    j.cancel()
                raise
            except (SyncError, Quota, subprocess.TimeoutExpired):
                if kind == "t":
                    details.append(
                        {
                            "code": item["fundCode"],
                            "kind": str(item["businessCode"]),
                            "name": item["fundName"],
                            "at": item["tradeTime"],
                            "pending": item["onWay"],
                            "error": True,
                            "order": digest(item["tradeId"])[:16],
                        }
                    )
            progress(f"核对份额、费率和流水 · {i}/{len(jobs)}")
    deferred = check_holdings(
        last, funds, details, now.date(),
        allow_partial=(
            bool(funds and total)
            and all(f.get("shares") and f.get("rule") for f in funds)
            and not any(t.get("error") for t in details)
        ),
    )
    cash_transfers([t for t in details if t["code"] not in deferred], now)
    refresh_calendar()
    if owner != account():
        raise LoginRequired
    details.sort(key=lambda d: d["at"], reverse=True)
    snap = {
        "signatures": keys,
        "funds": funds,
        "accountTotal": total,
        "trades": details,
        "at": clock().isoformat(timespec="seconds"),
        "from": str(start),
        "calendar": calendar_data(now.year),
        "started": now.isoformat(timespec="seconds"),
    }
    # Keep the last coherent snapshot on a transient regression in data coverage.
    if last:
        missing = sum(bool(t.get("error")) for t in details)
        prior_missing = sum(bool(t.get("error")) for t in last["trades"])
        incomplete = any(
            not f.get(k) and old.get(f["fundCode"], {}).get(k)
            for f in funds
            for k in ("shares", "rule")
        )
        if missing > prior_missing or incomplete:
            if limited():
                raise Quota
            raise Unavailable("本次返回的交易详情、份额或费率不完整。")
    if deferred:
        # Preserve the complete snapshot. Old rows are evidence only, never live holdings.
        snap["deferred"] = deferred
        snap["lastComplete"] = last.get("lastComplete") or last["at"]
        save("partial_snapshot", snap)
    else:
        save("snapshot", snap)
    return snap
