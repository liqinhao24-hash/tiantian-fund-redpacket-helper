// Transport only. macOS independently denies direct file, subprocess and network access.
'use strict';
const fs = require('node:fs');
const children = require('node:child_process');
const { syncBuiltinESMExports } = require('node:module');
const [write, read] = process.env.FUND_CHANNEL.split(',').map(Number);

function exchange(message) {
  const request = Buffer.from(JSON.stringify(message) + '\n');
  let sent = 0;
  while (sent < request.length) sent += fs.writeSync(write, request, sent, request.length - sent);
  const parts = [];
  let total = 0;
  for (;;) {
    const buf = Buffer.allocUnsafe(65536);
    const n = fs.readSync(read, buf, 0, buf.length, null);
    if (!n || (total += n) > 32 * 1024 * 1024) throw Error('安全通道不可用');
    parts.push(buf.subarray(0,n));
    if (buf[n - 1] === 10) break;
  }
  const response = JSON.parse(Buffer.concat(parts).toString('utf8'));
  if (!response.ok) throw Error('本机保护已阻止请求，或指定服务无法连接');
  return response.data;
}

globalThis.fetch = async (url, options = {}) => {
  const {status, body} = exchange({
    op:'https', url:String(url), method:options.method || 'GET',
    headers:options.headers || {}, body:Buffer.from(options.body || '').toString('base64'),
  });
  return new Response(status === 204 ? null : Buffer.from(body, 'base64'), {status});
};

children.spawnSync = (program, args) => {
  if (program === 'security' || program === 'open')
    return exchange({op:program, args});
  throw Error('该操作需要额外的程序执行权限，已停止');
};
syncBuiltinESMExports();
