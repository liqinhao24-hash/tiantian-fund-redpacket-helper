// Maintainer workstation only. No network operations, no files from a fund account.
'use strict';
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const [cmd, input, output] = process.argv.slice(2);
const home = path.join(os.homedir(), '.fundday-maintainer');
const secret = path.join(home,'review-key.pem');
const out = (file, value) => fs.writeFileSync(file, JSON.stringify(value,null,2)+'\n',{flag:'wx',mode:0o600});
const ensure = ok => { if (!ok) throw Error('参数、签名身份或审核资料不符合要求'); };
const publicId = key => crypto.createPublicKey(key).export({type:'spki',format:'der'}).toString('base64');
if (cmd === 'init' && input && !output) {
  ensure(!fs.existsSync(input) && !fs.existsSync(secret));
  fs.mkdirSync(home, {recursive:true,mode:0o700});
  ensure(!fs.lstatSync(home).isSymbolicLink() && (process.platform==='win32' || !(fs.statSync(home).mode & 0o077)));
  const {privateKey} = crypto.generateKeyPairSync('ed25519');
  fs.writeFileSync(secret,privateKey.export({type:'pkcs8',format:'pem'}),{flag:'wx',mode:0o600});
  out(input,{publicKey:publicId(privateKey),feed:""});
  console.log('已创建项目签名身份。仅分发公钥配置，私钥需单独离线备份。');
} else if (cmd==='sign' && input && output) {
  const trust = JSON.parse(fs.readFileSync(path.join(__dirname,'../guard/review-trust.json')));
  ensure(fs.lstatSync(secret).isFile() && (process.platform==='win32' || !(fs.statSync(secret).mode & 0o077)));
  const key = crypto.createPrivateKey(fs.readFileSync(secret));
  ensure(publicId(key)===trust.publicKey && key.asymmetricKeyType==='ed25519');
  const {sequence, days, reports} = JSON.parse(fs.readFileSync(input));
  ensure(Number.isSafeInteger(sequence) && sequence>0 && Number.isInteger(days) && days>=1 && days<=30);
  ensure(Array.isArray(reports) && reports.length<=100);
  const seen=new Set();
  for(const row of reports) {
    const {name,from,version,sha256,manifest,verdict,note}=row;
    ensure(Object.keys(row).sort().join(',')==='from,manifest,name,note,sha256,verdict,version');
    ensure([name,from,version,sha256,manifest,verdict,note].every(x=>typeof x==='string'));
    ensure(/^[A-Z0-9_]{1,96}$/.test(name) && [from,version].every(x=>/^\d{1,6}(\.\d{1,6}){2}$/.test(x)));
    ensure([sha256,manifest].every(x=>/^[0-9a-f]{64}$/.test(x)) && !seen.has([name,from,version].join('/')));
    seen.add([name,from,version].join('/'));
    ensure(['low','hold','block'].includes(verdict) && note.trim() && note.length<=400 && !/[\p{Cc}\p{Cf}]/u.test(note));
  }
  const now = Math.floor(Date.now()/1000);
  const body = Buffer.from(JSON.stringify({type:'fundday-reviews/v1',sequence,issued:now,expires:now+86400*days,reports}));
  ensure(body.length<=90000);
  out(output,{payload:body.toString('base64'),signature:crypto.sign(null,body,key).toString('base64')});
  console.log('已签名，未上传。请复核完整报告集合和递增序号后再分发。');
} else {
  console.error('node maintainer/review-sign.cjs init 新公钥配置路径 | sign 已审核清单路径 新签名报告路径');
  process.exitCode=1;
}
