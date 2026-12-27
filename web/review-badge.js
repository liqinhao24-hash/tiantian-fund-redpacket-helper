(() => {
  const banner = document.getElementById('reviewNotice');
  const token = document.querySelector('meta[name=local-key]').content;
  async function refresh() {
    if(document.hidden) return;
    let message = '';
    try {
      const r = await fetch('/api/reviews/status',{headers:{'X-Fund-Day':token},cache:'no-store'});
      if(!r.ok) throw Error();
      const state = await r.json();
      if(!state.demo) {
        if(state.issues.length) message = '安全检查有异常，请到安全中心查看';
        else if(state.items.length) message = '发现 '+state.items.length+' 个业务包新版，未自动安装。查看审核结果';
      }
    } catch { message = '暂时无法读取安全检查结果，前往安全中心'; }
    banner.textContent = message ? message + ' →' : '';
    banner.hidden = !message;
  }
  refresh();
  setInterval(refresh,60000);
  document.addEventListener('visibilitychange',refresh);
})();
