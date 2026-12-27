"use strict";
(() => {
  const $ = id => document.getElementById(id);
  const token = document.querySelector("meta[name=local-key]").content;
  const dark = matchMedia("(prefers-color-scheme: dark)");
  function theme() {
    let pref;
    try { pref = localStorage.getItem("theme"); } catch {}
    document.documentElement.dataset.theme =
      pref === "dark" || (pref !== "light" && dark.matches) ? "dark" : "light";
  }
  theme();
  dark.addEventListener("change",theme);
  const el = (tag, value, cls) => {
    const node = document.createElement(tag);
    if (value !== undefined) node.textContent = value;
    if (cls) node.className = cls;
    return node;
  };
  const fmt = new Intl.DateTimeFormat("zh-CN", { timeZone:"Asia/Shanghai", month:"2-digit",
    day:"2-digit", hour:"2-digit", minute:"2-digit", hourCycle:"h23" });
  const date = n => n ? fmt.format(n * 1000) : "尚未检查";
  let state, busy = false, timer;
  function notify(msg, ok=false) {
    $("message").className = ok ? "ok" : "";
    $("message").textContent = msg;
    $("message").hidden = !msg;
    if (msg) $("message").scrollIntoView({block:"nearest"});
  }
  function itemView(item, enabled, opened) {
    const row = el("div", undefined, "sc-item");
    const label = {pending:"等待审核", hold:"暂缓更新", block:"已拦截", low:"已审核 · 低风险"};
    const title = el("div", undefined, "sc-name");
    title.append(el("h3", item.name),
      el("span", item.approved ? "已同意 · 未安装" : label[item.verdict], "sc-badge " + item.verdict));
    row.append(title, el("p", item.from + "  →  " + item.version, "sc-version"), el("p",item.note));
    const marks = [...(item.scripts ? ["脚本或权限"] : []), ...item.flags];
    if (marks.length || item.hosts.length)
      row.append(el("p", "复核线索 · " + [...marks, ...(item.hosts.length ? ["新增域名"] : [])].join("、"),"sc-fine"));
    const details = el("details"), fields = el("dl");
    details.dataset.id = item.id;
    details.open = opened.has(item.id);
    details.append(el("summary", "变更与指纹"),fields);
    for (const [name, value] of [
      ["变更文件", item.files.join("、") + (item.moreFiles ? " 等，另有 " + item.moreFiles + " 个文件" : "") || (item.failed ? "未能核对" : "未发现内容差异")],
      ["新增域名线索", item.hosts.join("、") + (item.moreHosts ? " 等，另有 " + item.moreHosts + " 个域名" : "") || (item.failed ? "未能核对" : "未发现")],
      ["本机文件包 SHA-256",item.previous],
      ["新版文件包 SHA-256",item.sha256],
      ["新版清单 SHA-256",item.manifest || "未能核对"]
    ]) if (value) fields.append(el("dt", name),el("dd",value));
    row.append(details);
    if (item.verdict === "low" && enabled) {
      const btn = el("button",item.approved ? "撤回同意" : "同意此版本", item.approved ? "" : "sc-action");
      btn.onclick = () => {
        const action = item.approved ? "revoke" : "approve";
        const question = item.approved ? "撤回对这个版本的同意？" : "同意更新到以下版本？本次只记录同意，不会自动安装。";
        if (confirm([question,item.name + "  " + item.from + " → " + item.version,
              "SHA-256  " + item.sha256, "清单  " + item.manifest].join("\n\n")))
          request(action,{id:item.id});
      };
      row.append(btn,el("p",item.approved ? "已于 " + date(item.approved) + " 记录同意，尚未安装。" :
        "只记录本次同意。安装需另行处理。","sc-fine"));
    }
    return row;
  }
  function render(s) {
    state = s;
    const enabled = !s.demo && !s.running;
    const n = s.items.length, errors = s.issues.length, report = s.catalog;
    $("mode").textContent = s.demo ? "离线演示 · 全部为虚构数据" : "本机检查 · 自动安装已关闭";
    $("copy").disabled = false;
    $("check").disabled = !enabled;
    $("import").disabled = !enabled;
    $("export").disabled = !enabled || !n;
    $("check").textContent = s.running ? "检查中…" : "立即检查";
    $("summary").textContent = s.running ? "正在比对业务包" : errors ? "检查有异常，已暂停确认" :
      !s.last ? "等待首次检查" : n ? "发现 " + n + " 个业务包新版" : "本次检查未发现新版";
    $("advice").textContent = s.demo ? "仅展示示例，不联网检查、不接受操作。" :
      errors ? "请查看下方异常记录。问题解决前，请保留当前版本。" :
      s.running ? "可关闭页面，后台会继续检查。下方显示上一次的结果。" :
      n ? "没有自动安装。请按下方每个业务包的审核建议处理。" :
      "无需操作。即使平台要求升级，也会先通知你。";
    $("count").textContent = s.total ? s.checked + " / " + s.total : "—";
    $("last").textContent = date(s.last);
    $("next").textContent = s.demo ? "仅演示" : date(s.next);
    $("total").textContent = n + " 个新版";
    $("issues").hidden = !errors;
    $("issues").replaceChildren(...s.issues.map(t => el("p",t)));
    const old = new Set([...$("items").querySelectorAll("details[open]")].map(d => d.dataset.id));
    $("items").replaceChildren(...s.items.map(it => itemView(it, enabled && !errors, old)));
    if (!n) $("items").append(el("p",errors || !s.last ? "暂无完整结果，请等待检查完成。" :
      "已检查的业务包均为当前版本。","sc-empty"));
    $("catalog").textContent = report.sequence ?
      "本机报告 #" + report.sequence + " · 到期时间 " + date(report.expires) :
      "尚未收到有效报告。未审核的新版会保持等待状态。";
    $("source").textContent = (s.online ? "每天从项目指定地址获取报告。" : "当前通过本地文件导入报告。") +
      "导出资料只含业务包版本、指纹和变更线索，可交给你选择的智能体复核。";
    $("historyCount").textContent = "最近 " + s.history.length + " 次";
    $("history").replaceChildren(...s.history.map(entry => {
      const line = el("div",undefined,"sc-line");
      line.append(el("span",date(entry.at)),el("span","比对 " + entry.count + " · 新版 " +
        entry.found + " · 异常 " + entry.issues));
      return line;
    }));
  }
  async function request(action="status", body={}) {
    if (busy) return;
    busy = true;
    clearTimeout(timer);
    const get = action === "status";
    if (!get) {
      notify(action === "approve" ? "正在重新核对该版本的文件和审核报告…" : "");
      document.querySelectorAll(".sc button").forEach(node => node.disabled = true);
    }
    try {
      const headers = {"X-Fund-Day":token, "Content-Type":"application/json"};
      const res = await fetch("/api/reviews/" + action,
        {method:get ? "GET" : "POST", headers, cache:"no-store", body:get ? undefined : JSON.stringify(body)});
      if (!res.ok) throw Error();
      const result = await res.json();
      if (!get || JSON.stringify(state) !== JSON.stringify(result)) render(result);
      if (!get) notify({check:result.running ? "已开始检查，结果将自动刷新。" : "刚刚检查过，请稍后再试。",
        import:"报告已通过验签，已重新核对适用版本。",approve:"已记录对该版本的同意，尚未安装。",
        revoke:"已撤回同意。"}[action],true);
      else if ($("message").dataset.retry || (!result.running && $("message").textContent.startsWith("已开始检查"))) {
        delete $("message").dataset.retry;
        notify("");
      }
    } catch {
      if (get) {
        $("summary").textContent = "暂时无法读取检查结果";
        $("advice").textContent = "请刷新页面或确认本机服务已启动。";
        $("message").dataset.retry = "1";
        document.querySelectorAll(".sc button").forEach(node => node.disabled = true);
        state = undefined;
      }
      if (!get) state = undefined;
      notify(action === "import" ? "未导入。请检查签名、有效期和报告序号。" :
        get ? "未能连接安全中心，操作已暂停。" : "未能确认操作结果。请刷新并重新检查版本和指纹。");
    } finally {
      busy = false;
      timer = setTimeout(() => request(), !state || state.running ? 2500 : 30000);
    }
  }
  $("copy").onclick = async () => {
    try {
      await navigator.clipboard.writeText($("promptText").textContent);
      $("copy").textContent = "已复制";
    } catch {
      const selection = getSelection();
      const range = document.createRange();
      range.selectNodeContents($("promptText"));
      selection.removeAllRanges();
      selection.addRange(range);
      $("copy").textContent = "已选中，请手动复制";
    }
  };
  $("check").onclick = () => request("check");
  $("import").onclick = () => $("file").click();
  $("file").onchange = async () => {
    const file = $("file").files[0];
    $("file").value = "";
    if (!file) return;
    try {
      if (file.size > 131072) throw Error();
      const data = JSON.parse(await file.text());
      if (!data || !data.signature || !data.payload) throw Error();
      await request("import",data);
    } catch { notify("请选择不超过 128 KB 的签名报告 JSON 文件。"); }
  };
  $("export").onclick = () => {
    if (!state || state.demo || !state.items.length) return;
    const packages = state.items.map(({name,from,version,previous,sha256,manifest,files,moreFiles,scripts,flags,hosts,moreHosts,failed}) =>
      ({name,from,version,previous,sha256,manifest,files,moreFiles,scripts,flags,hosts,moreHosts,failed}));
    const data = JSON.stringify({type:"fundday-review-input/v1",packages},null,2);
    const url = URL.createObjectURL(new Blob([data],{type:"application/json"}));
    const link = el("a");
    link.href = url;
    link.download = "fundday-review-input.json";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url),5000);
  };
  request();
})();
