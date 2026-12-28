"use strict";
const $ = (id) => document.getElementById(id),
  key = document.querySelector('meta[name="local-key"]').content;
const icons = {
  lock: "M5 10h14v11H5z M8 10V7a4 4 0 1 1 8 0v3 M12 14v3",
  today: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  funds: "M3 7h18v13H3z M8 7V4h8v3 M3 11q9 5 18 0 M11 13v2h2v-2",
  calendar:
    "M4 5h16q1 0 1 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 1-2 M7 3v4 M17 3v4 M3 10h18 M8 14h1 M12 14h1 M8 17h1",
  gift: "M3 9h18v4H3z M5 13v8h14v-8 M12 9v12 M12 9Q2 8 6 4Q10 1 12 9Q14 1 18 4Q22 8 12 9",
  refresh: "M20 11a8 8 0 0 0-14-5L3 9m0-5v5h5 M4 13a8 8 0 0 0 14 5l3-3m0 5v-5h-5",
  moon: "M20.8 14A9 9 0 0 1 10 3.2 9 9 0 1 0 20.8 14Z",
  sun: "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.4 1.4 M17.6 17.6 19 19 M5 19l1.4-1.4 M17.6 6.4 19 5",
  eye: "M2 12Q12 -3 22 12Q12 27 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0",
  hide: "M3 3l18 18 M5 6Q3 8 2 12q5 8 13 6 M9 5q8-2 13 7l-3 4 M10 10q-3 5 4 4",
  right: "M9 5l7 7-7 7",
  close: "M6 6l12 12M18 6 6 18",
  check: "M20 12a8.5 8.5 0 1 1-5-8 M9 11l3 3 9-10",
  up: "M5 18 18 5M7 5h11v11",
  down: "M19 6 6 19M17 19H6V8",
  info: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 11v5 M12 7.5v.2",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 7v5l3 2",
  search: "M17.5 10.5a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M16 16l5 5",
  wallet: "M20 9V6H5a2 2 0 0 1 0-4h12v4 M3 4v14a2 2 0 0 0 2 2h15v-5 M21 10h-5a2.5 2.5 0 0 0 0 5h5z",
};
const icon = (n) =>
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' +
  icons[n] +
  '"/></svg>';

