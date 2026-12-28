// Offline rendering checks. No DOM dependencies, CLI, live server or account access.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");

function dashboard(coupons, couponOmissions = {}, browser = {}) {
  const events = {};
  const listen = (type, fn) => { events[type] = fn; };
  const sandbox = vm.createContext({
    localStorage: { getItem() {} },
    location: { hash: "#gift" },
    events,
    document: { querySelector: () => ({}), addEventListener: listen },
    window: { addEventListener: listen },
    AbortController, TextDecoderStream,
    clearTimeout() {},
    setTimeout() {},
    fetch: () => new Promise(() => {}),
    fixture: { coupons, couponOmissions },
    ...browser,
  });
  vm.runInContext(source, sandbox);
  vm.runInContext('d = fixture; day = "2026-12-18"', sandbox);
  return (code) => vm.runInContext(code, sandbox);
}

function themeDashboard(dark, stored) {
  const settings = new Map([["theme", stored]]);
  const events = {};
  const media = {
    matches: dark,
    addEventListener(type, fn) { events.system = fn; },
  };
  const root = { dataset: {} };
  const controls = {
    themeToggle: {
      setAttribute(name, value) { this[name] = value; },
      addEventListener(type, fn) { events.toggle = fn; },
    },
    themeMode: { addEventListener(type, fn) { events.choose = fn; } },
  };
  let ready = false;
  vm.runInNewContext(source, {
    localStorage: {
      getItem: (key) => settings.get(key),
      setItem: (key, value) => settings.set(key, value),
    },
    document: {
      documentElement: root,
      querySelector: () => ({}),
      getElementById: (id) => ready ? controls[id] : null,
      addEventListener: (type, fn) => { events[type] = fn; },
    },
    window: {
      matchMedia: (query) => {
        assert.equal(query, "(prefers-color-scheme: dark)");
        return media;
      },
      addEventListener: (type, fn) => { events[type] = fn; },
    },
    AbortController, clearTimeout() {},
    fetch: () => new Promise(() => {}),
  });
  const initial = root.dataset.theme;
  ready = true;
  events.DOMContentLoaded();
  return { initial, root, settings, controls, media, events };
}

test("页头始终显示实际同步的月日和时分，跨天后保留原日期", () => {
  const run = dashboard([]);
  run(`
    const elements = { nav: {}, tools: {}, main: {}, drawer: {} };
    document.getElementById = id => elements[id];
    document.querySelector = () => null;
    d.now = "2026-06-10T20:00:00";
    d.asof = "2026-06-10T18:00:00";
    d.stale = true;
  `);
  assert.match(run("render(); elements.main.innerHTML"), /上次更新：6月10日 18:00</);
  assert.match(run("d.stale = false; render(); elements.main.innerHTML"), /已同步 6月10日 18:00</);
  assert.match(run('d.now = "2026-06-11T00:01:00"; d.stale = true; render(); elements.main.innerHTML'),
    /上次更新：6月10日 18:00</);
});

test("发现业务包新版只显示通知，不提供安装操作", () => {
  const run = dashboard([]);
  run(`
    const elements = { nav: {}, tools: {}, main: {}, drawer: {} };
    document.getElementById = id => elements[id];
    document.querySelector = () => null;
    d.now = d.asof = "2026-06-10T18:00:00";
    view.pendingUpdates = ["TRADE_QUERY"];
  `);
  const html = run("render(); elements.main.innerHTML");
  assert.match(html, /TRADE_QUERY 有版本更新提示。未自动安装/);
  assert.doesNotMatch(html, /data-do="(install|update)"/);
  assert.doesNotMatch(run("view.pendingUpdates = [];render();elements.main.innerHTML"), /有版本更新提示/);
});

test("首屏和系统外观同步，自动切换不会写入手动偏好", () => {
  const render = dashboard([]);
  const { initial, root, settings, controls, media, events } = themeDashboard(true);
  assert.equal(initial, "dark");
  assert.equal(controls.themeMode.value, "system");
  assert.equal(controls.themeToggle.innerHTML, render('icon("moon")'));
  assert.match(controls.themeToggle["aria-label"], /切换到浅色模式/);
  media.matches = false;
  events.system();
  assert.equal(root.dataset.theme, "light");
  assert.equal(controls.themeToggle.innerHTML, render('icon("sun")'));
  assert.match(controls.themeToggle["aria-label"], /切换到深色模式/);
  assert.equal(settings.get("theme"), undefined);
  assert.equal(themeDashboard(false, "invalid").initial, "light");
});

test("一键切换后记住偏好，重新选择跟随系统后立即恢复自动切换", () => {
  const { root, settings, controls, media, events } = themeDashboard(false);
  events.toggle();
  assert.equal(root.dataset.theme, "dark");
  assert.equal(controls.themeMode.value, "dark");
  assert.equal(themeDashboard(false, settings.get("theme")).initial, "dark");
  events.toggle();
  assert.equal(settings.get("theme"), "light");
  media.matches = true;
  events.system();
  assert.equal(root.dataset.theme, "light");
  events.choose({ target: { value: "system" } });
  assert.equal(settings.get("theme"), "system");
  assert.equal(root.dataset.theme, "dark");
  media.matches = false;
  events.system();
  assert.equal(root.dataset.theme, "light");
  events.storage({ key: "theme", newValue: "dark" });
  assert.equal(root.dataset.theme, "dark");
  assert.equal(controls.themeMode.value, "dark");
});

const row = {
  date: "2026-12-10",
  name: "测试",
  code: "000001",
  pending: false,
  buy: true,
  amount: 10,
  discount: 1,
  paid: 9,
  fee: 0,
};

test("本月红包用卡片脚注说明未计入的交易，红包收益页保留完整提示", () => {
  const run = dashboard([row], { 状态待核实: 2, 详情缺失: 1 });
  run("Object.assign(d, {funds: [], calendar: [], position: {buys: 0, sells: 0}})");
  const home = run("home()");
  assert.match(home, /本月红包.*¥1\.00.*已确认抵扣.*class="couponNote".*2 笔状态待核实、1 笔详情缺失.*暂未计入红包和费用统计/);
  assert.doesNotMatch(home, /class="alert"/);
  assert.match(run("gifts()"), /class="alert">2 笔状态待核实、1 笔详情缺失，暂未计入红包和费用统计。/);
  assert.doesNotMatch(run("d.couponOmissions = {}; home() + gifts()"), /couponNote|暂未计入红包和费用统计/);
});

test("申购实付缺值时不显示部分合计，其他字段独立统计", () => {
  const run = dashboard([row, { ...row, paid: null }, { ...row, paid: 0, discount: 0 }]);
  const html = run("gifts()");
  assert.match(html, /申购实付 <b>待核实（缺 1 笔）/);
  assert.match(html, /红包抵扣 <b class="danger">¥2.00/);
  assert.match(html, /未返回/);
  assert.match(html, /<td class="danger">¥0.00<\/td><td>¥0.00/);
});

test("赎回显示确认金额和手续费，抵扣和实付只统计买入", () => {
  const sale = { ...row, buy: false, amount: 99.9, fee: 0.1, discount: null, paid: null };
  const run = dashboard([row, sale, { ...sale, name: "免手续费", fee: 0 }]);
  const html = run("gifts()");
  assert.match(html, /确认金额/);
  assert.match(html, /赎回<\/td><td>¥99.90<\/td>(<td class="muted">不适用<\/td>){2}<td>¥0.10/);
  assert.doesNotMatch(html, /免手续费|未返回<\/td>|抵扣待核实/);
  assert.match(html, /红包抵扣 <b class="danger">¥1.00/);
  assert.match(html, /申购实付 <b>¥9.00/);
  assert.match(html, /申购及赎回费 <b>¥0.10/);
  const unknown = run("d.coupons[1].fee = null; gifts()");
  assert.match(unknown, /申购及赎回费 <b>待核实（缺 1 笔）/);
  assert.match(unknown, /不适用<\/td><td>未返回<\/td>/);
});

test("按期间独立核对，待确认金额与历史缺值不影响本月", () => {
  const run = dashboard(
    [
      row,
      { ...row, date: "2026-11-15", paid: null, discount: null },
      { ...row, pending: true, paid: 0, discount: 0 },
    ],
    { 确认日期缺失或无效: 1 },
  );
  assert.match(run("gifts()"), /申购实付 <b>¥9.00/);
  assert.match(run("gifts()"), /1 笔确认日期缺失或无效/);
  const all = run('period = "all"; gifts()');
  assert.match(all, /红包抵扣 <b class="danger">¥1.00<\/b><a [^>]*href="#gift\/review\/all"[^>]*>1 笔待核实/);
  assert.match(run('period = "pending"; gifts()'), /申购实付 <b>¥0.00/);
});

