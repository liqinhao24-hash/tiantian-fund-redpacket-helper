// Preloaded only in the isolated, verified Windows CLI. No command interpreter.
'use strict';
const fs = require('node:fs');
const children = require('node:child_process');
const http = require('node:http');
const { Readable } = require('node:stream');
const { syncBuiltinESMExports } = require('node:module');
const { EventEmitter } = require('node:events');

function exchange(message) {
  const request = Buffer.from(JSON.stringify(message) + '\n');
  let offset = 0;
  while (offset < request.length) {
    const n = fs.writeSync(1, request, offset, request.length - offset);
    if (!n) throw Error('pipe closed');
    offset += n;
  }
  const chunks = [];
  let total = 0;
  for (;;) {
    const chunk = Buffer.allocUnsafe(65536);
    const n = fs.readSync(0, chunk, 0, chunk.length, null);
    if (!n || (total += n) > 32 * 1024 * 1024) throw Error('pipe closed');
    chunks.push(chunk.subarray(0, n));
    if (chunk[n - 1] === 10) break;
  }
  const response = JSON.parse(Buffer.concat(chunks).toString('utf8'));
  if (!response.ok) throw Error('request denied');
  return response.data;
}

for (const name of ['stdout', 'stderr']) {
  process[name].write = (text, encoding, callback) => {
    exchange({op:'output', name, text:String(text)});
    const done = typeof encoding === 'function' ? encoding : callback;
    if (done) process.nextTick(done);
    return true;
  };
}

globalThis.fetch = async (url, options = {}) => {
  const result = exchange({
    op:'https', url:String(url), method:options.method || 'GET',
    headers:options.headers || {}, body:Buffer.from(options.body || '').toString('base64'),
  });
  return new Response(result.status === 204 ? null : Buffer.from(result.body, 'base64'),
                      {status:result.status});
};

// The parent validates the origin, state and body before handing the single POST
// to the official callback handler. The container itself cannot open a socket.
let onCallback = null;
http.createServer = (handler) => {
  const server = new EventEmitter();
  server.listen = (port, host) => {
    if (port !== 8765 || host !== '127.0.0.1' || onCallback) throw Error('invalid callback');
    onCallback = handler;
    return server;
  };
  server.close = () => { onCallback = null; };
  return server;
};
children.spawnSync = (program, args, options = {}) => {
  if (program.toLowerCase().split(/[\\/]/).pop() !== 'powershell.exe') throw Error('denied');
  const url = options.env?.TTSKILL_OPEN_BROWSER_URL;
  if (url && onCallback) {
    const body = exchange({op:'callback', url});
    const request = Readable.from([Buffer.from(JSON.stringify(body))]);
    request.method = 'POST';
    request.url = new URL(new URL(url).searchParams.get('callback_url')).href;
    onCallback(request, {writeHead() {}, end() {}});
    return {status:0};
  }
  const script = args.at(-1);
  const action = script.includes('::Unprotect(') ? 'unprotect' :
                 script.includes('::Protect(') ? 'protect' : null;
  if (!action || typeof options.input !== 'string') throw Error('denied');
  return {status:0, stdout:exchange({op:action, input:options.input}), stderr:''};
};
syncBuiltinESMExports();