function readSetting(name) {
  try {
    return localStorage.getItem(name);
  } catch {
    return null;
  }
}
function saveSetting(name, value) {
  try {
    localStorage.setItem(name, value);
  } catch {
    // Keep the current tab usable when the browser blocks local storage.
  }
}
function themeMode(value) {
  return value === "dark" || value === "light" ? value : "system";
}
const systemDark = window.matchMedia?.("(prefers-color-scheme: dark)");
let theme = themeMode(readSetting("theme"));
function applyTheme() {
  const dark = theme === "dark" || (theme === "system" && systemDark?.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  const toggle = $("themeToggle");
  if (!toggle) return;
  const label = dark ? "切换到浅色模式" : "切换到深色模式";
  toggle.title = label + (theme === "system" ? "（当前跟随系统）" : "");
  toggle.setAttribute("aria-label", toggle.title);
  toggle.innerHTML = icon(dark ? "moon" : "sun");
  $("themeMode").value = theme;
}
function selectTheme(value) {
  theme = themeMode(value);
  saveSetting("theme", theme);
  applyTheme();
}
// Resolve the palette in <head> before the first paint, then bind the controls once.
if (systemDark) {
  applyTheme();
  systemDark.addEventListener("change", () => {
    if (theme === "system") applyTheme();
  });
}
window.addEventListener("storage", (event) => {
  if (event.key !== "theme" && event.key !== null) return;
  theme = themeMode(event.newValue);
  applyTheme();
});

const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const pages = { today: "今日操作", funds: "我的持仓", calendar: "赎回日历", gift: "红包收益" };
const labels = {
  ready: "可免赎",
  pending: "处理中",
  wait: "未到期",
  small: "不足起赎",
  locked: "锁定中",
  review: "待核实",
  sync: "需核实",
};
const week = "日一二三四五六",
  dow = (d) => week[new Date(d + "T12:00:00").getDay()];
const md = (d) => (d ? d.slice(5, 10).replace("-", "/") : "—"),
  longDate = (d) => Number(d.slice(5, 7)) + "月" + Number(d.slice(8, 10)) + "日";
const sum = (a, fn) => a.reduce((v, x) => v + (Number(fn(x)) || 0), 0);
const fmt = (x, n = 2) =>
  x == null ? "—" : Number(x).toLocaleString("zh-CN", { minimumFractionDigits: n, maximumFractionDigits: n });
let privateMode = readSetting("hide") === "1";
const num = (x) => (privateMode ? "••••" : fmt(x)),
  cash = (x) => (x == null ? "—" : privateMode ? "••••" : "¥" + fmt(x));
const reported = (x) => (x == null ? "未返回" : cash(x));
const totalMoney = (rows, key) =>
  rows.some((t) => t[key] == null) ? null : sum(rows, (t) => Math.round(t[key] * 100)) / 100;
const forecast = (events) => (events.some((e) => e.provisional) ? null : totalMoney(events, "value"));
function forecastText(events) {
  if (events.some((e) => e.provisional)) return "日历待核实";
  const value = forecast(events);
  return value == null ? "金额待核实" : cash(value);
}
const ratio = (v) => (v == null ? "待核实" : privateMode ? "••••" : fmt(v) + "%");
const routeLabels = { wallet: "活期宝", fast: "活期宝极速", bank: "银行卡" };
function arrivalText(a) {
  return Object.entries(routeLabels)
    .filter(([route]) => a?.[route])
    .map(([route, label]) => label + " " + esc(a[route].slice(5).replace("-", "/")))
    .join(" · ");
}
function transferText(t) {
  if (t.type !== "赎回") return "";
  return (
    '<small class="transfer">' +
    (t.transfer ? esc(t.transfer.state + " " + t.transfer.time) : "划款时间待核实") +
    "</small>"
  );
}
function summary(rows, key) {
  const missing = rows.filter((t) => t[key] == null).length;
  return missing ? "待核实（缺 " + missing + " 笔）" : cash(totalMoney(rows, key));
}
function application(t) {
  if (t.qty != null) return num(t.qty) + (t.type === "买入" ? " 元" : " 份");
  const ratio = t.ratio && !privateMode ? esc(t.ratio) + " · " : "";
  return ratio + (t.type === "买入" ? "金额待核对" : "份额待核对");
}
function omissions(layout) {
  const text = Object.entries(d.couponOmissions)
    .map(([reason, n]) => esc(n + " 笔" + reason))
    .join("、");
  if (!text) return "";
  const scope = "暂未计入红包和费用统计";
  if (layout === "card") {
    return (
      '<div class="couponNote">' + icon("time") +
      "<div><span>" + text + "</span><small>" + scope + "</small></div></div>"
    );
  }
  return '<div class="alert">' + text + "，" + scope + "。</div>";
}
const giftPeriods = { today: "今天", month: "本月", year: "今年", all: "近一年", pending: "待确认" };
function reviewPeriod() {
  const key = location.hash.match(/^#gift\/review\/([a-z]+)$/)?.[1];
  return Object.hasOwn(giftPeriods, key) ? key : "";
}
const page = () => {
  const key = location.hash.slice(1);
  return reviewPeriod() ? "gift" : Object.hasOwn(pages, key) ? key : "today";
};
let view = {},
  d,
  day,
  mode = "all",
  salePeriod = "today",
  tab = "all",
  sort = "date",
  search = "",
  range = 7,
  period = "month",
  pick = "",
  detail = "",
  sending = false,
  subscription,
  retryTimer,
  retryDelay = 3000,
  offline = false,
  toastTimer;
const btn = (k, label, cl = "link") =>
  '<button class="' + cl + '" data-do="' + esc(k) + '">' + label + "</button>";
const pill = (s, cl) => '<span class="pill ' + cl + '">' + esc(s) + "</span>";
const empty = (t) => '<div class="empty">' + t + "</div>";
const tabs = (k, options, active) =>
  '<div class="tabs">' +
  Object.entries(options)
    .map(([id, label]) => btn(k + ":" + id, label, active == id ? "selected" : ""))
    .join("") +
  "</div>";
const note = (t) => '<div class="note">' + icon("info") + "<span>" + t + "</span></div>";

const pageSizes = [10, 20, 50];
const listState = new Map();
function pageNumbers(current, count) {
  if (count <= 7) return Array.from({ length: count }, (_, i) => i + 1);
  if (current <= 4) return [1, 2, 3, 4, 5, null, count];
  if (current >= count - 3) return [1, null, count - 4, count - 3, count - 2, count - 1, count];
  return [1, null, current - 1, current, current + 1, null, count];
}
function pageControls(id, total, size, current, count) {
  if (total <= pageSizes[0]) return "";
  const start = (current - 1) * size + 1;
  const end = Math.min(current * size, total);
  const rangeText = start === end ? `第 ${start} 条` : `${start}–${end} 条`;
  const sizes = pageSizes
    .map((n) => `<option value="${n}"${n === size ? " selected" : ""}>${n} 条/页</option>`)
    .join("");
  const arrow = (target, label) => {
    const disabled = target < 1 || target > count ? " disabled" : "";
    return `<button data-do="page:${target}" aria-label="${label}" title="${label}"${disabled}>${icon("right")}</button>`;
  };
  const numbers = pageNumbers(current, count)
    .map((n) =>
      n === null
        ? '<span aria-hidden="true">…</span>'
        : `<button data-do="page:${n}" aria-label="第 ${n} 页"${n === current ? ' aria-current="page"' : ""}>${n}</button>`,
    )
    .join("");
  const jump = Array.from({ length: count }, (_, i) =>
    `<option value="${i + 1}"${i + 1 === current ? " selected" : ""}>${i + 1} / ${count}</option>`,
  ).join("");
  return (
    `<div class="pager" data-list="${id}" role="group" aria-label="列表分页">` +
    `<span><span class="pageRange">${rangeText}，</span>共 ${total} 条</span>` +
    `<select class="pageSize" aria-label="每页条数">${sizes}</select>` +
    (count > 1
      ? '<div class="pageActions">' +
        arrow(current - 1, "上一页") +
        `<div class="pageNumbers">${numbers}</div><select class="pageJump" aria-label="跳转页码">${jump}</select>` +
        arrow(current + 1, "下一页") +
        "</div>"
      : "") +
    "</div>"
  );
}
// Slice only the final, filtered display rows. Totals always use the original data.
function paginate(id, rows, filter) {
  if (!listState.has(id)) {
    const saved = Number(readSetting("pageSize:" + id));
    listState.set(id, { size: pageSizes.includes(saved) ? saved : pageSizes[0], current: 1 });
  }
  const state = listState.get(id);
  if (state.filter !== filter) {
    state.filter = filter;
    state.current = 1;
  }
  const count = Math.max(1, Math.ceil(rows.length / state.size));
  state.current = Math.max(1, Math.min(state.current, count));
  const start = (state.current - 1) * state.size;
  return {
    items: rows.slice(start, start + state.size),
    controls: pageControls(id, rows.length, state.size, state.current, count),
  };
}

function toast(t) {
  $("toast").textContent = t;
  $("toast").classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 2900);
}
const fundGroups = {
  债券: ["债", "blue"],
  红利: ["红", "rose"],
  芯片: ["芯", "violet"],
  黄金: ["金", "amber"],
  存单: ["存", "green"],
  其他: ["基", "gray"],
};
function fundGroup(f) {
  if (/黄金/.test(f.name)) return "黄金";
  if (/芯片/.test(f.name)) return "芯片";
  if (/红利/.test(f.name)) return "红利";
  if (/存单/.test(f.name)) return "存单";
  return /债/.test(f.name) ? "债券" : "其他";
}
function badge(f) {
  const [name, style] = fundGroups[fundGroup(f)];
  return '<i class="badge ' + style + '">' + name + "</i>";
}
function fund(f, sub) {
  return (
    '<span class="fund">' +
    badge(f) +
    '<span><b class="ellipsis" title="' +
    esc(f.name) +
    '">' +
    esc(f.name) +
    "</b><small>" +
    esc(f.code) +
    " · " +
    esc(sub) +
    "</small></span></span>"
  );
}
const card = (k, title, val, caption, ic, color, hero = false) =>
  (k ? '<button data-do="' + k + '"' : "<div") +
  ' class="card ' +
  (hero ? "hero " : "") +
  (val >= 10000 ? "large" : "") +
  '">' +
  (hero ? '<img src="/art.svg" alt="">' : "") +
  '<div class="cap flex"><span class="' +
  color +
  '">' +
  icon(ic) +
  "</span>" +
  title +
  "</div><strong>" +
  (privateMode ? "••••" : val == null ? "—" : "<em>¥</em>" + fmt(val)) +
  "</strong><small>" +
  caption +
  "</small>" +
  (k ? "</button>" : "</div>");
const progressHelp = "普通基金每天按北京时间 15:00 更新进度，零点不变。以 7 天免赎为例，最早提交日的前一天 15:00 从 5/7 变为 6/7，刷新核实可申请后才显示 7/7。持有期存单按合同期限计算。点开计划可查看实际持有天数。";
// An old result can still be shown as of its sync. A sync that was already
// inconsistent when it finished has no checked plan to fall back to.
const hasCheckedPlans = () => !d.stale || !!d.plansAsOf;
const pastCutoff = (now) => now?.slice(11, 13) >= "15";
// Both dates are Beijing calendar dates from the server. Parse date-only ISO
// strings so the browser's timezone and daylight saving time cannot shift a day.
const daysBetween = (start, end) => (Date.parse(end) - Date.parse(start)) / 86400000;
const daysBefore = (date, n) => new Date(Date.parse(date) - n * 86400000).toISOString().slice(0, 10);
// 从最早提交时间倒数还要经过几次北京时间 15:00，最后一格只在核实后点亮。
// 仅用于展示，不参与持有期、费率或份额计算。详见 ../docs/免赎时间与进度.md。
function submissionProgress(l, f, p) {
  if (!f.days || !p || p.provisional || l.provisional) return null;
  if (hasCheckedPlans() && (p.kind === "ready" || canApply(p))) return f.days;
  if (p.kind !== "wait" || !p.day) return null;
  if (f.staged) return l.age < f.days ? l.age : null;
  const distance = daysBetween(day, p.day);
  if (!Number.isFinite(distance) || (distance < 0 && !d.plansAsOf)) return null;
  const remaining = distance + (pastCutoff(d.now) ? 0 : 1);
  return Math.max(0, f.days - Math.max(1, remaining));
}
function progress(l, f, p) {
  const step = submissionProgress(l, f, p);
  const value = step == null ? '<span class="muted">—</span>'
    : '<b class="planProgress">' + step + "/" + f.days + "</b>";
  const label = '<span class="progressText">当前进度：' + value + "</span>";
  if (step == null) return label;
  const count = Math.min(10, f.days),
    filled = Math.floor(count * step / f.days);
  return (
    label +
    '<span class="prog' + (step === f.days ? " ok" : "") + '" aria-hidden="true">' +
    Array.from({ length: count }, (_, i) => '<i class="' + (i < filled ? "on" : "") + '"></i>').join("") +
    "</span>"
  );
}
function pending() {
  return d.funds
    .flatMap((f) =>
      f.pending.map((t) => ({
        ...t,
        code: f.code,
        name: f.name,
        amount: t.type === "买入" ? t.qty : t.value,
      })),
    )
    .sort((a, b) => b.date.localeCompare(a.date));
}
// These dated estimates still require confirmation in the fund app. They
// never raise the verified cap or become an executable redemption quote.
const appPlan = (f) => hasCheckedPlans() && f.plans?.find((p) => p.appEstimate);
const canApply = (p) => hasCheckedPlans() && p.kind === "check" && p.sync && p.canApply === true;
const applicationPlan = (f) => f.plans?.find(canApply);
const separateNote = (count) => count ? ' · <span class="syncCount">另 ' + count + ' 只未计入</span>' : "";
function saleCard(sales) {
  const known = sales.filter((t) => t.value != null);
  const missing = sales.length - known.length + (d.position.reviewSales?.length || 0);
  const subtotal = known.length ? totalMoney(known, "value") : null;
  return card(
    "insell", "赎回处理中",
    missing ? subtotal : d.position.sells,
    missing
      ? (known.length ? known.length + " 笔估值 · 另有 " : "") + missing + " 笔待核实"
      : d.position.sells == null ? "份额或金额待核对" : sales.length + " 笔申请 · 预计金额",
    "up", "amber",
  );
}
function stats() {
  const live = d.funds.filter((f) => f.cap > 0),
    partial = d.pendingChecks?.length || d.funds.some((f) => f.audit?.failed),
    estimates = d.funds.map(appPlan).filter(Boolean),
    separate = d.funds.filter(applicationPlan).length,
    futureDelayed = new Set(d.calendar.slice(0, 7).flatMap((x) => x.syncEvents || []).map((e) => e.code)).size,
    near = d.calendar.slice(0, 7).flatMap((x) => x.events);
  const estimateValue = totalMoney(estimates, "value");
  const t = pending(),
    buy = t.filter((t) => t.type === "买入"),
    sell = t.filter((t) => t.type === "赎回");
  return (
    '<section class="grid metrics">' +
    card(
      "ready",
      (d.stale ? "上次" : "当前") + "可免赎估值" + (partial ? "小计" : ""),
      !hasCheckedPlans() || live.some((f) => !f.nav) || estimateValue == null
        ? null : sum(live, (f) => f.freeValue) + estimateValue,
      !hasCheckedPlans() ? "同步后重新计算" : (estimates.length
        ? (live.length + estimates.length) + " 只基金 · " + estimates.length + " 只需 App 核实"
        : live.length ? live.length + (separate ? " 只已计入" : " 只基金符合条件") : "暂无已核实的免赎份额") +
        separateNote(separate),
      "check",
      "blue",
      true,
    ) +
    card(
      "calendar",
      partial ? "未来 7 天新增免赎小计" : "未来 7 天新增免赎金额",
      forecast(near),
      new Set(near.map((e) => e.code)).size +
        " 只基金 · " +
        (forecast(near) == null ? forecastText(near) : d.stale ? "上次快照" : "按参考净值") +
        separateNote(futureDelayed),
      "calendar",
      "violet",
    ) +
    card(
      "inbuy",
      "买入待确认",
      d.position.buys,
      d.position.buys == null
        ? "申请金额或状态待核对"
        : buy.length + " 笔申请 · 抵扣 " + summary(buy, "coupon"),
      "down",
      "blue",
    ) +
    saleCard(sell) +
    "</section>"
  );
}
const hd = (s, extra = "") => '<div class="sectionHd"><h2>' + s + "</h2>" + extra + "</div>";
function earlyEstimate(l, expanded = false, showDate = false) {
  const e = l.earlyEstimate;
  if (d.stale || !e) return "";
  const when = e.start ? "若 " + md(e.start) + " 15:00 后申请" : "若现在申请";
  const reward =
    '<span class="earlyReward">实际红包羊毛<strong>' +
    (privateMode ? "••••" : "￥" + fmt(e.balance)) +
    "</strong></span>";
  if (!expanded)
    return (
      '<span class="earlySummary"><span class="earlyTitle">' +
      icon("gift") +
      (showDate ? md(l.date) + " 确认 · " : "") +
      '提前赎回测算</span><span class="earlyMeta"><span>' +
      when +
      "</span><span>预计赎回费 " +
      cash(e.fee) +
      "</span></span>" +
      reward +
      "</span>"
    );
  const row = (label, value) => "<span>" + label + "</span><b>" + value + "</b>";
  return (
    '<div class="earlyDetail"><h3>提前赎回测算</h3><small>' +
    when +
    "，预计 " +
    md(e.confirm) +
    " 确认，计费 " +
    e.billing +
    " 天</small>" +
    '<div class="kv">' +
    row("满 7 天、未满 30 天费率", esc(e.rate)) +
    row("本批剩余份额对应红包", cash(e.coupon)) +
    row("预计赎回费", cash(e.fee)) +
    row("距满 30 天还差", (30 - e.billing) + " 天") +
    "</div>" +
    reward +
    "<small>" +
    (e.prior > 0 ? "按先进先出，前面还有 " + num(e.prior) + " 份须先扣减，以上只算本批。" : "") +
    (l.volume < l.initial ? "红包按剩余份额比例折算。" : "") +
    "实际红包羊毛按本批红包减去预计赎回费计算，最终费用以赎回确认为准。</small></div>"
  );
}
// Several independent purchases can be ready or fall on the same day.
const planKey = (p) => (p.day || p.kind) + (p.batch == null ? "" : "-" + p.batch);
function submissionTime(date, staged, showToday = false) {
  if (!date) return "日期待核实";
  return (showToday && date === day ? "今天" : md(date)) + (staged ? " 解锁" : " 15:00 后");
}
const planTime = (p) => submissionTime(p.day, p.staged, true);
function planQty(p) {
  return num(p.qty) + " 份" + (p.carry ? " · 含尾仓 " + num(p.carry) + " 份" : "");
}
function planValuation(f, p) {
  if (p.sync && p.kind === "check" && !hasCheckedPlans())
    return '<span class="planValue"><b>待刷新</b></span>';
  if (f.balance?.kind === "gap")
    return '<span class="planValue"><b>暂不估算</b><small>未计入合计</small></span>';
  const value = p.kind === "ready" && p.batch == null ? f.freeValue : p.value;
  const amount = p.refresh ? "待刷新" : p.kind === "small" ? "—" : value == null ? "待核实" : cash(value);
  return (
    '<span class="planValue"><b class="amount">' + amount + "</b>" +
    (p.qty == null ? "" : "<small>" + planQty(p) +
      ((p.kind === "wait" && f.appCheck) || p.appEstimate ? '<span class="appCheck">App 核实</span>' : "") + "</small>") +
    "</span>"
  );
}
function planDates(lots) {
  const dates = [...new Set(lots.map((l) => md(l.date)))];
  const when = dates.length > 2 ? dates[0] + " 至 " + dates.at(-1) : dates.join("、");
  return when + " 确认" + (lots.length > 1 ? " · 合并 " + lots.length + " 笔" : "");
}
function planTiming(f, p, latest) {
  if (p.refresh) return pill("请先刷新", "gray") + "<small>上次已达标</small>";
  if (p.progressOnly) return "<b>" + planTime(p) + "</b><small>请刷新核实</small>";
  if (canApply(p)) return pill(labels.ready, "ready") + "<small>预计赎回费率 0%</small>";
  if (p.sync && p.kind === "check")
    return pill(hasCheckedPlans() ? "请先核实" : "请先刷新", "amber") +
      "<small>" + (hasCheckedPlans() ? "在天天基金查看费用" : "数据已过期") + "</small>";
  if (p.appEstimate)
    return pill(p.afterHours ? "盘后预计免赎" : "预计免赎", "blue") +
      "<small>" + (p.afterHours ? submissionTime(latest.early, false) : md(f.trade) + " 预计受理") + "</small>";
  if (p.kind === "ready")
    return pill(f.staged ? "解锁免赎" : f.separate ? "预计可免赎" : labels.ready, "ready") +
      "<small>" + submissionTime(latest.early, f.staged) + "</small>";
  if (p.kind === "check")
    return "<b>" + (p.afterHours ? "盘后待核对" : md(latest.unlock) + " 已到期") + "</b><small>" +
      (hasCheckedPlans() ? "App 核实份额" : "刷新核对份额") + "</small>";
  if (!p.day) return pill(labels[p.kind], p.kind);
  if (f.staged)
    return "<b>" + md(p.day) + " 预计可赎</b>" +
      '<small class="unlockTag">' + icon("lock") + "到期免赎</small>";
  return "<b>" + planTime(p) + "</b>" +
    (p.confirm && !p.provisional && !latest.provisional ? "<small>预计 " + md(p.confirm) + " 确认</small>"
      : f.days ? "<small>满 " + f.days + " 天免赎</small>" : "");
}
const balanceQty = (value, field) => field === "book" ? cash(value) : num(value) + " 份";
function gapLabel(b) {
  return (b.field === "book" ? "账面" : b.field === "total" ? "总份额" : "") +
    "相差 " + balanceQty(b.difference, b.field);
}
function statusPill(f) {
  if (f.balance?.kind === "gap") return pill("待核实", "red");
  if (f.separate && f.cap) return pill("预计可免赎", "ready");
  if (applicationPlan(f)) return pill(labels.ready, "ready");
  if (f.status === "sync") {
    if (!hasCheckedPlans()) return pill("请先刷新", "gray");
    if (!f.plans.some((p) => p.kind === "check")) return pill("未到免赎时间", "wait");
  }
  return pill(f.staged && f.cap ? "解锁免赎" : labels[f.status], f.status);
}
function planRow({ f, p }) {
  if (!p.parts) {
    const latest = f.lots.at(-1);
    const gap = f.balance?.kind === "gap";
    const batches = f.staged ? planDates(f.lots) : f.lots.length + (gap ? " 个批次待核对" : " 个剩余批次");
    const pendingTypes = ["买入", "赎回", "划转"].filter((type) => f.pending?.some((t) => t.type === type));
    return (
      '<button class="row" data-do="detail:' + f.code + '">' +
      fund(f, batches + (pendingTypes.length ? " · " + pendingTypes.join("、") + "在途" : "")) +
      "<span>" + (!latest ? "批次待核对" : gap && f.lots.length > 1 ?
        "<b>分批查看</b>" : progress(latest, f, p)) + "</span><span>" +
      (latest?.unlock ? "<b>" + md(latest.unlock) + " 预计解锁</b>" : statusPill(f)) +
      "<small>" + (gap ? gapLabel(f.balance) : esc(f.reason.split("，")[0])) +
      "</small></span>" + planValuation(f, p) + icon("right") + "</button>"
    );
  }
  const lots = p.parts.map((part) => f.lots[part.lot]);
  // Parts are in FIFO order. The last included lot sets the earliest date for the whole plan.
  const latest = lots.at(-1);
  return (
    '<button class="row" data-do="detail:' + f.code + (p.progressOnly ? "" : "/" + planKey(p)) + '">' +
    fund(f, planDates(lots)) +
    "<span>" + progress(latest, f, p) + "</span><span>" +
    planTiming(f, p, latest) +
    (p.provisional || latest.provisional ? "<small>免赎日历待核实</small>" : "") +
    "</span>" + planValuation(f, p) + icon("right") +
    lots.map((l) => earlyEstimate(l, false, lots.length > 1)).join("") +
    "</button>"
  );
}
const salePeriods = { today: "今天", yesterday: "昨天", week: "近 7 天" };
function recentSales(period) {
  // The server supplies Beijing calendar dates. Compare date-only strings, independent of browser zone.
  const from = period === "week" ? daysBefore(day, 6) : period === "yesterday" ? daysBefore(day, 1) : day;
  const to = period === "yesterday" ? from : day;
  const inFlight = pending().filter((t) => t.type === "赎回").map((t) => ({ ...t, pending: true }));
  // Confirmed orders include zero-fee redemptions and funds no longer held.
  return inFlight.concat(d.coupons.filter((t) => !t.buy && !t.pending))
    .filter((t) => {
      const applied = t.at?.slice(0, 10);
      return applied >= from && applied <= to;
    })
    .sort((a, b) => b.at.localeCompare(a.at));
}
function saleTable(rows) {
  const { items, controls } = paginate("sales", rows, day + salePeriod);
  const toolbar = '<div class="saleBar between">' + tabs("sales", salePeriods, salePeriod) +
    (rows.length ? '<span>合计 ' + rows.length + ' 笔<strong class="amount">' + summary(rows, "amount") + "</strong></span>" : "") +
    "</div>";
  if (!rows.length) return toolbar + empty(salePeriods[salePeriod] + "暂无赎回申请");
  const groups = Object.keys(fundGroups).map((group) => {
    const sales = rows.filter((t) => fundGroup(t) === group);
    if (!sales.length) return "";
    return '<div><dt><i class="' + fundGroups[group][1] + '"></i>' + group + " · " + sales.length +
      ' 笔</dt><dd class="amount">' + summary(sales, "amount") + "</dd></div>";
  });
  const lines = items.map((t) => {
    const time = md(t.at.slice(0, 10)) + " " + t.at.slice(11, 19);
    const caption = t.pending ? "待确认 · 估值" : md(t.date) + " 已确认";
    return "<tr><td>" + fund(t, fundGroup(t)) + "</td><td>" + esc(time) +
      '</td><td><b class="amount">' + (t.amount == null ? "待核实" : cash(t.amount)) +
      "</b><small>" + esc(caption) + "</small></td></tr>";
  });
  return toolbar + '<dl class="saleTotals">' + groups.join("") + '</dl><div class="pageList">' +
    '<table class="saleTable"><thead class="labels"><tr><th>基金名称</th><th>申请时间</th><th>赎回金额</th></tr></thead><tbody>' +
    lines.join("") + "</tbody></table>" + controls + "</div>" +
    note("按申请时间统计，分类依据基金名称。待确认金额按参考净值估算，确认后采用平台确认金额。");
}
function lotRows() {
  const sales = mode === "recent" ? recentSales(salePeriod) : null;
  const total = sales?.length ?? d.coupons.filter((t) => !t.buy && t.at?.startsWith(day)).length;
  const count = total ? '<span class="saleCount">' + total + "</span>" : "";
  return '<section class="panel schedule">' +
    hd("免赎时间表", tabs("mode", {
      all: "全部计划", ready: "可免赎", wait: "等待中", check: "需核对", recent: "近期赎回" + count,
    }, mode)) +
    (sales ? saleTable(sales) : planTable()) +
    "</section>";
}
function planTable() {
  const rank = { ready: 0, wait: 1, small: 2, check: 3 };
  const planRank = (p) => p.appEstimate ? 0 : canApply(p) ? 0.5 : rank[p.kind];
  const rows = d.funds.flatMap((f) => {
    if (!f.lots.length && f.balance?.kind !== "gap" && !f.audit?.warnings.length) return [];
    if (!hasCheckedPlans() && f.waitingProgress?.length) {
      if (mode === "ready") return [];
      return f.waitingProgress.map(({ day, lots }) => ({
        f, p: { kind: "wait", day, parts: lots.map(lot => ({ lot })), progressOnly: true },
      }));
    }
    // Keep any unresolved balance separate from the verified plan rows.
    const plans = f.issues.length && !f.plans.some((p) => p.kind === "check")
      ? [...f.plans, { kind: "check" }] : f.plans;
    return plans
      .filter((p) => mode === "all" || (mode === "ready" && p.appEstimate) ||
        mode === (canApply(p) ? "ready" : p.kind === "small" ? "wait" : p.kind))
      .map((p) => ({ f, p }));
  });
  rows.sort(
    (a, b) =>
      planRank(a.p) - planRank(b.p) ||
      (a.p.day || "").localeCompare(b.p.day || "") ||
      Number(!!b.p.staged) - Number(!!a.p.staged) ||
      (b.p.value ?? b.f.freeValue ?? 0) - (a.p.value ?? a.f.freeValue ?? 0),
  );
  const { items, controls } = paginate("lots", rows, mode);
  return (
    (rows.length
      ? '<div class="pageList"><div class="row labels"><span>基金 / 确认日期</span>' +
        '<span class="planHint" tabindex="0" aria-describedby="planProgressTip">免赎进度' + icon("info") +
        '<span role="tooltip" id="planProgressTip"><strong>进度按最早可提交时间倒推。</strong>' + progressHelp + '</span></span>' +
        '<span class="planHint" tabindex="0" aria-describedby="planSubmitTip">最早提交时间' + icon("info") +
        '<span role="tooltip" id="planSubmitTip"><strong>预计最早能免赎回费的申请时间。</strong>普通基金按预计赎回确认日推算，15:00 后提交按下一交易日受理。持有期存单按合同推算开放日，具体以天天基金为准。</span></span>' +
        '<span class="planHint planValueHead" tabindex="0" aria-describedby="planValueTip">赎回估值' + icon("info") +
        '<span role="tooltip" id="planValueTip">按本次计划赎回份额和参考净值估算，实际金额以赎回确认为准。</span></span><span></span></div>' +
        items.map(planRow).join("") + controls + "</div>"
      : empty(
          mode === "ready"
            ? !hasCheckedPlans() ? "请先刷新数据，查看当前可免赎份额"
              : (d.stale ? "上次同步时" : "当前") + "没有已核实的可免赎份额"
            : "此分类暂无计划",
        )) +
    note("每行按新增份额和参考净值估算，已扣除在途赎回。" +
      (rows.some(({ f }) => f.separate) ? "分批列出的份额请逐笔核对卖出手续费。" : "尾仓并入下一次满足起赎条件的计划。") +
      (rows.some(({ p }) => p.sync) ? "单列估值未计入顶部合计，费用以天天基金确认页为准。" : "点击可查看每笔份额。"))
  );
}
function dayTiming(events) {
  const funds = new Map(events.map((e) => [e.code || e, e]));
  const count = funds.size, unlocks = [...funds.values()].filter((e) => e.staged).length;
  const mixed = unlocks > 0 && unlocks < count;
  const time = unlocks ? "预计解锁" : "15:00 后";
  return {
    title: count + " 只 · " + (mixed ? "含 " + unlocks + " 只解锁" : time),
    when: mixed ? count + " 只基金" : time,
    detail: mixed ? unlocks + " 只解锁 · " + (count - unlocks) + " 只 15:00 后" : count + " 只基金新增达标",
  };
}
function weekSide() {
  const days = d.calendar.slice(0, 7);
  return (
    '<section class="panel">' +
    hd("未来 7 天", btn("calendar", "查看日历" + icon("right"))) +
    '<div class="week">' +
    days
      .map(
        (x) =>
          '<div class="' +
          (x.day === day ? "today" : !x.open ? "closed" : "") +
          '">' +
          (x.day === day ? "今" : "周" + dow(x.day)) +
          "<b>" +
          Number(x.day.slice(-2)) +
          '</b><i class="' +
          (x.events.length || x.syncEvents?.length ? "tag" : "") +
          '"></i></div>',
      )
      .join("") +
    "</div>" +
    '<div class="events">' +
    (days.some((x) => x.events.length || x.syncEvents?.length)
      ? days
          .filter((x) => x.events.length || x.syncEvents?.length)
          .map((x) => {
            const timing = dayTiming(x.events);
            const syncCount = x.syncEvents?.length;
            return (
              '<div class="event"><i></i><span><b>' +
              longDate(x.day) +
              " · " + timing.when +
              "</b><small>" +
              (x.events.length ? timing.detail + separateNote(syncCount) : syncCount + " 只单列估值") +
              '</small></span><span class="amount">' +
              (x.events.length ? forecastText(x.events) : "见日历") +
              "</span></div>"
            );
          })
          .join("")
      : empty("暂未发现新增批次")) +
    "</div></section>"
  );
}
function mini(t) {
  return (
    '<button class="mini" data-do="detail:' +
    t.code +
    '">' +
    pill(t.type, t.type === "买入" ? "blue" : t.type === "划转" ? "gray" : "amber") +
    '<span><b class="ellipsis">' +
    esc(t.name) +
    "</b><small>" +
    md(t.date) +
    " · " +
    application(t) +
    "</small></span>" +
    icon("right") +
    "</button>"
  );
}
function auditLink() {
  if (!d.audit?.funds) return "";
  const count = d.audit.flagged.length;
  const label = count ? count + " 只需核对" : d.stale ? "上次记录" : d.audit.lots + " 笔已核对";
  return btn("detail:audit", icon(count ? "info" : d.stale ? "time" : "check") +
    "免赎对账 · " + label + icon("right"), "auditLink" + (count ? " flagged" : d.stale ? " old" : ""));
}
function auditBanner() {
  if (!d.audit?.flagged.length) return "";
  const flagged = d.funds.filter((f) => f.audit?.warnings.length);
  return '<section class="alert auditAlert" role="status"><div class="between"><b>免赎计划有 ' +
    flagged.length + " 只基金需核对</b>" + btn("detail:audit", "查看对账明细") + "</div>" +
    flagged.slice(0, 3).map((f) => '<div>' +
      btn("detail:" + f.code, esc(f.name) + " " + esc(f.code)) + " · " +
      esc(f.audit.warnings[0]) + (f.audit.failed ? "，已暂停该基金的免赎估算" : "") + "</div>").join("") +
    (flagged.length > 3 ? "<div>另有 " + (flagged.length - 3) + " 只见对账明细</div>" : "") +
    "</section>";
}
const auditLabels = {ready:"可免赎", wait:"等待中", small:"不足起赎", check:"待核实"};
function auditList() {
  if (!d.audit) return empty("等待同步后核对免赎计划");
  const rows = d.funds.filter((f) => f.audit)
    .sort((a, b) => Number(!!b.audit.warnings.length) - Number(!!a.audit.warnings.length));
  return '<h2 id="dtitle">免赎对账</h2><p class="muted">' +
    (d.stale ? "上次记录 · " : "") + d.audit.funds + " 只基金 · " + d.audit.lots +
    " 笔剩余买入 · " + (d.audit.flagged.length ? d.audit.flagged.length + " 只需核对" :
      d.stale ? "上次同步时的核对结果" : "未发现漏排或重复") + "</p>" +
    "<p>逐笔核对剩余份额。已扣在途赎回，未确认的买入暂不计入。点击基金查看份额明细。</p>" +
    rows.map((f) => {
      const a = f.audit;
      const summary = Object.entries(auditLabels).filter(([k]) => a[k] > 0)
        .map(([k, label]) => label + " " + num(a[k]) + " 份").join(" · ");
      return '<button class="calrow auditRow" data-do="detail:' + esc(f.code) + '">' +
        fund(f, f.lots.length + " 笔 · " +
          (a.remaining == null ? "剩余份额待核实" : "剩余 " + num(a.remaining) + " 份")) +
        (summary ? '<span class="transfer">' + summary + "</span>" : "") +
        (a.warnings.length ? '<span class="transfer auditWarning">' + esc(a.warnings.join(" · ")) + "</span>" : "") +
        "</button>";
    }).join("");
}
function auditDetails(f) {
  const a = f.audit;
  if (!a) return "";
  const gaps = a.gaps.map(({lot, difference}) => "<small>第 " + (lot + 1) + " 笔 · " +
    md(f.lots[lot].date) + " 确认 · " + (difference > 0 ? "漏排 " : "重复计入 ") +
    num(Math.abs(difference)) + " 份</small>").join("");
  return '<section class="reconcile"><h3>免赎份额对账</h3>' +
    (a.remaining == null ? "<small>未找到剩余买入批次，份额待核实。</small>" :
      '<div class="kv"><span>批次剩余合计</span><b>' + num(a.remaining) + " 份</b>" +
      Object.entries(auditLabels).map(([k, label]) =>
        "<span>" + label + "</span><b>" + num(a[k]) + " 份</b>").join("") + "</div>") +
    (a.failed ? "<small>发现排期差异，已暂停该基金的免赎估算，剩余份额暂列待核实。</small>" : "") +
    gaps +
    (a.check && !a.failed ? "<small>待核实含需刷新、需在 App 确认或交易列表仍待同步的份额。</small>" : "") +
    "</section>";
}
function home() {
  const w = pending().filter((t) => t.type !== "划转");
  const month = discountInfo(giftRows("month"));
  return (
    auditBanner() + stats() +
    '<div class="columns grid">' +
    lotRows() +
    '<div class="grid side">' +
    weekSide() +
    '<section class="panel">' +
    hd('在途买卖 <span class="chip">' + w.length + "</span>", btn("pending", "查看全部" + icon("right"))) +
    (w.length ? w.slice(0, 4).map(mini).join("") : empty("暂无在途买卖")) +
    "</section>" +
    '<section class="panel">' +
    hd("本月红包", btn("gift", "查看明细" + icon("right"))) +
    '<div class="redsum">' +
    cash(month.total) +
    "<small>已确认抵扣</small>" +
    reviewLink("month", month.missing.length) +
    omissions("card") +
    "</div></section></div></div>"
  );
}
function holdings() {
  const p = d.position;
  return (
    '<section class="grid metrics">' +
    card(
      "",
      "剩余持仓估值",
      p.remaining,
      p.remaining == null ? "账面与批次待核对" : "剩余仓位 " + ratio(d.allocation?.remaining),
      "wallet",
      "blue",
      true,
    ) +
    card(
      "",
      "买入确认后预计",
      p.projected,
      p.projected == null ? "待核对后估算" : "预计仓位 " + ratio(d.allocation?.projected),
      "funds",
      "violet",
    ) +
    card(
      "inbuy",
      "买入待确认",
      p.buys,
      p.buys == null ? "申请金额或状态待核对" : "按申购申请金额",
      "down",
      "blue",
    ) +
    saleCard(pending().filter((t) => t.type === "赎回")) +
    "</section>" +
    '<section class="panel"><div class="sectionHd">' +
    tabs(
      "tab",
      { all: (d.pendingChecks?.length ? "已更新 " : "全部 ") + d.funds.length,
        ready: "可免赎", pending: "有在途", review: "需核对" },
      tab,
    ) +
    '<div class="flex"><label class="search">' +
    icon("search") +
    '<input id="search" placeholder="基金名称或代码" aria-label="搜索基金" value="' +
    esc(search) +
    '"></label><select id="sort" aria-label="排序"><option value="date">最早免赎优先</option><option value="value" ' +
    (sort === "value" ? "selected" : "") +
    ">账面金额从高到低</option></select></div></div>" +
    '<div class="giftintro"><span>账户总资产 <b>' +
    (d.allocation ? cash(d.allocation.total) : "待核实") +
    "</b></span><span>普通基金账面 <b>" +
    (p.book == null ? "待核实" : cash(p.book)) +
    "</b></span><span>" +
    (d.pendingChecks?.length
      ? "有赎回待核对，暂不计算全账户仓位。"
      : d.funds.some((f) => f.unmatched)
      ? "仅统计平台已列出的持仓。尚未匹配持仓的申请单列，仓位估算暂停至核对完成。"
      : "剩余持仓按各基金保留份额和参考净值估算，含锁定份额，分项取整可能有分差。") +
    "</span></div>" +
    '<div id="holdrows">' +
    holdrows() +
    "</div>" +
    note(
      "两项仓位均除以本次平台账户总资产（不含积存金）。剩余仓位已扣申请赎回，不含待确认买入。预计仓位假设全部买入成功。极速赎回垫资可能影响账面总资产，比例仅供参考。",
    ) +
    "</section>"
  );
}
function holdrows() {
  let fs = d.funds.filter(
    (f) =>
      (f.code + f.name).toLowerCase().includes(search.toLowerCase().trim()) &&
      (tab === "all" ||
        (tab === "ready" && (appPlan(f) || applicationPlan(f))) ||
        (tab === "pending" ? f.pending.length : tab === "review"
          ? f.issues.length || f.audit?.warnings.length || f.plans?.some((p) => p.sync && p.kind === "check" && !canApply(p))
          : f.status === tab)),
  );
  fs.sort((a, b) =>
    sort === "value"
      ? b.book - a.book
      : Number(b.cap > 0 || !!appPlan(b) || !!applicationPlan(b)) -
        Number(a.cap > 0 || !!appPlan(a) || !!applicationPlan(a)) ||
        (a.next || "9999").localeCompare(b.next || "9999"),
  );
  const { items, controls } = paginate("funds", fs, JSON.stringify([tab, search, sort]));
  if (!fs.length) return empty("没有匹配的基金");
  return (
    '<div class="pageList">' +
    '<div class="item labels"><span>基金名称</span><span>账面金额</span><span>可用份额</span><span>预计免赎上限</span><span>状态</span><span></span></div>' +
    items
      .map(
        (f) =>
          '<button class="item" data-do="detail:' +
          f.code +
          '">' +
          fund(f, f.unmatched ? "在途申请尚未匹配持仓" : f.lots.length + " 个剩余批次") +
          "<span><b>" +
          cash(f.book) +
          "</b><small>" +
          (f.status === "sync" ? "按平台可用份额核算" : f.pending.length ? f.pending.length + " 笔在途" : "无在途") +
          "</small></span>" +
          "<span>" +
          (f.staged && !f.cap ? (f.appCheck ? "App 核实" : "—") : num(f.available)) +
          (f.staged && !f.cap ? "" : "<small>份</small>") + '</span><span class="' +
          (f.cap ? "good" : "") +
          '"><b>' +
          (applicationPlan(f) ? num(applicationPlan(f).qty) + " 份" :
            appPlan(f) ? "预计 " + num(appPlan(f).qty) + " 份" :
            !hasCheckedPlans() || f.issues.length || f.status === "sync" ? "—" : num(f.cap) + " 份") +
          "</b><small>" +
          (f.balance?.kind === "gap" ? gapLabel(f.balance) :
            applicationPlan(f) ? "预计赎回费率 0%" : appPlan(f) ? cash(appPlan(f).value) : f.cap ? cash(f.freeValue) : f.staged && f.next ? md(f.next) + " 预计解锁" :
            f.next && !f.issues.length ? "最早 " + md(f.next) + " 下午" : "") +
          "</small></span><span>" +
          (appPlan(f) ? pill("预计免赎", "blue") : statusPill(f)) +
          "</span>" +
          icon("right") +
          "</button>",
      )
      .join("") +
    controls +
    "</div>"
  );
}
function calendar() {
  const dates = d.calendar.slice(0, range),
    x = dates.find((t) => t.day === (pick || day)) || dates[0];
  return (
    '<div class="grid cal"><section class="panel">' +
    hd("新增免赎时间", tabs("range", { 7: "7 天", 30: "30 天" }, range)) +
    '<div class="month">' +
    dates
      .map(
        (t) =>
          '<button data-do="date:' +
          t.day +
          '" class="day ' +
          (t.day === x.day ? "chosen " : "") +
          (!t.open ? "closed" : "") +
          '"><span>' +
          md(t.day) +
          " · " +
          (t.day === day ? "今天" : "周" + dow(t.day)) +
          "</span><b>" +
          (t.events.length ? forecastText(t.events) : t.syncEvents?.length ? "单列估值" :
            !t.known ? "待公告" : !t.open ? "休市" : "—") +
          "</b><small>" +
          (t.events.length ? dayTiming(t.events).title : "") +
          (t.syncEvents?.length ? '<span class="syncCalendar">' + t.syncEvents.length + " 只单列</span>" : "") +
          "</small></button>",
      )
      .join("") +
    "</div>" +
    note(
      "普通基金按最早可提交日统计，持有期存单按预计解锁日统计。已可免赎的份额不重复计算。",
    ) +
    '</section><section class="panel">' +
    hd(longDate(x.day) + " 周" + dow(x.day)) +
    (x.events.length || x.syncEvents?.length
      ? x.events.concat(x.syncEvents || [])
          .map(
            (e) =>
              '<button class="calrow" data-do="detail:' +
              e.code + "/" + planKey(e) +
              '">' +
              fund(e, planQty(e)) +
              '<span class="between"><b>' +
              (e.value == null ? "金额待核实" : cash(e.value)) +
              "</b><small>" +
              (e.provisional ? "日历待核实" : e.sync ? "15:00 后 · 单列估值"
                : (e.staged ? "到期免赎" : "15:00 后提交") + " · " + md(e.trade) + " 受理") +
              "</small></span>" +
              (e.staged ? '<small class="transfer">预计当日解锁，开放份额以天天基金 App 为准</small>' : "") +
              (e.confirm ? '<small class="transfer">预计确认 ' + md(e.confirm) + "</small>" : "") +
              (e.sync ? '<small class="transfer">未计入当日合计，点击查看份额明细。</small>' :
                '<small class="transfer">预计到账 · ' +
                (d.stale ? "待刷新" : arrivalText(e.arrival) || "待核实") + "</small>") +
              "</button>",
          )
          .join("")
      : empty(
          !x.known ? "该年度休市日历待公告" : x.open ? "这一天没有新增免赎份额" : "休市日，持有天数仍然累计",
        )) +
    note(
      "未来到账日期按当前确认至到账的交易日间隔估算，极速到账需当时核实。再次申购以资金实际可用为准。已申请的赎回请查看「赎回处理中」。",
    ) +
    "</section></div>"
  );
}
function giftRows(key) {
  if (key === "pending") return d.coupons.filter((t) => t.pending && t.buy);
  const prefix = { today: day, month: day.slice(0, 7), year: day.slice(0, 4), all: "" }[key];
  return d.coupons.filter((t) => !t.pending && t.date.startsWith(prefix));
}
function discountInfo(rows) {
  const buys = rows.filter((t) => t.buy);
  const known = buys.filter((t) => t.discount != null);
  const missing = buys.filter((t) => t.discount == null);
  return {
    total: buys.length && !known.length ? null : totalMoney(known, "discount"),
    count: known.filter((t) => t.discount > 0).length,
    missing,
  };
}
function reviewLink(key, count) {
  if (!count) return "";
  const label = count + " 笔待核实";
  return (
    '<a class="link reviewLink" href="#gift/review/' +
    key +
    '" aria-label="' +
    giftPeriods[key] +
    "红包抵扣，" +
    label +
    '">' +
    label +
    icon("right") +
    "</a>"
  );
}
function giftCard(key, title, color) {
  const info = discountInfo(giftRows(key));
  const pending = key === "pending";
  const caption = pending ? "暂不计入已确认金额" : info.count + " 笔红包抵扣";
  return card(
    "",
    btn("period:" + key, title, "periodButton"),
    info.total,
    "<span>" + caption + "</span>" + reviewLink(key, info.missing.length),
    pending ? "time" : "gift",
    color,
  );
}
function giftReview(key) {
  const rows = discountInfo(giftRows(key)).missing;
  const { items, controls } = paginate("review", rows, key);
  const pending = key === "pending";
  const field = (name, value) => "<div><dt>" + name + "</dt><dd>" + value + "</dd></div>";
  return (
    '<section class="panel">' +
    hd(
      giftPeriods[key] + " · " + rows.length + " 笔待核实",
      btn("gift:" + key, icon("right") + "返回红包收益", "link back"),
    ) +
    (rows.length
      ? note("平台未返回红包抵扣金额，以下记录暂未计入合计。") +
        '<div class="pageList"><ul class="reviewList">' +
        items
          .map(
            (t) =>
              "<li>" +
              fund(t, pending ? "买入待确认" : "买入已确认") +
              "<dl>" +
              field(
                "申请时间",
                esc(t.at ? t.at.slice(0, 16).replace("T", " ") : pending ? t.date : "未返回"),
              ) +
              field("确认日期", pending ? "待确认" : esc(t.date)) +
              field(pending ? "申请金额" : "确认金额", reported(t.amount)) +
              field("申购实付", reported(t.paid)) +
              field("红包抵扣", "未返回") +
              "</dl></li>",
          )
          .join("") +
        "</ul>" +
        controls +
        "</div>"
      : empty("这段时间没有待核实的红包抵扣")) +
    "</section>"
  );
}
function gifts() {
  const list = giftRows(period);
  const info = discountInfo(list);
  const buys = list.filter((t) => t.buy);
  const visible = list.filter((t) => t.buy || t.fee !== 0);
  const { items, controls } = paginate("gifts", visible, period);
  return (
    omissions() +
    '<div class="grid metrics">' +
    giftCard("today", "今日已抵扣", "rose") +
    giftCard("month", "本月已抵扣", "amber") +
    giftCard("year", "今年已抵扣", "blue") +
    giftCard("pending", "待确认红包", "violet") +
    "</div>" +
    '<section class="panel">' +
    hd("红包与手续费明细", tabs("period", giftPeriods, period)) +
    '<div class="giftintro"><span>红包抵扣 <b class="danger">' +
    cash(info.total) +
    "</b>" +
    reviewLink(period, info.missing.length) +
    "</span><span>申购及赎回费 <b>" +
    (period === "pending" ? "待确认" : summary(list, "fee")) +
    "</b></span><span>申购实付 <b>" +
    summary(buys, "paid") +
    "</b></span></div>" +
    '<div class="pageList"><table class="ledger"><thead><tr><th>' +
    (period === "pending" ? "申请时间" : "确认日期") +
    "</th><th>基金</th><th>业务</th><th>" +
    (period === "pending" ? "申请金额" : "确认金额") +
    "</th><th>红包抵扣</th><th>申购实付</th><th>手续费</th></tr></thead><tbody>" +
    items
      .map(
        (t) =>
          "<tr><td>" +
          esc(t.pending && t.at ? t.at.slice(0, 16).replace("T", " ") : t.date) +
          (!t.pending && t.at && (t.paid == null || t.discount == null) && t.buy
            ? '<small class="transfer">已确认 · ' + esc(t.at.slice(0, 16).replace("T", " ")) + " 申请</small>"
            : "") +
          "</td><td>" +
          esc(t.name) +
          " <small>" +
          esc(t.code) +
          "</small></td><td>" +
          (t.buy ? "买入" : "赎回") +
          "</td><td>" +
          reported(t.amount) +
          "</td>" +
          (t.buy
            ? '<td class="danger">' + reported(t.discount) + "</td><td>" + reported(t.paid) + "</td>"
            : '<td class="muted">不适用</td><td class="muted">不适用</td>') +
          "<td>" +
          (t.pending ? "待确认" : reported(t.fee)) +
          "</td></tr>",
      )
      .join("") +
    "</tbody></table>" +
    controls +
    "</div>" +
    (visible.length ? "" : empty("这段时间没有买入或收费记录")) +
    note(
      "红包抵扣和申购实付只统计买入。已确认交易按确认日统计，待确认买入按申请日列示。抵扣金额未返回的记录不计入抵扣合计，点击待核实笔数可查看明细。赎回只列出有手续费或费用待核实的记录。",
    ) +
    "</section>"
  );
}
// 等待中的计划用 p.confirm，此刻申请用 f.confirm。区间包含申购确认日，排除赎回确认日。
// 两个周末为什么只算一个，见 ../docs/免赎时间与进度.md。
function planBilling(f, p, latest) {
  if (f.staged || p.provisional || latest.provisional) return "";
  const schedule = p.kind === "wait" ? p :
    (hasCheckedPlans() && (p.kind === "ready" || canApply(p))) ? f : null;
  if (!schedule?.trade || !schedule.confirm) return "";
  const days = daysBetween(latest.date, schedule.confirm);
  if (!(days > 0)) return "";
  return '<div class="between"><span>预计受理 / 确认</span><b>' +
    md(schedule.trade) + " / " + md(schedule.confirm) + "</b></div>" +
    '<div class="between"><span>' + (p.parts.length > 1 ? "最晚一笔" : "预计") + "计费区间</span><b>" +
    md(latest.date) + " 至 " + md(daysBefore(schedule.confirm, 1)) + " · " + days + " 天</b></div>" +
    "<small>从申购确认日算到赎回确认日前一天。仅计入这段时间内的周末和节假日。</small>";
}
function planSummary(f, p) {
  if (p.sync && p.kind === "check" && !hasCheckedPlans()) return "";
  const latest = f.lots[p.parts.at(-1).lot];
  const title = p.refresh ? "上次已达标 · 请先刷新" :
    canApply(p) ? labels.ready + " · 预计赎回费率 0%" :
    p.sync && p.kind === "check" ? "请先在天天基金核实" :
    p.appEstimate ? "预计免赎 · App 核实" : p.day ? planTime(p) + " · 预计新增" :
    p.kind === "ready" ? (f.separate ? "本笔预计可免赎" : "本次免赎") : p.kind === "check" ?
      (p.afterHours ? "盘后" : "已到期") + " · 份额待核对" : "单独不足起赎";
  const parts = p.parts.map((part) => {
    const lot = f.lots[part.lot];
    const carry = (p.day && lot.early < p.day) ||
      (p.parts.length > 1 && part.lot === p.parts[0].lot && part.qty < Number(f.min));
    return '<div class="between"><span>' + md(lot.date) + " 确认" +
      (carry ? " · 尾仓" : "") + " · 持有第 " + lot.age + " 天</span><b>" + num(part.qty) + " 份</b></div>";
  });
  return (
    '<section class="planSummary"><div class="between"><b>' + title + "</b><strong>" +
    num(p.qty) + " 份</strong></div>" + parts.join("") +
    planBilling(f, p, latest) +
    (canApply(p) ? "<small>最早 " + submissionTime(latest.early, false) +
      "，以天天基金确认页显示的费用为准。</small>" : "") +
    (p.sync && p.value != null ? "<small>单列估值 " + cash(p.value) + " · 未计入合计</small>" : "") +
    (p.provisional || d.stale
      ? "<small>" + (p.provisional ? "免赎日历待核实" : "按上次记录估算，提交前请刷新核对") + "</small>"
      : "") +
    "</section>"
  );
}
function balanceDetails(f) {
  const b = f.balance;
  if (!b) return "";
  const field = (label, value) => "<span>" + label + "</span><b>" + value + "</b>";
  if (b.kind === "gap") {
    const label = { available: "平台可用份额", total: "平台总份额", book: "平台账面金额" }[b.field];
    return '<section class="reconcile"><h3>待核实 · ' + gapLabel(b) + '</h3><div class="kv">' +
      field(b.field === "book" ? "按批次估算" : "按流水核算", balanceQty(b.expected, b.field)) +
      field(label, balanceQty(b.actual, b.field)) +
      "</div><small>差额尚未核清，已暂停这只基金的免赎估算和日历提醒。</small></section>";
  }
  const delayed = b.kind === "sync";
  return '<section class="reconcile"><h3>' + (delayed ? "赎回详情已确认 · 列表待同步" : "已扣在途赎回") +
    '</h3><div class="kv">' +
    (delayed ? field(md(b.applied) + " 赎回申请", "列表仍显示在途") : "") +
    field("扣除前批次合计", num(b.total) + " 份") +
    field(delayed ? md(b.confirmed) + " 详情确认赎回" : "在途已预留", num(b.deducted) + " 份") +
    field("剩余批次合计", num(b.remaining) + " 份") +
    field("平台可用份额", num(f.available) + " 份") +
    "</div><small>" + (delayed ? "按详情中的确认份额估算。列表更新前，暂不计入免赎合计。"
      : "平台总份额已扣除在途赎回，这笔份额只扣一次。") + "</small></section>";
}
function details(f, selected) {
  if (f.unmatched)
    return (
      '<h2 id="dtitle">' +
      esc(f.name) +
      '</h2><p class="muted">' +
      esc(f.code) +
      '</p><div class="alert">' +
      esc(f.reason) +
      "。暂不估算持仓和免赎份额。</div>" +
      applications(f)
    );
  const extraIssues = f.issues.filter((s) => s !== f.reason);
  const estimate = appPlan(f);
  const delayed = applicationPlan(f);
  if (selected?.sync && selected.kind === "check" && !hasCheckedPlans()) selected = null;
  const afterHoursLot = estimate?.afterHours && f.lots.find((l) => l.afterHours);
  const feeRule = f.staged
    ? "最短持有 " + f.days + " 天。" +
      (f.unlockOffset == null ? "最早开放日待核对。" :
        (f.unlockOffset === f.days - 1 ? "确认日算第 1 天，第 " + f.days + " 天" :
          "确认日后的第 " + f.unlockOffset + " 天") + "起开放赎回，遇休市顺延。") +
      (estimate?.afterHours ? "盘后申请若获接受，按下一交易日处理。" : "") +
      (f.zeroFee ? "解锁后赎回费率为 0.00%。" : "到期费率待核实。")
    : f.days
      ? "持有满 " + f.days + " 天起，赎回费率为 0%"
      : "请核实产品费率和开放规则";
  const included = new Map(selected?.parts.map((part) => [part.lot, part.qty]));
  const partLabel = selected?.day
    ? md(selected.day) + " 计划"
    : selected?.kind === "small" ? (f.separate ? "单独不足起赎" : "待合并") : "本次计划";
  const dates = f.lots
    .map(
      (l, i) =>
        '<article class="batch' + (included.has(i) ? " selectedBatch" : "") + '"><div class="between"><h3>' +
        md(l.date) +
        " 确认 · " +
        num(l.volume) +
        " 份</h3>" +
        pill("第 " + l.age + " 天", l.portion ? "green" : "amber") +
        "</div>" +
        (included.has(i)
          ? '<div class="planPart">' + partLabel + " · " + num(included.get(i)) + " 份</div>"
          : "") +
        '<div class="kv"><span>原始买入份额</span><b>' +
        num(l.initial) +
        " 份</b><span>该笔申购红包</span><b>" +
        reported(l.coupon) +
        "</b>" +
        (f.staged
          ? "<span>预计解锁日</span><b>" + (l.unlock ? md(l.unlock) : "待核对") +
            "</b><span>解锁后赎回费率</span><b>" + (f.zeroFee ? "0.00%" : "待核实") +
            "</b><span>本批参考估值</span><b>" + cash(l.value) + "</b>"
          : l.safe
          ? "<span>本批最早提交（仅按费率）</span><b>" +
            submissionTime(l.early, f.staged) +
            "</b><span>本批稳妥提交</span><b>" +
            md(l.safe) +
            ' 15:00 前</b><span>' + (d.stale ? "同步时" : "此刻") + '申请的预计计费期</span><b class="' +
            (l.portion ? "good" : "orange") +
            '">' +
            l.billing +
            ' 个自然日</b><span>预计赎回费率</span><b class="' +
            (l.portion ? "good" : "danger") +
            '">' +
            (hasCheckedPlans() ? esc(l.estimatedRate || "待核实") : "待刷新") +
            "</b>"
          : "") +
        "</div>" +
        (l.provisional ? "<small>跨年日历未发布，仅为工作日估算。</small>" : "") +
        earlyEstimate(l, true) +
        "</article>",
    )
    .join("");
  return (
    '<h2 id="dtitle">' +
    esc(f.name) +
    '</h2><p class="muted">' +
    f.code +
    " · " +
    esc(f.category) +
    " · 参考净值 " +
    (f.nav || "—") +
    "（" +
    md(f.navDate) +
    "）</p>" +
    (d.stale && d.plansAsOf ? note("以下为 " + longDate(d.plansAsOf) + " " +
      d.plansAsOf.slice(11, 16) + " 的同步结果，提交前请刷新核对。") : "") +
    (selected ? planSummary(f, selected) : "") +
    (selected?.sync ? "" : '<section class="hero card"><div class="between"><b>' +
    (f.staged && f.status === "locked" && f.next ? "下一次到期免赎" :
      (f.separate ? "全基金" : "") + (d.stale ? "上次" : "当前") + "预计可免赎" +
      (f.separate ? "合计" : "份额")) + "</b>" +
    (estimate ? pill("App 核实", "blue") : statusPill(f)) +
    "</div><strong>" +
    (delayed ? num(delayed.qty) + " 份" : estimate ? num(estimate.qty) + " 份" :
      f.staged && f.status === "locked" && f.next ? md(f.next) + " 预计解锁" :
      !hasCheckedPlans() ? "待刷新" : f.balance?.kind === "gap" ? gapLabel(f.balance) :
      f.issues.length || (f.status === "sync" && f.plans.some((p) => p.kind === "check")) ?
        "待核实" : num(f.cap) + " 份") +
    "</strong><small>" +
    esc(estimate?.afterHours ? "盘后提交，预计 " + md(f.trade) + " 受理，" + md(f.confirm) + " 确认" :
      privateMode && f.status === "small" ? "达标部分不足最低份额" : f.reason) +
    "</small></section>") +
    balanceDetails(f) +
    auditDetails(f) +
    (f.separate && f.plans.length
      ? note("按买入确认日逐笔估算，已按先进先出扣除赎回。请在天天基金选中对应份额，核对预估手续费和最低保留份额。") : "") +
    (extraIssues.length ? '<div class="alert">' + esc(extraIssues.join(" · ")) + "</div>" : "") +
    '<p class="muted">' +
    (d.stale ? "上次查询的规则 · " : "") +
    feeRule +
    "</p>" +
    '<div class="kv"><span>账面金额</span><b>' +
    cash(f.book) +
    "</b><span>" + (f.staged ? "平台返回的可赎分期" : "平台可用份额") + "</span><b>" +
    (f.available == null ? "未返回" : num(f.available) + " 份") +
    "</b><span>" + (afterHoursLot ? "合同开放日" : f.staged ? "已到解锁日" :
      f.status === "sync" ? "按费率预计达标" : "已达费率条件") + "</span><b>" +
    (afterHoursLot ? md(afterHoursLot.unlock) :
      f.staged && f.lots.length && f.lots.every((l) => l.unlock && !l.provisional && l.unlock > (d.plansAsOf?.slice(0, 10) || day))
      ? "尚未到期" : hasCheckedPlans() && !f.issues.length && f.days ? num(f.eligible) + " 份" : "待核实") +
    "</b><span>最低赎回 / 保留份额</span><b>" +
    esc(f.min || "待核实") +
    " / " +
    esc(f.keep || "待核实") +
    (f.staged && !f.cap && !estimate ? "" : "</b><span>" + (d.stale ? "同步时" : "现在") + "提交预计受理 / 确认</span><b>" +
      md(f.trade) + " / " + md(f.confirm)) +
    "</b></div>" +
    (estimate ? note("平台已返回可赎分期，提交前请在天天基金 App 核对可赎份额、受理日期和赎回费。") :
      f.appCheck ? note("请在天天基金 App 核实实际可赎份额。") : "") +
    applications(f) +
    (!d.stale && f.lots.length && !["sync", "gap"].includes(f.balance?.kind) && (!f.staged || f.cap)
      ? '<h3>现在申请的预计到账日期</h3><div class="kv">' +
        Object.entries(routeLabels)
          .map(
            ([route, label]) =>
              "<span>" +
              label +
              "</span><b>" +
              esc(f.arrival?.[route] || "待核实") +
              "</b>",
          )
          .join("") +
        "</div>" +
        note(
          (f.arrival?.wallet && f.arrival?.fast > f.arrival.wallet
            ? "平台返回的极速日期晚于普通到账日，请在天天基金核实这两个日期。"
            : "按平台返回的到账日期展示。") +
            "是否支持极速赎回、何时可再次申购，以实际开通情况和可用余额为准。",
        )
      : "") +
    "<h3>" + (f.balance?.kind === "gap" ? "待核对批次" : "剩余批次") + "（" + f.lots.length + " 笔）</h3>" +
    (dates || '<p class="muted">暂无可计算的剩余批次</p>') +
    "<h3>赎回费率</h3>" +
    f.fees
      .map(
        (t) =>
          '<p class="between line">' +
          esc(t.time || (f.staged ? "解锁后" : "按产品开放规则")) +
          '<b class="' +
          (Number.parseFloat(t.rate) === 0 ? "good" : "danger") +
          '">' +
          esc(t.rate) +
          "</b></p>",
      )
      .join("") +
    (!view.demo && f.fallback
      ? '<a class="link" target="_blank" rel="noreferrer" href="' +
        f.fallback +
        '">最低份额参考基金招募说明书 ' +
        icon("up") +
        "</a>"
      : "") +
    (view.demo ? "" :
      '<a class="link" target="_blank" rel="noreferrer" href="https://fundf10.eastmoney.com/jjfl_' +
      f.code + '.html">天天基金费率档案 ' + icon("up") + "</a>") +
    note("「该笔申购红包」显示原始买入时的整笔抵扣。免赎上限按基金合计，实际以天天基金确认页面为准。")
  );
}
function applications(f) {
  if (!f.pending.length) return "";
  return (
    "<h3>在途申请</h3>" +
    f.pending
      .map(
        (t) =>
          '<p class="between line">' +
          md(t.date) +
          " · " +
          t.type +
          "待确认<b>" +
          application(t) +
          "</b></p>" +
          transferText(t),
      )
      .join("")
  );
}
function queryReport() {
  const u = view.usage;
  if (!u?.since) return "";
  return (
    "<h3>今日交易查询</h3><p>本机助手调用 " +
    u.attempts +
    " 次，取得有效结果 " +
    u.valid +
    " 次。列表 " +
    (u.trade_list || 0) +
    " 次，详情 " +
    (u.trade_detail || 0) +
    " 次，到账日历 " +
    (u.cash_calendar || 0) +
    " 次。<br>从 " +
    esc(u.since.slice(0, 16).replace("T", " ")) +
    " 开始记录，按北京时间每日归零。包含失败和重试，不含缓存命中和其他程序的调用。平台额度以天天基金为准。</p>"
  );
}
function saleReviews(rows) {
  if (!rows.length) return "";
  return "<h3>另有 " + rows.length + " 笔待核实 · 未计入估值</h3>" +
    rows.map((t) => {
      const f = d.funds.find((item) => item.code === t.code);
      const text = fund(f || t, md(t.date) + " 申请 · " +
        (t.detailConfirmed || f?.balance?.kind === "sync" ? "详情已确认，列表待同步" : "赎回状态待核实"));
      return f ? '<button class="calrow" data-do="detail:' + f.code + '">' + text + "</button>"
        : '<div class="calrow">' + text + "</div>";
    }).join("");
}
function showDetail(id) {
  const dlg = $("drawer");
  const sameDetail = detail === id;
  detail = id;
  let html;
  if (id === "help" && view.demo)
    html =
      '<h2 id="dtitle">离线演示说明</h2>' +
      "<p>这里使用虚构的基金、份额、费率和交易。时间固定在北京时间 2026 年 6 月 10 日 10:30，演示不会登录、读取账户或自动同步。</p>" +
      "<h3>免赎进度</h3><p>" + progressHelp + "</p>" +
      "<h3>查看分批买入</h3><p>打开「演示 · 短债基金 A」。第一批买入 1,200 份，扣除在途赎回的 200 份后，剩余 1,000 份达到示例免赎条件。第二批的 400 份列在等待计划里。</p>" +
      "<h3>免赎对账</h3><p>点击「今日操作」右上方的「免赎对账」，可核对每只基金的剩余份额。演示组合中的数据均为虚构。</p><h3>试试其他页面</h3><p>在「我的持仓」筛选在途申请，在「赎回日历」点开预计免赎的批次，或在「红包收益」切换统计时段。</p>" +
      "<p>如需使用自己的账户，请按项目 README 中的说明单独启动账户模式。</p>";
  else if (id === "help")
    html =
      '<h2 id="dtitle">计算与同步说明</h2>' +
      queryReport() +
      "<h3>免赎进度</h3><p>普通基金按最早可提交时间倒推进度。" + progressHelp + "</p>" +
      "<h3>赎回份额核对</h3><p>在途赎回只扣一次。若上一笔赎回的详情已确认、列表仍在途，助手会核对剩余批次、平台可用份额和账面金额。核对一致、当期开放赎回且预计免赎回费的份额显示「可免赎」。估值暂不计入顶部合计，实际费用以天天基金确认页为准。差额未核清时暂停估算。赎回处理中只合计有明确份额和参考净值的在途申请，另列待核实笔数。</p>" +
      "<h3>两个提交时间</h3><p>从申购确认日起计自然日。计费天数为赎回确认日减申购确认日。普通开放式基金按北京时间、基金确认周期及交易日历推算。</p><p>最早提交指满足费率要求的交易日前一个交易日 15:00 后，需平台允许盘后提交。稳妥提交选满期后的开放日 15:00 前。</p><h3>持有期存单</h3><p>每笔按合同推算开放日，休市顺延。若次日开放，今天 15:00 后平台已返回与到期批次相符的可赎分期，且赎回费率为零，页面会显示「盘后预计免赎」。标有 App 核实的估值只算一次，需在天天基金 App 确认可提交、受理日期和费用。</p><h3>哪些份额会计入</h3><p>按先进先出扣除已卖出、已申请赎回份额。未确认买入单列，内部划转保留原申购日期，划转未完成或确认日未到时暂停免赎提示。普通基金分在多个账户时，若平台总份额和可用份额与流水相符，按买入批次分别排期。当前合计只包含已达标且满足起赎要求的份额，实际费用请按所选份额核对。锁定期内、费率不明或份额不匹配时不计入。估值采用可获取的参考净值，未计净值变动。</p><h3>同步与隐私</h3><p>仅在北京时间周一至周五 09:40 和 15:10 自动同步，周末暂停。错过时点或同步失败后，可点击「刷新数据」或等下次定时同步。免赎状态、份额和估值以上次成功同步为准。超过 20 分钟、跨过 15:00 或跨日后会标注上次更新时间，提交前请刷新核对。已有授权可直接使用，需要授权时请按看板提示操作。</p><p>普通基金的稳妥日期按申购确认日加免赎天数计算，遇休市顺延。数据来自天天基金只读查询、公开费率档案和上交所休市日历。只在本机保存，未设置交易和撤单功能。红包按确认日统计，历史范围从 " +
      d.historyStart +
      ' 起。</p><a target="_blank" rel="noreferrer" class="link" href="https://www.csrc.gov.cn/shenzhen/c105614/c7521978/content.shtml">持有时间计算说明 ' +
      icon("up") +
      '</a><a target="_blank" rel="noreferrer" class="link" href="https://www.sse.com.cn/disclosure/dealinstruc/closed/">上交所休市日历 ' +
      icon("up") +
      "</a>";
  else if (id === "audit") html = auditList();
  else if (id === "inbuy" || id === "insell" || id === "pending") {
    const label = id === "inbuy" ? "买入" : id === "insell" ? "赎回" : "";
    const ts = pending().filter((t) => !label || t.type === label);
    const reviews = id === "inbuy" ? [] : d.position.reviewSales || [];
    html =
      '<h2 id="dtitle">' +
      (label || "全部") +
      '在途申请</h2><p class="muted">划转不计作买卖，赎回金额按参考净值估算。</p>' +
      ts
        .map(
          (t) =>
            '<button class="calrow" data-do="detail:' +
            t.code +
            '">' +
            fund(t, md(t.date) + " · " + t.type + "待确认") +
            '<span class="between">' +
            application(t) +
            "<b>" +
            (t.type === "买入"
              ? "红包 " + reported(t.coupon)
              : t.amount == null
                ? "待核对"
                : cash(t.amount)) +
            "</b></span>" +
            transferText(t) +
            "</button>",
        )
        .join("") +
      saleReviews(reviews) +
      (!ts.length && !reviews.length ? empty("暂无记录") : "");
  } else {
    const [code, selectedKey] = id.split("/");
    const f = d.funds.find((f) => f.code === code);
    if (!f) {
      dlg.close();
      return;
    }
    html = details(f, f.plans.find((p) => planKey(p) === selectedKey));
  }
  const old = dlg.open && sameDetail ? dlg.scrollTop : 0;
  dlg.innerHTML =
    '<button class="icon close" data-do="close" aria-label="关闭">' + icon("close") + "</button>" + html;
  if (!dlg.open) dlg.showModal();
  dlg.scrollTop = old;
}
function render() {
  $("nav").innerHTML = Object.entries(pages)
    .map(
      ([k, t]) =>
        '<a href="#' +
        k +
        '" ' +
        (k === page() ? 'class="active" aria-current="page"' : "") +
        ">" +
        icon(k) +
        t +
        "</a>",
    )
    .join("") + '<a href="/security" id="securityLink" aria-label="安全中心">' +
    '<svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="m12 3 8 3v6q0 6-8 9-8-3-8-9V6z"/><path d="m8.5 12 2.5 2.5 4.5-5"/></svg>安全中心</a>';
  if (view.demo) document.title = "离线演示 · 天天基金红包助手";
  const action = view.demo
    ? '<button class="demoBadge" data-do="help" title="查看离线演示说明">' +
      icon("info") + "离线演示</button>"
    : view.login ? ""
    : '<button class="primary ' + (view.busy ? "spin" : "") +
      '" data-do="refresh" ' + (view.busy ? "disabled" : "") + ">" +
      icon("refresh") + (view.busy ? "同步中" : "刷新数据") + "</button>";
  $("tools").innerHTML =
    '<button class="icon" data-do="eye" title="' +
    (privateMode ? "显示金额" : "隐藏金额") +
    '" aria-label="切换金额显示">' +
    icon(privateMode ? "hide" : "eye") +
    "</button>" + action;
  if (view.login || !d) {
    $("drawer").close();
    $("drawer").innerHTML = "";
    $("main").innerHTML =
      '<div class="blank panel"><img width="58" src="/icon.svg" alt=""><h2>' +
      (view.login ? (view.busy ? "正在确认授权" : "需要账户授权") : view.busy ? "正在准备本地看板" : "等待同步") +
      "</h2><p>" +
      esc(
        view.problem ||
          view.progress ||
          (view.login
            ? "查看真实持仓需要天天基金授权。请在官方页面按提示操作，完成后助手会自动尝试同步。"
            : "可点击「刷新数据」，也可等待周一至周五 09:40 或 15:10 自动同步。"),
      ) +
      "</p>" +
      (view.login && !view.busy ? btn("login", "前往授权", "primary") : "") +
      "</div>";
    return;
  }
  const updatedAt = longDate(d.asof) + " " + d.asof.slice(11, 16);
  const partial = d.pendingChecks?.length > 0;
  day = d.now.slice(0, 10);
  const review = reviewPeriod();
  const msg = offline
    ? "本地服务未连接，已保留上次记录。恢复连接后请刷新核对。"
    : view.problem || (!hasCheckedPlans() ? "同步期间数据已过期，请刷新核对免赎份额。"
      : d.stale ? "免赎状态、份额和估值以上次同步为准。提交前请刷新核对。" : "");
  $("main").innerHTML =
    '<div class="title between"><div class="flex"><h1>' +
    (review ? "待核实明细" : pages[page()]) +
    '</h1><span class="date">' +
    longDate(day) +
    " 周" +
    dow(day) +
    "</span>" +
    pill(d.closed ? "休市日" : pastCutoff(d.now) ? "已过 15:00" : "15:00 前", "gray") +
    "</div>" +
    '<div class="meta"><i class="' +
    (partial || d.stale || view.problem || view.limited ? "warn" : "") +
    '"></i>' +
    esc(
      view.demo ? "虚构数据 · 模拟时间 " + d.asof.slice(0, 4) + "年" + updatedAt :
      view.busy && !offline
        ? view.progress
        : (d.stale || view.limited ? "上次更新：" : partial ? "部分更新 " : "已同步 ") + updatedAt,
    ) +
    (page() === "today" ? auditLink() : "") + "</div></div>" +
    (msg ? '<div class="alert">' + esc(msg) + "</div>" : "") +
    (view.pendingUpdates?.length
      ? '<div class="banner" role="status">' + icon("info") + "<span>" +
        esc(view.pendingUpdates.join("、")) +
        " 有版本更新提示。未自动安装，等待检查和你的同意。</span></div>"
      : "") +
    (partial
      ? '<div class="banner" role="status">' + icon("info") + "<span>" +
        esc(d.pendingChecks.join("、")) + " 的赎回仍待核对。" +
        "免赎金额和日历仅含已核实的基金，仓位估算暂停。下次刷新会再次核对。" +
        " 上次完整同步 " + esc(longDate(d.lastComplete) + " " + d.lastComplete.slice(11, 16)) +
        " · " + btn("insell", "查看赎回详情") + "</span></div>"
      : "") +
    (view.limited || d.errors
      ? '<div class="banner">' +
        icon("info") +
        "<span>" +
        (view.limited ? "今日交易查询已达上限，额度恢复后可手动刷新或等下次定时同步。" : "") +
        (d.errors ? "有 " + d.errors + " 条历史记录待补全，相关批次和红包统计可能不完整。" : "") +
        "</span></div>"
      : "") +
    (review ? giftReview(review) : { today: home, funds: holdings, calendar, gift: gifts }[page()]()) +
    "<footer><span>本机只读 · 时间为北京时间 · 金额为估算，赎回费以实际交易确认为准</span>" +
    btn("help", icon("info") + (view.demo ? "离线演示说明" : "计算与同步说明")) +
    "</footer>";
  const ledger = document.querySelector(".ledger");
  if (ledger) {
    const rows = ledger.tBodies[0];
    rows.addEventListener("scroll", () => {
      ledger.tHead.scrollLeft = rows.scrollLeft;
    });
  }
  if ($("drawer").open) showDetail(detail);
}
const headers = { "X-Fund-Day": key };
function disconnected() {
  if (offline) return;
  offline = true;
  if (d) {
    // A transport failure says nothing about the last verified shares.
    d = { ...d, stale: true };
    render();
  } else $("main").innerHTML = empty("本地连接中断，正在重试…");
}
async function load(signal) {
  try {
    const res = await fetch("/api/view", { headers, signal });
    if (res.status === 403) return location.reload();
    if (!res.ok) throw Error();
    const next = await res.json();
    if (signal?.aborted) return;
    const was = view.busy;
    view = next;
    d = view.data;
    offline = false;
    if (was && !view.busy && d && !view.problem && !view.limited)
      toast(d.pendingChecks?.length ? "部分更新，仍有赎回待核对" : "持仓和交易已同步");
    render();
  } catch (error) {
    if (signal?.aborted) return;
    if (signal) throw error;
    disconnected();
  }
}
async function requestSync(action) {
  if (view.demo || sending || view.busy) return;
  sending = true;
  try {
    const res = await fetch("/api/" + action, { method: "POST", headers });
    if (res.status === 403) return location.reload();
    if (!res.ok) throw Error();
    // Accepted requests wake every visible tab, including this one.
    if (offline) return watch();
    if (res.status === 204) {
      await load(subscription?.signal);
      if (view.limited) toast("今日交易查询额度已用完，额度恢复后可手动刷新或等下次定时同步");
      else if (!view.busy && !view.login && !view.problem) toast("刚刚已请求同步，请稍后刷新");
    }
  } catch {
    // Never repeat a POST when its outcome is unknown.
    watch();
  } finally {
    sending = false;
  }
}
async function onNotice(event, signal) {
  if (event.view) return load(signal);
  if (event.clock && d) {
    d.now = event.clock;
    d.stale = true;
    if (event.calendar) {
      d.calendar = event.calendar;
      d.closed = event.closed;
      view.limited = event.limited;
      view.usage = event.usage;
    }
    render();
  } else if (event.progress && view.busy && view.progress !== event.progress) {
    view.progress = event.progress;
    render();
  }
}
function stopWatching() {
  clearTimeout(retryTimer);
  subscription?.abort();
  subscription = null;
}
async function watch() {
  stopWatching();
  if (view.demo || document.hidden) return;
  subscription = new AbortController();
  const { signal } = subscription;
  try {
    // A single authenticated stream. Its first notice requests the saved view.
    const res = await fetch("/api/events", { headers, signal });
    if (res.status === 403) return location.reload();
    if (!res.ok) throw Error();
    if (res.status === 204) {
      // Offline demo: read the fixed sample once, with no persistent stream.
      await load(signal);
      return;
    }
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    while (!signal.aborted) {
      const { value, done } = await reader.read();
      if (done) break;
      const lines = (buffer + value).split("\n");
      buffer = lines.pop();
      for (const line of lines) {
        if (signal.aborted) return;
        if (!line) continue;
        await onNotice(JSON.parse(line), signal);
        retryDelay = 3000;
      }
    }
  } catch {
    // A hidden or replaced tab deliberately closes its stream.
  }
  if (signal.aborted) return;
  stopWatching();
  disconnected();
  retryTimer = setTimeout(watch, retryDelay);
  retryDelay = Math.min(60000, retryDelay * 2);
}
function changePage(control, target) {
  const id = control.closest(".pager").dataset.list;
  const state = listState.get(id);
  if (control.classList.contains("pageSize")) {
    if (!pageSizes.includes(target)) return;
    state.size = target;
    state.current = 1;
    saveSetting("pageSize:" + id, String(target));
  } else {
    if (target === state.current) return;
    state.current = target;
  }
  const left = document.querySelector(".ledger tbody")?.scrollLeft;
  render();
  if (left) document.querySelector(".ledger tbody").scrollLeft = left;
  const list = document.querySelector(".pageList");
  list.tabIndex = -1;
  list.setAttribute("role", "group");
  list.setAttribute("aria-label", "第 " + state.current + " 页，每页 " + state.size + " 条");
  list.focus({ preventScroll: true });
  const top = list.getBoundingClientRect().top;
  if (top < document.querySelector("header").getBoundingClientRect().bottom || top > window.innerHeight / 2)
    list.closest(".panel").scrollIntoView({ block: "start" });
}
document.addEventListener("click", (ev) => {
  if (ev.target === $("drawer") && ev.clientX < $("drawer").getBoundingClientRect().left) {
    $("drawer").close();
    return;
  }
  const b = ev.target.closest("[data-do]");
  if (!b) return;
  const [k, v] = b.dataset.do.split(":");
  if (k === "home") {
    if (ev.defaultPrevented || ev.button !== 0 || ev.metaKey || ev.ctrlKey || ev.shiftKey || ev.altKey) return;
    salePeriod = "today";
    listState.delete("lots");
    listState.delete("sales");
    // Following the current fragment won't fire hashchange.
    if (location.hash === b.hash) {
      ev.preventDefault();
      onPageChange();
    }
    return;
  }
  if (k === "page") return changePage(b, Number(v));
  if (k === "eye") {
    privateMode = !privateMode;
    saveSetting("hide", privateMode ? "1" : "0");
  } else if (k === "refresh" || k === "login") return requestSync(k);
  else if (k === "mode") {
    if (v !== mode) salePeriod = "today";
    mode = v;
  } else if (k === "sales") salePeriod = v;
  else if (k === "ready") {
    mode = "ready";
    render();
    document.querySelector(".columns").scrollIntoView({ block: "start", behavior: "smooth" });
    return;
  } else if (k === "tab") tab = v;
  else if (k === "date") pick = v;
  else if (k === "range") {
    range = Number(v);
    pick = "";
  } else if (k === "period") period = v;
  else if (k === "calendar") {
    range = 7;
    location.hash = "calendar";
    return;
  } else if (k === "gift") {
    period = v || "month";
    location.hash = "gift";
    return;
  } else if (k === "close") return $("drawer").close();
  else if (["help", "pending", "inbuy", "insell", "detail"].includes(k)) {
    if ($("drawer").open) $("drawer").scrollTop = 0;
    return showDetail(v || k);
  }
  render();
});
document.addEventListener("input", (ev) => {
  if (ev.target.id === "search") {
    search = ev.target.value;
    $("holdrows").innerHTML = holdrows();
  }
});
document.addEventListener("change", (ev) => {
  if (ev.target.matches(".pageSize, .pageJump")) return changePage(ev.target, Number(ev.target.value));
  if (ev.target.id === "sort") {
    sort = ev.target.value;
    $("holdrows").innerHTML = holdrows();
  }
});
function onPageChange() {
  $("drawer").close();
  mode = tab = "all";
  search = "";
  pick = "";
  render();
  scrollTo(0, 0);
}
window.addEventListener("hashchange", onPageChange);
document.addEventListener("visibilitychange", watch);
window.addEventListener("pagehide", stopWatching);
window.addEventListener("pageshow", (event) => {
  if (event.persisted && !subscription) watch();
});
document.addEventListener("DOMContentLoaded", () => {
  applyTheme();
  $("themeToggle").addEventListener("click", () => {
    selectTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
  });
  $("themeMode").addEventListener("change", (event) => selectTheme(event.target.value));
  watch();
});