test("抵扣按确认日汇总已知金额，待核实入口和列表按时段一致", () => {
  const gap = { ...row, name: "本月缺值", date: "2026-12-18", discount: null };
  const run = dashboard([
    { ...row, discount: 0.1, paid: null },
    { ...row, discount: 0.2, fee: null },
    { ...row, name: "明确零", discount: 0 },
    { ...gap, name: "赎回缺值", buy: false, fee: 1 },
    gap,
    { ...gap, name: "上月缺值", date: "2026-11-09", at: "2026-11-06 09:00:00", paid: null },
    { ...gap, name: "去年缺值", date: "2025-12-24" },
    { ...gap, name: "在途缺值", pending: true },
  ]);
  const html = run('period = "year"; gifts()');
  assert.match(html, /今年已抵扣.*?<em>¥<\/em>0\.30.*?2 笔红包抵扣.*?#gift\/review\/year"[^>]*>2 笔待核实/);
  assert.match(html, /红包抵扣 <b class="danger">¥0\.30<\/b><a [^>]*#gift\/review\/year"[^>]*>2 笔待核实/);
  assert.doesNotMatch(html, /<button[^>]*>(?:(?!<\/button>).)*<a /);
  for (const [key, count] of Object.entries({ today: 1, month: 1, year: 2, all: 3, pending: 1 })) {
    const review = run('giftReview("' + key + '")');
    assert.equal((review.match(/<li>/g) || []).length, count);
    assert.ok(review.includes(count + " 笔待核实"));
    assert.ok(review.includes('data-do="gift:' + key + '"'));
    assert.doesNotMatch(review, /明确零|赎回缺值|测试/);
  }
  const year = run('giftReview("year")');
  assert.match(year, /本月缺值.*上月缺值.*2026-11-06 09:00.*2026-11-09/);
  assert.doesNotMatch(year, /去年缺值|在途缺值/);
  assert.match(run('giftReview("pending")'), /在途缺值.*买入待确认.*申请金额/);
  assert.equal(run('location.hash = "#gift/review/year"; page()'), "gift");
  assert.equal(run("reviewPeriod()"), "year");
  assert.equal(run('location.hash = "#gift/review/constructor"; reviewPeriod()'), "");
});

test("无记录、全部缺值、明确零和补查后的显示可区分，隐私模式隐藏列表金额", () => {
  const run = dashboard([{ ...row, name: "<特殊&基金>", discount: null }]);
  assert.match(run('giftCard("today", "今日已抵扣", "rose")'), /<em>¥<\/em>0\.00/);
  assert.match(run("gifts()"), /红包抵扣 <b class="danger">—<\/b><a [^>]*>1 笔待核实/);
  assert.match(run('giftReview("month")'), /&lt;特殊&amp;基金&gt;.*¥10\.00.*¥9\.00/);
  assert.doesNotMatch(run('privateMode=true; giftReview("month")'), /¥|10\.00|9\.00/);
  assert.doesNotMatch(run("gifts()"), /¥/);
  const updated = run("privateMode=false; d.coupons[0].discount=0; gifts()");
  assert.doesNotMatch(updated, /reviewLink|笔待核实/);
  assert.match(updated, /红包抵扣 <b class="danger">¥0\.00/);
  assert.match(run('giftReview("month")'), /没有待核实的红包抵扣/);
});

test("比例赎回不显示零份，隐私模式隐藏比例", () => {
  const run = dashboard([]);
  const code = 'application({ type:"赎回", qty:null, ratio:"50%" })';
  assert.equal(run(code), "50% · 份额待核对");
  run("privateMode = true");
  assert.equal(run(code), "份额待核对");
});

test("未来 7 天仅「查看日历」可跳转，今天没有新增时仍默认选中今天", () => {
  const run = dashboard([]);
  run(`d.calendar=[
    {day, known:true, open:true, events:[]},
    {day:"2026-12-21", known:true, open:true, events:[
      {day:"2026-12-21", value:199, code:"001", name:"测试", qty:10}
    ]}
  ]`);
  const preview = run("weekSide()");
  assert.match(preview, /data-do="calendar">查看日历/);
  assert.match(preview, /1 只基金新增达标/);
  assert.doesNotMatch(preview.slice(preview.indexOf('<div class="week">')), /<button|<a\b|data-do=/);
  const initial = run("calendar()");
  assert.match(initial, /data-do="date:2026-12-18" class="day chosen/);
  assert.match(initial, /这一天没有新增免赎份额/);
  const selected = run('pick = "2026-12-21"; calendar()');
  assert.match(selected, /data-do="date:2026-12-21" class="day chosen/);
  assert.match(selected, /data-do="detail:001\/2026-12-21"/);
});

test("净值缺失时，首页、侧栏和日历同时暂停金额合计", () => {
  const run = dashboard([]);
  run(`d.funds=[]; d.position={buys:0,sells:0};
    d.calendar=[{day,known:true,open:true,events:[
      {value:199,code:"001",name:"有净值",trade:day,qty:10},
      {value:null,code:"002",name:"缺净值",trade:day,qty:99}
    ]}]`);
  for (const fn of ["stats()", "weekSide()", "calendar()"]) {
    assert.match(run(fn), /金额待核实/);
  }
  assert.doesNotMatch(run("weekSide()"), /199\.00/);
  assert.match(run("calendar()"), /99\.00 份/);
  assert.match(run("d.calendar[0].events[1].value=0;weekSide()"), /199\.00/);
});

test("点击左上角返回首页，即使已在 #today 也恢复全部计划第一页", () => {
  const run = dashboard([]);
  run(`
    const elements = { nav: {}, tools: {}, main: {}, drawer: { close() {} } };
    document.getElementById = id => elements[id];
    document.querySelector = () => null;
    let top = 500;
    function scrollTo(x, y) { top = y; }
    Object.assign(d, { now: day + "T12:00:00", asof: day + "T11:00:00", position: {}, calendar: [],
      funds: Array.from({length: 11}, (_, i) => ({
        name: "测试", code: String(100001+i), issues: [], pending: [], lots: [{date: day, age: 1}],
        plans: [{kind: "wait", day, qty: 10, parts: [{lot: 0, qty: 10}]}]
      })) });
    location.hash = "#today";
    const brand = { hash: "#today", dataset: { do: "home" } };
    function clickBrand(metaKey = false) {
      events.click({ target: { closest: () => brand }, button: 0, metaKey, preventDefault() {} });
    }
    render();
    listState.get("lots").current = 2;
    mode = "recent";
    salePeriod = "week";
    render();
  `);
  assert.match(run("clickBrand(true); elements.main.innerHTML"), /近 7 天暂无赎回申请/);
  const html = run("clickBrand(); elements.main.innerHTML");
  assert.match(html, /class="selected" data-do="mode:all">全部计划/);
  assert.match(html, /aria-label="第 1 页" aria-current="page"/);
  assert.doesNotMatch(html, /class="saleBar/);
  assert.equal(run("salePeriod"), "today");
  assert.equal(run("top"), 0);
});

test("近期赎回按申请时间倒序，区分同基金多笔申请、跨日确认和已清仓基金", () => {
  const sale = { ...row, name: "清仓红利", buy: false, date: "2026-06-10", amount: 300, at: "2026-06-09 15:30:00" };
  const run = dashboard([
    sale,
    { ...sale, name: "芯片", at: "2026-06-10 11:00:00", amount: 200 },
    { ...sale, name: "红利", at: "2026-06-10 15:30:01", amount: null, pending: true },
    { ...sale, name: "红利", at: "2026-06-10 15:30:02", amount: null, pending: true },
    { ...row, at: "2026-06-10 15:31:00", name: "买入不计" },
  ]);
  run(`day="2026-06-10";d.funds=[{name:"红利",code:"000001",lots:[],pending:[
    {type:"赎回",date:day,at:day+" 15:30:01",value:80.01},
    {type:"赎回",date:day,at:day+" 15:30:02",value:20.09},
    {type:"买入",date:day,at:day+" 15:31:00",qty:333}
  ]}]`);
  assert.match(run("lotRows()"), /近期赎回<span class="saleCount">3</);
  const today = run('mode="recent";lotRows()');
  assert.match(today, /合计 3 笔.*¥300\.10.*红利 · 2 笔.*¥100\.10.*芯片 · 1 笔/);
  assert.match(today, /15:30:02.*¥20\.09.*待确认.*15:30:01.*¥80\.01.*11:00:00.*¥200\.00.*06\/10 已确认/);
  assert.doesNotMatch(today, /买入不计|清仓红利|已处理|checkbox|换仓/);
  const yesterday = run('salePeriod="yesterday";lotRows()');
  assert.match(yesterday, /合计 1 笔.*清仓红利.*06\/09 15:30:00.*¥300\.00.*06\/10 已确认/);
  assert.doesNotMatch(yesterday, /15:30:02|芯片/);
  assert.doesNotMatch(run('salePeriod="week";privateMode=true;lotRows()'), /¥|100\.10|300\.00|80\.01/);
});

test("近 7 天包含今天和前六个自然日，跨年翻页保留全量合计，缺值只影响相关分类", () => {
  const sale = { ...row, buy: false, name: "测试债券", amount: 1.01, date: "2027-01-03" };
  const run = dashboard([
    ...Array.from({length:10}, (_, i) => ({ ...sale, at:"2027-01-02 12:00:0"+i })),
    { ...sale, name:"边界黄金", at:"2026-12-28 00:00:00", amount:2 },
    { ...sale, name:"过期", at:"2026-12-27 23:59:59" },
    { ...sale, name:"未来", at:"2027-01-04 00:00:00" },
  ]);
  run('day="2027-01-03";mode="recent";d.funds=[]');
  assert.match(run("lotRows()"), /今天暂无赎回申请/);
  const first = run('salePeriod="week";lotRows()');
  const last = run('listState.get("sales").current=2;lotRows()');
  for (const html of [first, last]) {
    assert.match(html, /合计 11 笔.*¥12\.10.*债券 · 10 笔.*¥10\.10.*黄金 · 1 笔.*¥2\.00/);
    assert.doesNotMatch(html, /过期|未来/);
  }
  assert.doesNotMatch(first, /边界黄金/);
  assert.match(last, /边界黄金/);
  const gap = run("d.coupons[10].amount=null;lotRows()");
  assert.match(gap, /合计 11 笔.*待核实.*债券 · 10 笔.*¥10\.10.*黄金 · 1 笔.*待核实/);
  assert.doesNotMatch(gap, /¥0\.00/);
  assert.match(run('salePeriod="yesterday";lotRows()'), /合计 10 笔.*¥10\.10/);
});

test("同一基金按计划显示赎回估值，等待中的批次不重复计入当前可免赎金额", () => {
  const run = dashboard([]);
  run(`const ready = {kind:"ready",qty:1000,parts:[{lot:0,qty:1000}]};
    const wait = {kind:"wait",day,qty:80,value:98.76,parts:[{lot:1,qty:80}]};
    d.funds=[{code:"000001",name:"测试",days:7,freeValue:1234.50,issues:[],plans:[ready,wait],
      lots:[{date:"2026-12-08",age:11},{date:"2026-12-16",age:3}]}]`);
  const html = run("lotRows()");
  assert.match(html, /赎回估值.*参考净值/);
  assert.match(html, /¥1,234\.50<\/b><small>1,000\.00 份/);
  assert.match(html, /¥98\.76<\/b><small>80\.00 份/);
  const missing = run('mode="wait";wait.value=null;lotRows()');
  assert.match(missing, /待核实<\/b><small>80\.00 份/);
  assert.doesNotMatch(missing, /¥/);
  assert.match(run("wait.value=0;lotRows()"), /¥0\.00/);
  assert.match(run('mode="ready";d.funds[0].freeValue=null;lotRows()'), /待核实<\/b><small>1,000\.00 份/);
});

test("同一基金的未达标批次仍可筛选，免赎和等待互不混淆", () => {
  const run = dashboard([]);
  run(`d.funds=[{code:"000001",name:"测试",days:7,cap:20,issues:[],events:[],status:"ready",
     plans:[{kind:"ready",qty:20,parts:[{lot:0,qty:20}]},
       {kind:"wait",qty:80,day:"2026-12-23",parts:[{lot:1,qty:80}]}],
     lots:[{volume:20,portion:20,date:"2026-12-08",age:11,eligible:true},
           {volume:80,portion:0,date:"2026-12-18",age:1,eligible:false}]}]`);
  for (const [mode, yes, no] of [
    ["ready", 20, 80],
    ["wait", 80, 20],
  ]) {
    const rows = run(`mode="${mode}";lotRows()`);
    assert.ok(rows.includes(yes + ".00 份"));
    assert.ok(!rows.includes(no + ".00 份"));
  }
});

test("分批计划独立显示估值、日期和详情，同日达标仍只统计一只基金", () => {
  const run = dashboard([]);
  run(`const f={code:"000001",name:"测试债券",separate:true,days:7,cap:90,freeValue:99,
    status:"ready",pending:[],fees:[],issues:[],lots:[],plans:[],nav:1.1};
    d.funds=[f]; d.position={buys:0,sells:0};
    const next="2026-12-23";
    for(const [i,qty] of [40,50,60,70].entries()){
      const ready=i<2;
      f.lots.push({date:ready?"2026-12-09":day, age:ready?10:1, volume:qty,
                   early:ready?"2026-12-14":next,portion:ready?qty:0});
      f.plans.push({code:f.code,name:f.name,batch:i,kind:ready?"ready":"wait",day:ready?null:next,
                    qty,value:qty*1.1,parts:[{lot:i,qty}]});
    }
    d.calendar=[{day:next,known:true,open:true,events:f.plans.slice(2)}]`);
  const live = run('mode="ready";lotRows()');
  assert.match(live, /detail:000001\/ready-0.*预计可免赎.*¥44\.00.*40\.00 份/);
  assert.match(live, /detail:000001\/ready-1.*¥55\.00.*50\.00 份/);
  assert.doesNotMatch(live, /¥99\.00|60\.00 份|70\.00 份/);
  const waiting = run('mode="wait";lotRows()');
  for (const html of [waiting, run("calendar()")]) {
    assert.match(html, /detail:000001\/2026-12-23-2.*60\.00 份/);
    assert.match(html, /detail:000001\/2026-12-23-3.*70\.00 份/);
  }
  assert.match(run("weekSide()"), /1 只基金新增达标.*143\.00/);
  assert.match(run("stats()"), /99\.00.*1 只基金.*143\.00/);
  assert.match(run('details(f,f.plans.find(p=>planKey(p)==="ready-1"))'),
    /本笔预计可免赎.*50\.00 份.*全基金当前预计可免赎合计.*90\.00 份.*selectedBatch.*50\.00 份/);
  assert.doesNotMatch(run('mode="check";lotRows()'), /detail:000001/);
  const hidden = run('privateMode=true;mode="all";lotRows()+calendar()+details(f,f.plans[1])');
  assert.doesNotMatch(hidden, /¥|40\.00|50\.00|60\.00|70\.00|90\.00/);
  const stale = run(`privateMode=false; d.stale=true; f.cap=0; f.status="review";
    f.issues=["等待刷新后核对份额"]; f.plans=f.plans.slice(1);
    Object.assign(f.plans[0],{kind:"check",refresh:true,value:null});lotRows()`);
  assert.match(stale, /请先刷新.*上次已达标.*待刷新.*50\.00 份/);
  assert.doesNotMatch(stale, /预计可免赎|class="pill ready"|已到期|剩余批次/);
});

test("同一次同步的免赎状态、份额和估值在超时、跨日和断线后保持一致", async () => {
  const run = dashboard([]);
  run(`
    const elements = {nav:{},tools:{},main:{},drawer:{}};
    document.getElementById = id => elements[id];
    document.querySelector = () => null;
    location.hash="#today";
    const plan={kind:"ready",qty:100,parts:[{lot:0,qty:100}]};
    const chip={code:"900096",name:"测试指数",days:7,issues:[],plans:[plan],status:"ready",
      cap:100,freeValue:123.45,eligible:100,nav:1.2345,pending:[],fees:[],available:100,
      lots:[{date:"2026-12-10",early:"2026-12-15",age:9,volume:100,portion:100}]};
    const saved = { ...d, funds:[chip], calendar:[], position:{}, stale:false,
      asof:"2026-12-18T16:00:00+08:00" };
    saved.now=saved.plansAsOf=saved.asof;
    const connected = async () => ({ok:true,json:async () => ({data:{...saved}})});
    fetch=connected;
    mode=tab="ready";
  `);
  await run("load()");
  const initial = run("planTable()+holdrows()");
  assert.match(initial, /detail:900096\/ready.*7\/7.*class="pill ready">可免赎.*¥123\.45.*100\.00 份/);
  for (const now of ["18T16:21:00", "19T00:01:00", "21T15:01:00"]) {
    await run('saved.stale=true;saved.now="2026-12-' + now + '+08:00";load()');
    assert.equal(run("planTable()+holdrows()"), initial);
    const html = run("elements.main.innerHTML");
    assert.match(html, /上次更新：12月18日 16:00.*以上次同步为准.*上次可免赎估值.*123\.45/);
    assert.doesNotMatch(html, /等待刷新后核对份额|现在可申请|同步后重新计算/);
    const detail = run("details(chip,plan)");
    assert.match(detail, /12月18日 16:00.*上次预计可免赎份额.*100\.00 份/);
    assert.doesNotMatch(detail, /现在提交|此刻申请|现在申请/);
  }
  await run("fetch=async()=>{throw Error()};load()");
  assert.match(run("elements.main.innerHTML"), /本地服务未连接.*上次可免赎估值.*123\.45/);
  assert.equal(run("planTable()+holdrows()"), initial);
  assert.doesNotMatch(run("privateMode=true;stats()+planTable()+holdrows()+details(chip,plan)"), /123\.45|100\.00/);
  await run("privateMode=false;fetch=connected;load()");
  assert.equal(run("offline"), false);
  assert.equal(run("planTable()+holdrows()"), initial);
  assert.doesNotMatch(run('mode="check";planTable()'), /detail:900096/);
});

test("免赎标签下保留本次合并份额的最早提交日期，不随当天或后续批次改变", () => {
  const run = dashboard([]);
  run(`day="2026-12-21";mode="ready";
    const merged={kind:"ready",qty:120.75,parts:[{lot:0,qty:0.25},{lot:1,qty:120.50}]};
    const chip={code:"900099",name:"芯片",days:7,issues:[],plans:[merged],
      lots:[{date:"2026-12-10",age:12,early:"2026-12-15"},
            {date:"2026-12-16",age:6,early:"2026-12-21"},
            {date:"2026-12-18",age:4,early:"2026-12-23"}]};
    d.funds=[chip]`);
  for (const html of [run("lotRows()"), run('day="2026-12-22";privateMode=true;lotRows()')]) {
    assert.match(html, /detail:900099\/ready.*class="pill ready">可免赎<\/span><small>12\/21 15:00 后<\/small>/);
    assert.doesNotMatch(html, /预计免赎|今天|12\/15 15:00|12\/23 15:00/);
  }
  assert.match(run("chip.staged=true;lotRows()"), /免赎<\/span><small>12\/21 解锁/);
  assert.match(run("chip.lots[1].early=null;lotRows()"), /日期待核实/);
});

// 日期和预期结果见 ../docs/免赎时间与进度.md，后端对应 test_two_weekends_and_submission_cutoff。
test("跨周末的免赎进度跟随提交日，实际持有天数和计费区间只在详情显示", () => {
  const run = dashboard([]);
  run(`
    day="2026-06-10";
    d.now=day+"T14:59:59+08:00";
    const p={kind:"wait",day:"2026-06-11",trade:"2026-06-12",confirm:"2026-06-15",
      qty:100,parts:[{lot:0,qty:100}]};
    const lot={age:3,date:"2026-06-08",early:p.day,volume:100};
    const f={code:"900098",name:"测试指数",days:7,plans:[p],lots:[lot],issues:[]};
    d.funds=[f];
  `);
  const today = run("planRow({f,p})");
  assert.match(today, /class="planProgress">5\/7<.*06\/11 15:00 后.*预计 06\/15 确认/);
  assert.equal(today.match(/class="on"/g).length, 5);
  assert.match(run("planSummary(f,p)"), /持有第 3 天.*06\/12 \/ 06\/15.*06\/08 至 06\/14 · 7 天/);
  const evening = run('d.now=day+"T15:00:00+08:00"; planRow({f,p})');
  assert.match(evening, /class="planProgress">6\/7<.*06\/11 15:00 后/);
  assert.equal(evening.match(/class="on"/g).length, 6);
  assert.match(run("planSummary(f,p)"), /持有第 3 天.*06\/08 至 06\/14 · 7 天/);
  const midnight = run('day=p.day; d.now=day+"T00:00:00+08:00"; lot.age=4; planRow({f,p})');
  const before = run('d.now=day+"T14:59:59+08:00"; planRow({f,p})');
  assert.equal(midnight, before);
  assert.match(before, /class="planProgress">6\/7<.*今天 15:00 后/);
  assert.equal(before.match(/class="on"/g).length, 6);
  assert.doesNotMatch(before, /prog ok|class="pill ready"/);
  assert.equal(run('d.now=day+"T15:00:00+08:00"; planRow({f,p})'), before);
  const after = run(`
    f.confirm=p.confirm; f.trade=p.trade; p.kind="ready"; p.day=null; lot.portion=100;
    planRow({f,p})`);
  assert.match(after, /class="planProgress">7\/7<.*prog ok.*可免赎/);
  assert.equal(after.match(/class="on"/g).length, 7);
  for (const [i, row] of [today,before,after].entries()) {
    assert.doesNotMatch(row, /第 [0-9]+ 天|计费区间/);
    assert.ok(row.replace(/<[^>]*>/g, "").includes("当前进度：" + (5+i) + "/7"));
  }
  assert.match(run("planSummary(f,p)"), /持有第 4 天/);
  assert.match(run("planSummary(f,p)"), /06\/08 至 06\/14 · 7 天/);
  assert.doesNotMatch(run("d.stale=true; progress(lot,f,p)+planSummary(f,p)"), /7\/7|prog ok|计费区间/);
});

test("休市日持续打开页面，受理日和快照都没变也会在北京时间 15 点推进一次", async () => {
  const run = dashboard([]);
  run(`
    const elements = { nav: {}, tools: {}, main: {}, drawer: {} };
    document.getElementById = id => elements[id];
    document.querySelector = () => null;
    location.hash = "#today";
    const data = { ...d, closed:true, stale:true, asof:"2026-12-18T15:10:00+08:00",
      trade:"2026-12-21", position:{}, calendar:[], funds:[{
        code:"000001",name:"测试",days:7,issues:[],pending:[],lots:[{date:"2026-12-16",age:4}],
        plans:[{kind:"wait",day:"2026-12-21",parts:[{lot:0,qty:100}],qty:100}]
      }] };
    fetch = async () => ({ok:true, json:async () => ({data:{...data}})});
  `);
  for (const [time, step] of [
    ["19T14:59:59", 4], ["19T15:00:00", 5], ["19T23:59:59", 5],
    ["20T00:00:00", 5], ["20T15:00:00", 6],
  ]) {
    await run('data.now="2026-12-' + time + '+08:00"; load()');
    assert.equal(run("offline"), false);
    assert.ok(run("elements.main.innerHTML").includes('class="planProgress">' + step + '/7<'), time);
  }
});

test("同步期间跨过收盘且未能核实的记录只显示等待进度", () => {
  const run = dashboard([]);
  run(`
    day="2026-12-23"; d.now=day+"T15:00:00+08:00"; d.stale=true;
    d.funds=[{code:"000001",name:"测试",days:7,issues:["平台确认日与估算不一致"],
      status:"review",reason:"平台确认日与估算不一致",pending:[],plans:[],
      lots:[{date:"2026-12-16"},{date:"2026-12-21"},{date:"2026-12-23"}],
      waitingProgress:[{day:"2026-12-24",lots:[0,1]},{day:"2026-12-28",lots:[2]}]}];
  `);
  for (const mode of ["all", "wait", "check"]) {
    const html = run('mode="' + mode + '"; planTable()');
    assert.match(html, /合并 2 笔.*class="planProgress">6\/7<.*12\/24 15:00 后.*请刷新核实/);
    assert.match(html, /12\/23 确认.*class="planProgress">2\/7<.*12\/28 15:00 后/);
    assert.doesNotMatch(html, /prog ok|class="pill ready"|¥|[\d.] 份|detail:000001\//);
  }
  assert.doesNotMatch(run('mode="ready";planTable()'), /detail:000001/);
  assert.doesNotMatch(run('mode="all";offline=true;planTable()'), /class="pill ready"|¥/);
});

test("进度按计划日倒推，日历未核实或份额不足时隐藏进度", () => {
  const run = dashboard([]);
  run(`
    day="2026-12-30";
    const p={kind:"wait",day:"2027-01-04",trade:"2027-01-05",confirm:"2027-01-06",parts:[{lot:0}]};
    const lot={age:24,date:"2026-12-07"};
    const f={days:30,lots:[lot]};
  `);
  assert.match(run("progress(lot,f,p)"), /24\/30</);
  assert.match(run('d.now=day+"T15:00:00+08:00"; progress(lot,f,p)'), /25\/30</);
  assert.match(run("planSummary(f,p)"), /12\/07 至 01\/05 · 30 天/);
  assert.match(run("p.day=day;progress(lot,f,p)"), /29\/30</);
  assert.doesNotMatch(run("p.provisional=true;progress(lot,f,p)+planSummary(f,p)"), /planProgress|计费区间/);
  assert.equal(run('progress(lot,f,{kind:"small"})'), '<span class="progressText">当前进度：<span class="muted">—</span></span>');
  assert.equal(run('progress(lot,f,{kind:"check"})'), '<span class="progressText">当前进度：<span class="muted">—</span></span>');
});

test("首页移除稳妥提交后保留最早提交和日历提示，详情仍显示两种日期", () => {
  const run = dashboard([]);
  run(`d.funds=[{code:"000001",name:"测试",days:7,cap:0,issues:[],events:[],status:"wait",
    plans:[{kind:"wait",day:"2026-12-22",qty:50,provisional:true,parts:[{lot:0,qty:50}]}],
    pending:[],fees:[],lots:[{volume:50,date:"2026-12-17",age:2,eligible:false,
      early:"2026-12-22",safe:"2026-12-24",provisional:true}]}]`);
  const html = run("lotRows()");
  assert.match(html, /aria-describedby="planSubmitTip">最早提交时间.*id="planSubmitTip">.*按预计赎回确认日推算/);
  assert.match(html, /aria-describedby="planValueTip">赎回估值.*id="planValueTip">按本次计划赎回份额/);
  assert.match(html, /最早提交时间.*12\/22 15:00 后/);
  assert.match(html, /日历待核实/);
  assert.doesNotMatch(html, /稳妥提交|12\/24|15:00 前/);
  assert.match(run("details(d.funds[0])"), /稳妥提交.*12\/24 15:00 前/);
});

test("提前测算仅出现在对应批次，独立于免赎时间，过期和隐私模式不泄露估值", () => {
  const run = dashboard([]);
  run(`d.funds=[{code:"000001",name:"测试",days:30,cap:0,issues:[],events:[],status:"wait",
    plans:[{kind:"wait",day:"2027-01-12",qty:100,parts:[{lot:0,qty:100}]},
      {kind:"wait",day:"2027-01-13",qty:300,parts:[{lot:1,qty:300}]}],
    pending:[],fees:[],lots:[{volume:100,initial:200,age:4,date:"2026-12-15",coupon:4,
      early:"2027-01-12",safe:"2027-01-14",billing:6,estimatedRate:"1.50%",
      earlyEstimate:{start:"2026-12-18",confirm:"2026-12-22",billing:7,rate:"0.50%",
        coupon:2,fee:0.49,balance:1.51,prior:10}},
      {volume:300,initial:300,age:3,date:"2026-12-16",coupon:0}]}]`);
  const home = run("lotRows()");
  assert.equal(home.match(/提前赎回测算/g).length, 1);
  assert.match(home, /01\/12 15:00 后.*12\/18 15:00 后申请.*预计赎回费 ¥0\.49/);
  const detail = run("details(d.funds[0])");
  assert.match(detail, /1.50%.*提前赎回测算.*计费 7 天.*0.50%.*¥2.00.*¥0.49.*23 天/);
  for (const html of [home, detail]) {
    assert.match(html.replace(/<[^>]*>/g, ""), /实际红包羊毛￥1\.51/);
    assert.doesNotMatch(html, /盈亏|红包扣费后/);
  }
  assert.match(detail, /前面还有 10.00 份.*按剩余份额比例折算/);
  assert.doesNotMatch(run('mode="ready";lotRows()'), /提前赎回测算/);
  assert.doesNotMatch(run('mode="all";privateMode=true;lotRows()+details(d.funds[0])'), /¥|￥|1\.51|10\.00 份/);
  assert.doesNotMatch(run("privateMode=false;d.stale=true;lotRows()+details(d.funds[0])"), /提前赎回测算/);
});

test("隐私模式隐藏仓位比例，未知金额不能显示成零", () => {
  const run = dashboard([]);
  run(`d.funds=[]; d.position={book:100,remaining:60,projected:90,buys:30,sells:40};
    d.allocation={total:1000,remaining:6,projected:9}`);
  assert.match(run("holdings()"), /剩余仓位 6\.00%/);
  assert.match(run("holdings()"), /预计仓位 9\.00%/);
  assert.doesNotMatch(run("privateMode=true;holdings()"), /6\.00%|9\.00%|1,000\.00/);
  assert.match(run("privateMode=false;d.allocation=null;holdings()"), /预计仓位 待核实/);
});

test("确认日、预计到账、实际申请划款时间分别展示", () => {
  const run = dashboard([]);
  run(`d.calendar=[{day,known:true,open:true,events:[{code:"000001",name:"测试",qty:1,value:1,
    trade:"2026-12-21",confirm:"2026-12-22",arrival:{wallet:"2026-12-22",bank:"2026-12-23"}}]}]`);
  const html = run("calendar()");
  assert.match(html, /预计确认 12\/22/);
  assert.match(html, /活期宝 12\/22 · 银行卡 12\/23/);
  assert.doesNotMatch(run("d.stale=true;calendar()"), /银行卡 12\/23/);
  assert.match(
    run(
      `applications({pending:[{type:"赎回",date:day,qty:1,transfer:{state:"预计到账",time:"2026-12-24 11:30"}}]})`,
    ),
    /预计到账 2026-12-24 11:30/,
  );
});

test("支付缺值的已确认订单和收盘后待确认的买入各自显示申请时间", () => {
  const run = dashboard([
    { ...row, at: "2026-11-06 09:00:00", date: "2026-11-09", paid: null, discount: null },
    { ...row, at: "2026-12-11 16:00:00", date: "2026-12-11", pending: true },
  ]);
  run('day="2026-12-11"');
  const all = run('period="all"; gifts()');
  assert.match(all, /2026-11-09.*已确认 · 2026-11-06 09:00 申请/);
  const pending = run('period="pending"; gifts()');
  assert.match(pending, /申请时间.*2026-12-11 16:00/);
  assert.doesNotMatch(pending, /2026-11-09/);
});

test("红包明细先排除免手续费赎回，再分页，合计和待核实笔数覆盖整个时段", () => {
  const run = dashboard([
    { ...row, buy: false, name: "免手续费" },
    ...Array.from({ length: 21 }, (_, i) => ({
      ...row,
      name: "记录" + (i + 1),
      discount: i < 10 ? 1 : null,
    })),
    { ...row, name: "上月", date: "2026-11-01" },
  ]);
  const first = run("gifts()");
  assert.equal(first.match(/<tr><td>/g).length, 10);
  assert.match(first, /记录10 /);
  assert.doesNotMatch(first, /记录11 |上月|免手续费/);
  assert.match(first, /title="上一页" disabled/);
  const last = run('listState.get("gifts").current = 3; gifts()');
  assert.equal(last.match(/<tr><td>/g).length, 1);
  assert.match(last, /记录21 /);
  assert.match(last, /title="下一页" disabled/);
  for (const html of [first, last]) {
    assert.match(html, /共 21 条/);
    assert.match(html, /红包抵扣 <b class="danger">¥10\.00/);
    assert.match(html, /11 笔待核实/);
    assert.match(html, /申购实付 <b>¥189\.00/);
  }
  assert.equal(run('giftReview("month")').match(/<li>/g).length, 10);
  assert.match(run('listState.get("review").current = 2; giftReview("month")'), />记录21</);
  assert.match(run("gifts()"), /aria-label="第 3 页" aria-current="page"/);
  assert.match(run('period = "all"; gifts()'), /aria-label="第 1 页" aria-current="page"/);
});

test("搜索、排序和筛选按完整列表执行，持仓和批次独立翻页", () => {
  const run = dashboard([]);
  run(`d.funds = Array.from({length: 22}, (_, i) => ({
    name:"测试", code:String(100001+i), cap:0, book:i, days:7, issues:[], events:[],
    status:"wait", pending:i < 12 ? [{type:"买入"}] : [],
    plans:[{kind:"wait",day:"2026-12-23",qty:10,parts:[{lot:0,qty:10}]}],
    lots:[{volume:10, age:1, date:day, eligible:false}]
  })); holdrows(); lotRows()`);
  assert.match(run('listState.get("funds").current = 2; holdrows()'), /detail:100011/);
  assert.match(run("lotRows()"), /detail:100001/);
  assert.match(run('listState.get("lots").current = 3; lotRows()'), /detail:100021/);
  assert.match(run('mode = "wait"; lotRows()'), /detail:100001/);
  assert.match(run('sort = "value"; holdrows()'), /detail:100022.*detail:100021/);
  const pending = run('listState.get("funds").current = 2; tab = "pending"; holdrows()');
  assert.match(pending, /detail:100012.*共 12 条/);
  const one = run('listState.get("funds").current = 2; search = "100012"; holdrows()');
  assert.match(one, /detail:100012/);
  assert.doesNotMatch(one, /class="pager"/);
  assert.match(run('search = "不存在"; holdrows()'), /没有匹配的基金/);
});

test("同步后页码不越界，单页可调回每页 10 条，短列表不显示分页栏", () => {
  const run = dashboard(Array.from({ length: 41 }, () => row));
  const last = run('gifts(); Object.assign(listState.get("gifts"), {size:20, current:3}); gifts()');
  assert.equal(last.match(/<tr><td>/g).length, 1);
  const updated = run("d.coupons.length = 40; gifts()");
  assert.match(updated, /aria-label="第 2 页" aria-current="page"/);
  assert.equal(updated.match(/<tr><td>/g).length, 20);
  const single = run("d.coupons.length = 20; gifts()");
  assert.match(single, /class="pageSize"/);
  assert.doesNotMatch(single, /class="pageActions"/);
  assert.doesNotMatch(run("d.coupons.length = 10; gifts()"), /class="pager"/);
  assert.doesNotMatch(run("d.coupons.length = 0; gifts()"), /class="pager"/);
});

test("长列表的页码始终包含首页、当前页和末页", () => {
  const run = dashboard([]);
  for (let i = 1; i <= 12; i++) {
    const numbers = run(`pageNumbers(${i}, 12)`).filter(Boolean);
    assert.equal(numbers[0], 1);
    assert.equal(numbers.at(-1), 12);
    assert.ok(numbers.includes(i));
    assert.ok(numbers.every((n, j) => !j || n > numbers[j - 1]));
  }
});

test("首页和日历共用含尾仓的计划，详情按计划高亮原始批次，隐私模式隐藏合并份额", () => {
  const run = dashboard([]);
  run(`
    day = "2026-12-20";
    const merged = {kind:"wait", code:"900099", name:"芯片", day:"2026-12-21",
      trade:"2026-12-22", qty:120.75, value:1207.50, carry:0.25, parts:[{lot:0,qty:0.25},{lot:1,qty:120.50}]};
    const later = {kind:"wait", day:"2026-12-23", qty:240.25, parts:[{lot:2,qty:240.25}]};
    const chip = {code:"900099",name:"芯片",days:7,cap:0,issues:[],status:"small",
      plans:[merged,later],pending:[],fees:[],reason:"达标 0.25 份，最低 1.00 份",
      lots:[
        {volume:0.25,age:11,date:"2026-12-10",early:"2026-12-15",eligible:true},
        {volume:120.50,age:5,date:"2026-12-16",early:"2026-12-21"},
        {volume:240.25,age:3,date:"2026-12-18",early:"2026-12-23"}
      ]};
    d.funds=[chip]; d.stale=true;
    d.calendar=[{day:merged.day,known:true,open:true,events:[merged]}];
  `);
  const all = run("lotRows()");
  assert.equal(all.match(/<button class="row"/g).length, 2);
  assert.match(all, /合并 2 笔.*class="planProgress">5\/7<.*12\/21 15:00 后.*120\.75 份 · 含尾仓 0\.25 份/);
  assert.match(all, /class="planProgress">3\/7<.*12\/23 15:00 后.*240\.25 份/);
  assert.doesNotMatch(all, /第 [0-9]+ 天|12\/15|120\.50 份/);
  assert.equal(run('mode="wait";lotRows()').match(/<button class="row"/g).length, 2);
  assert.doesNotMatch(run('mode="ready";lotRows()'), /900099/);
  for (const html of [all, run("calendar()")]) {
    assert.match(html, /detail:900099\/2026-12-21/);
    assert.match(html, /¥1,207\.50/);
    assert.match(html, /120\.75 份 · 含尾仓 0\.25 份/);
  }
  const drawer = run("details(chip, merged)");
  assert.match(drawer, /120\.75 份.*12\/10 确认 · 尾仓 · 持有第 11 天.*0\.25 份.*12\/16 确认 · 持有第 5 天.*120\.50 份/);
  assert.match(drawer, /剩余批次（3 笔）/);
  assert.equal(drawer.match(/class="batch selectedBatch"/g).length, 2);
  assert.match(run("details(chip, later)"), /class="batch selectedBatch".*12\/18 确认 · 240\.25 份/);
  assert.doesNotMatch(run("details(chip)"), /selectedBatch/);
  const hidden = run('privateMode=true;mode="all";lotRows()+calendar()+details(chip,merged)');
  assert.doesNotMatch(hidden, /0\.25|120\.50|120\.75|240\.25|1,207\.50|¥/);
});

test("没有可合并的后续计划时保留不足起赎，需核实的基金不报份额", () => {
  const run = dashboard([]);
  run(`d.funds=[{code:"000001",name:"测试",days:7,cap:0,issues:[],status:"small",
    plans:[{kind:"small",qty:0.5,parts:[{lot:0,qty:0.5}]}],
    lots:[{volume:0.5,date:"2026-12-08",age:11,eligible:true}]}]`);
  const small = run('mode="wait";lotRows()');
  assert.match(small, /class="muted">—.*不足起赎.*—<\/b><small>0\.50 份/);
  assert.doesNotMatch(small, /第 [0-9]+ 天|class="planProgress"/);
  const blocked = run(`Object.assign(d.funds[0], {issues:["需核实"],status:"review",reason:"需核实",plans:[]});
    mode="check";lotRows()`);
  assert.match(blocked, /class="planValue".*待核实/);
  assert.doesNotMatch(blocked, /0\.50 份/);
});

test("同时有买入和赎回在途时保留平台核实提示，进度不显示分数", () => {
  const run = dashboard([]);
  run(`d.funds=[{code:"900097",name:"测试债券",days:7,status:"review",
    issues:["需要在天天基金核实"],reason:"需要在天天基金核实",plans:[],
    pending:[{type:"赎回"},{type:"买入"},{type:"买入"}],lots:[{age:2,date:"2026-12-22"}]}]`);
  const html = run("planTable()");
  assert.match(html.replace(/<[^>]*>/g, ""), /买入、赎回在途当前进度：—待核实需要在天天基金核实/);
  assert.doesNotMatch(html, /class="planProgress"|第 2 天|prog ok/);
});

test("存单的锁定进度、预计解锁日和份额核实提示在快照过期后仍然可见", () => {
  const run = dashboard([]);
  run(`
    day="2026-12-21";
    const plan={kind:"wait",day:"2026-12-22",trade:"2026-12-22",confirm:"2026-12-23",
      code:"900005",name:"测试同业存单7天持有期C",qty:200,value:222.22,staged:true,
      parts:[{lot:0,qty:200}]};
    const cd={code:plan.code,name:plan.name,staged:true,days:7,unlockOffset:6,zeroFee:true,
      appCheck:true,available:200,cap:0,eligible:0,freeValue:0,status:"locked",issues:[],
      next:plan.day,plans:[plan],pending:[],fees:[{time:"",rate:"0.00%"}],reason:"锁定中",
      lots:[{date:"2026-12-16",age:6,volume:200,value:222.22,unlock:plan.day,early:plan.day}]};
    d.now=day+"T15:00:00+08:00"; d.stale=true; d.funds=[cd]; d.position={buys:0,sells:0};
    d.calendar=[{day:plan.day,known:true,open:true,events:[plan,
      {code:"000001",name:"测试债券",qty:50,value:50,day:plan.day,trade:"2026-12-23"}
    ]}];
  `);
  const html = run('mode="wait";lotRows()');
  assert.match(html, /12\/16 确认.*class="planProgress">6\/7<.*12\/22 预计可赎.*到期免赎.*¥222\.22.*200\.00 份.*App 核实/);
  assert.doesNotMatch(html, /12\/22 15:00|需在天天基金核实|第 [0-9]+ 天/);
  for (const mode of ["ready", "check"]) assert.doesNotMatch(run('mode="' + mode + '";lotRows()'), /900005/);
  assert.match(run("stats()"), /未来 7 天新增免赎金额.*272\.22/);
  assert.match(run("weekSide()"), /1 只解锁 · 1 只 15:00 后.*272\.22/);
  assert.match(run("calendar()"), /2 只 · 含 1 只解锁.*到期免赎 · 12\/22 受理.*15:00 后提交 · 12\/23 受理/);
  assert.match(run("holdrows()"), /12\/22 预计解锁.*锁定中/);
  const detail = run("details(cd,plan)");
  assert.match(detail, /最短持有 7 天.*确认日算第 1 天.*预计解锁日.*12\/22.*解锁后赎回费率.*0\.00%/);
  assert.doesNotMatch(detail, /本批稳妥提交|现在提交预计受理|现在申请的预计到账日期/);
  const hidden = run('privateMode=true;mode="all";lotRows()+stats()+calendar()+details(cd,plan)');
  assert.doesNotMatch(hidden, /200\.00|222\.22|272\.22|¥/);
});

test("到期但仍需核对时只保留一行估值，不混入今日免赎", () => {
  const run = dashboard([]);
  run(`
    const check={kind:"check",value:123,qty:100,parts:[{lot:0,qty:100}]};
    const cd={code:"900005",name:"测试同业存单",staged:true,status:"review",days:7,
      issues:["核对开放份额"],plans:[check],cap:0,pending:[],fees:[],lots:[
        {age:7,date:"2026-12-12",unlock:day,early:day,volume:100}]};
    d.funds=[cd]; d.stale=false;
  `);
  const all = run("lotRows()");
  assert.equal(all.match(/<button class="row"/g).length, 1);
  assert.doesNotMatch(all, /class="planProgress"|prog ok|第 [0-9]+ 天/);
  assert.match(run('mode="check";lotRows()'), /12\/18 已到期.*App 核实份额.*¥123\.00/);
  assert.doesNotMatch(run('mode="ready";lotRows()'), /900005/);
  assert.match(run("details(cd,check)"), /已到期 · 份额待核对/);
  assert.match(run('cd.issues=[];cd.status="ready";cd.cap=100;check.kind="ready";lotRows()'), /解锁免赎.*12\/18 解锁/);
});

test("盘后可赎分期保留上次估值和 App 核实提醒，未核实的分期不报数", () => {
  const run = dashboard([]);
  run(`
    day="2026-12-21";
    const plan={kind:"check",appEstimate:true,afterHours:true,value:112.34,qty:100,parts:[{lot:0,qty:100}]};
    const cd={code:"900005",name:"测试同业存单",status:"review",days:7,staged:true,appCheck:true,
      zeroFee:true,unlockOffset:6,available:100,cap:0,trade:"2026-12-22",confirm:"2026-12-23",
      issues:["App 核实"],reason:"App 核实",plans:[plan],pending:[],fees:[],
      lots:[{age:6,volume:100,afterHours:true,date:"2026-12-16",early:day,unlock:"2026-12-22"}]};
    d.stale=false;d.funds=[cd];d.calendar=[];d.position={buys:0,sells:0};
  `);
  assert.match(run("stats()"), /当前可免赎估值.*112\.34.*1 只需 App 核实.*未来 7 天新增免赎金额.*0\.00/);
  for (const filter of ["all", "ready", "check"]) {
    const html=run('mode="'+filter+'";lotRows()');
    assert.equal(html.match(/<button class="row"/g).length,1);
    assert.match(html,/盘后预计免赎.*12\/21 15:00 后.*112\.34.*App 核实/);
    assert.doesNotMatch(html,/已到期|解锁免赎/);
  }
  assert.doesNotMatch(run('mode="wait";lotRows()'), /900005/);
  assert.match(run('tab="ready";holdrows()'), /900005.*112\.34.*预计免赎/);
  assert.match(run('details(cd,plan)'), /12\/22 受理.*12\/23 确认.*0\.00%.*合同开放日.*12\/22/);
  assert.doesNotMatch(run('privateMode=true;mode="all";lotRows()+stats()+details(cd,plan)'),/112\.34|100\.00/);
  assert.match(run('privateMode=false;d.stale=true;d.plansAsOf=day+"T15:15:00";stats()'),
    /上次可免赎估值.*112\.34.*1 只需 App 核实/);
  assert.match(run('lotRows()'), /盘后预计免赎.*112\.34.*App 核实/);
  assert.doesNotMatch(run('d.plansAsOf=null;delete plan.appEstimate;stats()'),/112\.34/);
  assert.match(run('lotRows()'), /盘后待核对.*刷新核对份额/);
});

function reconciliationFixture() {
  const run = dashboard([]);
  run(`
    day="2026-12-22";
    const first = {kind:"check",sync:true,canApply:true,value:80.71,qty:80.71,parts:[{lot:0,qty:0.71},{lot:1,qty:80}]};
    const next = {kind:"wait",sync:true,value:90,qty:90,day:"2026-12-24",code:"100001",name:"甲债券",
                  parts:[{lot:2,qty:90}]};
    const syncFund = {code:"100001",name:"甲债券",status:"sync",cap:0,days:7,available:170.71,
      balance:{kind:"sync",total:270.71,deducted:100,remaining:170.71,applied:"2026-12-18",confirmed:day},
      issues:[],reason:"待同步",plans:[first,next],pending:[],fees:[],min:10,
      lots:[{age:8,date:"2026-12-15",volume:0.71},{age:6,date:"2026-12-17",volume:80,early:day},
            {age:2,date:"2026-12-21",volume:90,early:next.day}]};
    const normal = {kind:"wait",qty:120,day:"2026-12-25",value:120,parts:[{lot:0,qty:120}],
                    name:"乙债券",code:"100002",trade:"2026-12-28",arrival:{}};
    const netFund = {code:"100002",name:"乙债券",status:"wait",cap:0,days:7,available:120,
      balance:{kind:"net",total:220,deducted:100,remaining:120},
      issues:[],plans:[normal],fees:[],lots:[{age:1,date:day,volume:120,early:normal.day}],
      pending:[{date:"2026-12-21",type:"赎回",qty:100,value:101.03}]};
    d.stale=false;d.funds=[syncFund,netFund];
    d.calendar=[{day:next.day,events:[],syncEvents:[next],known:true,open:true},
                {day:normal.day,events:[normal],syncEvents:[],known:true,open:true}];
    d.position={buys:0,sells:null,reviewSales:[{date:"2026-12-18",code:syncFund.code,name:syncFund.name}]};
    const drawer={open:false,showModal(){this.open=true;}};
    document.getElementById=()=>drawer;
  `);
  return run;
}

test("列表区分已核实与未来免赎，详情保留尾仓和核对依据，不抬高免赎合计", () => {
  const run = reconciliationFixture();
  const rows=run("lotRows()");
  assert.equal(rows.match(/<button class="row"/g).length,3);
  assert.match(rows,/class="planProgress">7\/7<.*可免赎.*预计赎回费率 0%.*¥80\.71/);
  assert.match(rows,/class="planProgress">4\/7<.*12\/24 15:00 后.*满 7 天免赎.*¥90\.00/);
  assert.match(rows,/class="planProgress">3\/7<.*12\/25 15:00 后.*满 7 天免赎.*¥120\.00/);
  assert.doesNotMatch(run("home()+holdings()+calendar()"),/待同步|已扣在途赎回/);
  assert.match(run("details(syncFund,first)"),/可免赎.*最早 12\/22 15:00 后/);
  assert.match(run("details(syncFund,first)"),/尾仓.*0\.71 份.*列表待同步.*100\.00 份.*170\.71 份/);
  assert.match(run("details(netFund,normal)"),/已扣在途赎回.*220\.00 份.*100\.00 份.*120\.00 份/);
  assert.match(run('mode="ready";lotRows()'),/甲债券.*class="pill ready">可免赎/);
  assert.doesNotMatch(run('lotRows()'),/乙债券|¥90\.00/);
  assert.doesNotMatch(run('mode="check";lotRows()'),/甲债券|乙债券/);
  assert.doesNotMatch(run('mode="wait";lotRows()'),/¥80\.71|class="pill ready"/);
  assert.doesNotMatch(run('tab="review";holdrows()'),/甲债券/);
  assert.match(run('tab="ready";holdrows()'),/甲债券.*class="pill ready">可免赎/);
  assert.match(run("stats()"),/当前可免赎估值.*0\.00.*另 1 只未计入.*未来 7 天新增免赎金额.*120\.00/);
  assert.doesNotMatch(run("stats()+weekSide()"),/80\.71|90\.00|210\.00/);
  assert.match(run("calendar()"),/甲债券.*¥90\.00.*15:00 后 · 单列估值/);
  assert.match(run('d.calendar[0].events.push(normal);calendar()'),/120\.00.*1 只单列/);
  assert.doesNotMatch(run('d.stale=true;mode="all";lotRows()+details(syncFund,first)'),/class="pill ready"|80\.71/);
  assert.match(run('lotRows()'),/请先刷新/);
  assert.doesNotMatch(run('mode="ready";lotRows()+holdrows()'),/甲债券/);
  assert.match(run('d.stale=false;first.canApply=false;mode="check";lotRows()'),/请先核实/);
  assert.doesNotMatch(run('mode="ready";lotRows()+holdrows()'),/甲债券/);
});

test("已核对的单列估值超时后仍单列，未核实的申请仍不计入", () => {
  const run = reconciliationFixture();
  const rows = run('mode=tab="ready";lotRows()+holdrows()');
  assert.equal(run('d.plansAsOf=day+"T15:25:00";d.stale=true;lotRows()+holdrows()'), rows);
  assert.match(run("stats()"), /上次可免赎估值.*0\.00.*另 1 只未计入/);
  assert.doesNotMatch(run("stats()"), /80\.71/);
  assert.match(run("details(syncFund,first)"), /单列估值.*80\.71.*未计入合计/);
  assert.doesNotMatch(run("first.canApply=false;lotRows()+holdrows()"), /甲债券/);
});

test("已知赎回按笔相加，未计入申请能从汇总卡进入核实，金额全缺时不报零", () => {
  const run = reconciliationFixture();
  for(const page of ["stats()","holdings()"]){
    assert.match(run(page),/赎回处理中.*101\.03.*1 笔估值 · 另有 1 笔待核实/);
  }
  assert.match(run('showDetail("insell");drawer.innerHTML'),/乙债券.*101\.03.*另有 1 笔待核实.*甲债券.*列表待同步/);
  assert.match(run('netFund.pending.push({date:day,type:"赎回",qty:null,value:null});stats()'),/101\.03.*另有 2 笔待核实/);
  assert.match(run('netFund.pending.shift();stats()'),/赎回处理中.*<strong>—<\/strong>.*2 笔待核实/);
});

test("免赎核对可逐只查看，过期不报实时通过，隐私模式隐藏份额", () => {
  const run = reconciliationFixture();
  run(`d.audit={funds:2,lots:4,flagged:[]};
    syncFund.audit={remaining:170.71,ready:0,wait:90,small:0,check:80.71,warnings:[],gaps:[]};
    netFund.audit={remaining:120,ready:0,wait:120,small:0,check:0,warnings:[],gaps:[]};
    const nodes={nav:{},tools:{},main:{},drawer};
    document.getElementById=id=>nodes[id];document.querySelector=()=>null;
    d.now="2026-12-22T15:25:00";d.asof=d.now;location.hash="#today";`);
  const home = run("render();nodes.main.innerHTML");
  assert.match(home, /data-do="detail:audit".*免赎对账 · 4 笔已核对/);
  assert.doesNotMatch(home, /auditAlert/);
  const list = run('showDetail("audit");drawer.innerHTML');
  assert.match(list, /2 只基金 · 4 笔剩余买入 · 未发现漏排或重复/);
  assert.match(list, /detail:100001.*等待中 90\.00 份 · 待核实 80\.71 份/);
  assert.match(run('showDetail("100002");drawer.innerHTML'), /免赎份额对账.*批次剩余合计.*120\.00 份.*等待中.*120\.00 份/);
  assert.doesNotMatch(run("privateMode=true;auditList()+auditDetails(syncFund)"), /80\.71|170\.71|120\.00/);
  const stale = run("d.stale=true;auditLink()+auditList()");
  assert.match(stale, /上次记录.*上次同步时的核对结果/);
  assert.doesNotMatch(stale, /未发现漏排或重复|笔已核对/);
  assert.match(run("offline=true;auditLink()+auditDetails(netFund)"), /上次记录.*免赎份额对账/);
});

test("异常首页直接显示原因，差额可查且不会在隐私模式泄露", () => {
  const run = reconciliationFixture();
  run(`d.audit={funds:1,lots:3,flagged:["100001"]};
    syncFund.name="甲债券<测试>";
    syncFund.audit={remaining:170.71,ready:0,wait:0,small:0,check:170.71,failed:true,
      warnings:["剩余批次未完整排期","同一批次份额重复计入"],
      gaps:[{lot:0,difference:0.71},{lot:1,difference:-0.71}]}`);
  const alert = run("auditBanner()+auditList()");
  assert.match(alert, /查看对账明细.*甲债券&lt;测试&gt; 100001.*剩余批次未完整排期.*暂停.*同一批次份额重复计入/);
  assert.doesNotMatch(alert, /<测试>/);
  assert.match(run("auditDetails(syncFund)"), /12\/15 确认 · 漏排 0\.71 份.*12\/17 确认 · 重复计入 0\.71 份/);
  assert.doesNotMatch(run("privateMode=true;auditBanner()+auditList()+auditDetails(syncFund)"),/0\.71|170\.71/);
  assert.match(run('syncFund.audit.warnings=["无法识别赎回费率格式"];syncFund.audit.failed=false;auditBanner()'),
    /无法识别赎回费率格式/);
  assert.doesNotMatch(run("auditBanner()"), /已暂停/);
});

test("部分更新标明待核对代码、完整同步时间和小计，恢复后撤下提示", () => {
  const run = reconciliationFixture();
  run(`
    const nodes = {nav:{},tools:{},main:{},drawer};
    document.getElementById = id => nodes[id];
    document.querySelector = () => null;
    d.now = "2026-12-22T15:26:00";
    d.asof = "2026-12-22T15:25:00";
    d.lastComplete = "2026-12-22T09:40:00";
    d.pendingChecks = ["000003"];
    d.position.reviewSales = [{code:"000003",name:"清仓待核对",date:"2026-12-21"}];
    location.hash = "#today";
  `);
  const html = run("render(); nodes.main.innerHTML");
  assert.match(html, /部分更新 12月22日 15:25.*000003 的赎回仍待核对.*上次完整同步 12月22日 09:40/);
  assert.match(html, /data-do="insell">查看赎回详情.*当前可免赎估值小计.*未来 7 天新增免赎小计/);
  assert.doesNotMatch(html, /已同步 12月22日|实时免赎提示已暂停/);
  assert.match(run('location.hash="#funds";render();nodes.main.innerHTML'), /暂不计算全账户仓位/);
  assert.match(run('showDetail("insell");drawer.innerHTML'), /清仓待核对.*赎回状态待核实/);
  const fresh = run('drawer.open=false;d.pendingChecks=[];render();nodes.main.innerHTML');
  assert.match(fresh, /已同步 12月22日 15:25/);
  assert.doesNotMatch(fresh, /部分更新|上次完整同步|暂不计算全账户仓位/);
});

test("清仓后仍能区分赎回列表延迟和一般状态冲突，不再链接到空持仓", () => {
  const run = reconciliationFixture();
  const html = run(`
    d.position.reviewSales = [
      {date:"2026-12-18",code:"100003",name:"已全额赎回",detailConfirmed:true},
      {date:"2026-12-19",code:"100004",name:"状态不明"}
    ];
    showDetail("insell"); drawer.innerHTML`);
  assert.match(html, /已全额赎回.*详情已确认，列表待同步.*状态不明.*赎回状态待核实/);
  assert.doesNotMatch(html, /data-do="detail:10000[34]"/);
  assert.match(run("stats()"), /101\.03.*另有 2 笔待核实/);
});

test("核对差额具体可见，只有差额的基金不报数，隐私模式隐藏所有新增金额和份额", () => {
  const run = reconciliationFixture();
  const hidden = run('privateMode=true;showDetail("insell");drawer.innerHTML+home()+calendar()+holdings()+details(syncFund,first)+details(netFund,normal)');
  assert.doesNotMatch(hidden,/¥|101\.03|80\.71|90\.00|170\.71|120\.00|100\.00|220\.00|0\.71/);
  const gap = run(`privateMode=false;
    Object.assign(syncFund,{balance:{kind:"gap",field:"available",difference:1.25,expected:170.71,actual:169.46},
      status:"review",issues:["份额不符"],reason:"份额不符",plans:[]});
    lotRows()+details(syncFund)`);
  assert.doesNotMatch(run("lotRows()"), /第 [0-9、]+ 天/);
  assert.match(gap,/乙债券.*¥120\.00.*甲债券.*分批查看.*相差 1\.25 份.*暂不估算/);
  assert.match(gap,/按流水核算.*170\.71 份.*平台可用份额.*169\.46 份/);
  assert.doesNotMatch(run('privateMode=true;lotRows()+details(syncFund)+holdrows()'),/1\.25|170\.71|169\.46/);
  assert.match(run('privateMode=false;syncFund.lots=[];lotRows()'),/批次待核对.*相差 1\.25 份/);
});

test("离线演示每页标明虚构数据，隐藏登录与刷新，并提供独立说明", () => {
  const run = dashboard([]);
  run(`
    const elements = { nav: {}, tools: {}, main: {}, drawer: {showModal() {}} };
    document.getElementById = id => elements[id];
    document.querySelector = () => null;
    view = {demo: true};
    d.asof = d.now = "2026-06-10T10:30:00+08:00";
    render();
  `);
  assert.match(run("elements.main.innerHTML"), /虚构数据 · 模拟时间 2026年6月10日 10:30/);
  assert.match(run("elements.tools.innerHTML"), /离线演示/);
  assert.doesNotMatch(run("elements.tools.innerHTML"), /data-do="(?:refresh|login)"/);
  assert.match(run('showDetail("help"); elements.drawer.innerHTML'), /离线演示说明/);
  assert.doesNotMatch(run("elements.drawer.innerHTML"), /https?:/);
});

test("离线演示只读取一次虚构组合，前后台切换不订阅通知或发起同步", async () => {
  const calls = [];
  const run = dashboard([], {}, {
    async fetch(url) {
      calls.push(url);
      if (url === "/api/events") return {ok: true, status: 204};
      return {ok: true, json: async () => ({
        demo: true, data: {asof: "2026-06-10T10:30:00+08:00", now: "2026-06-10T10:30:00+08:00",
          funds: [], calendar: [], position: {}, coupons: [], couponOmissions: {}}
      })};
    }
  });
  run(`
    const nodes = {nav: {}, tools: {}, main: {}, drawer: {}};
    document.getElementById = id => nodes[id];
    document.querySelector = () => null;
    location.hash = "#today";
  `);
  await run("watch()");
  assert.match(run("nodes.main.innerHTML"), /虚构数据 · 模拟时间/);
  await run("document.hidden=true;events.visibilitychange()");
  await run("document.hidden=false;events.visibilitychange()");
  await run('requestSync("refresh")');
  await run('requestSync("login")');
  assert.deepEqual(calls, ["/api/events", "/api/view"]);
});

test("按授权状态提示操作，不把首次使用误报为过期", () => {
  const run = dashboard([]);
  run(`
    const elements = { nav: {}, tools: {}, main: {}, drawer: { close() {} } };
    document.getElementById = id => elements[id];
    d = null;
    view = {login: true};
    render();
  `);
  assert.match(run("elements.main.innerHTML"), /需要账户授权.*前往授权/);
  assert.doesNotMatch(run("elements.main.innerHTML"), /扫码|过期/);
  assert.doesNotMatch(run("elements.tools.innerHTML"), /data-do="refresh"/);
  assert.doesNotMatch(run("view.busy = true; render(); elements.main.innerHTML"), /data-do="login"/);
  assert.match(run("view = {login:false}; render(); elements.main.innerHTML"), /等待同步/);
  assert.match(run("elements.tools.innerHTML"), /data-do="refresh"/);
});

test("前台只按事件读取持仓，同步进度、时间提示和后台空闲均不重复拉取", async () => {
  let controller, signal, busy = false, loggedOut = false;
  const calls = [], timers = [];
  const run = dashboard([], {}, {
    setInterval() { throw new Error("unexpected interval"); },
    setTimeout(fn, ms) { timers.push(ms); },
    async fetch(url, options) {
      calls.push(url);
      if (url === "/api/events") {
        signal = options.signal;
        return new Response(new ReadableStream({
          start(c) {
            controller = c;
            signal.addEventListener("abort", () => c.close());
          }
        }));
      }
      if (url === "/api/refresh") return {ok:true, status:202};
      assert.equal(url, "/api/view");
      return {ok:true, json:async () => ({
        busy, progress:busy ? "正在连接" : "", login:loggedOut,
        data:loggedOut ? null : {asof:"2026-12-18T10:00:00+08:00", now:"2026-12-18T10:00:00+08:00",
          plansAsOf:"2026-12-18T10:00:00+08:00", funds:[], position:{}, calendar:[], coupons:[], couponOmissions:{}}
      })};
    }
  });
  run(`
    const elements = {nav:{},tools:{},main:{},drawer:{close(){this.open=false}},
      toast:{classList:{add(){},remove(){}}}};
    document.getElementById=id=>elements[id];document.querySelector=()=>null;
    location.hash="#today"; document.hidden=false;
  `);
  const settle = () => new Promise(resolve => setImmediate(resolve));
  const send = async chunk => {
    controller.enqueue(new TextEncoder().encode(chunk));
    await settle();
  };
  const show = () => run('document.hidden=false;events.visibilitychange()');
  const hide = () => run('document.hidden=true;events.visibilitychange()');
  const reads = () => calls.filter(x => x === "/api/view").length;
  const first = show();
  await send('{"vi');
  await send('ew":true}\n');
  assert.equal(reads(), 1);
  await send('\n'.repeat(240) + '{"clock":"2026-12-18T10:20:01+08:00"}\n');
  assert.equal(reads(), 1);
  assert.match(run("elements.main.innerHTML"), /上次更新/);
  assert.deepEqual(timers, []);
  await run('requestSync("refresh")');
  busy = true;
  await send('{"view":true}\n');
  assert.equal(reads(), 2);
  await send('{"progress":"核对份额"}\n{"progress":"准备对账"}\n');
  assert.match(run("elements.main.innerHTML"), /准备对账/);
  assert.equal(reads(), 2);
  busy = false;
  await send('{"view":true}\n');
  assert.equal(reads(), 3);
  assert.doesNotMatch(run("elements.main.innerHTML"), /准备对账/);
  await hide();
  assert.equal(signal.aborted, true);
  await first;
  assert.equal(reads(), 3);
  const second = show();
  await send('{"view":true}\n');
  assert.equal(reads(), 4);
  run('elements.drawer.innerHTML = "历史份额"; elements.drawer.open = true');
  loggedOut = true;
  await send('{"view":true}\n');
  assert.equal(run('d'), null);
  assert.equal(run("elements.drawer.innerHTML"), "");
  assert.match(run("elements.main.innerHTML"), /需要账户授权/);
  await hide();
  await second;
  assert.equal(calls.filter(x=>x==="/api/refresh").length, 1);
  assert.equal(calls.filter(x=>x==="/api/events").length, 2);
  assert.deepEqual(timers, [2900]); // 同步成功提示的自动隐藏
});

test("断流后只重连通知，不重复发起手动同步，隐藏页面取消重试", async () => {
  const calls = [], timers = new Map();
  const run = dashboard([], {}, {
    async fetch(url) { calls.push(url); throw Error("offline"); },
    setTimeout(fn, ms) { timers.set(fn, ms); return fn; },
    clearTimeout(id) { timers.delete(id); }
  });
  run('document.getElementById=()=>({});d=null;document.hidden=false');
  await run('requestSync("refresh")');
  await new Promise(resolve=>setImmediate(resolve));
  assert.deepEqual(calls, ["/api/refresh","/api/events"]);
  assert.deepEqual([...timers.values()], [3000]);
  await run("document.hidden=true;events.visibilitychange()");
  assert.equal(timers.size, 0);
});
