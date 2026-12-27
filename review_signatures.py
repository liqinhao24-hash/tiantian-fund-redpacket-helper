"""Validate a complete signed catalog against a pinned project identity. No installation."""
import base64
import hashlib
import http.client
import json
from pathlib import Path
import re
import ssl
import subprocess
import unicodedata
from urllib.parse import urlsplit

LIMIT = 128 * 1024
TRUST = Path(__file__).resolve().parent / "guard/review-trust.json"
CHECK = """
const c=require('node:crypto'), fs=require('node:fs');
const {key,payload,signature}=JSON.parse(fs.readFileSync(0,'utf8'));
const pk=c.createPublicKey({key:Buffer.from(key,'base64'),type:'spki',format:'der'});
if (pk.asymmetricKeyType !== 'ed25519' ||
    !c.verify(null,Buffer.from(payload,'base64'),pk,Buffer.from(signature,'base64'))) process.exit(1);
"""


def require(ok):
    if not ok:
        raise ValueError("审核报告不符合要求")


def unique(pairs):
    require(len(dict(pairs)) == len(pairs))
    return dict(pairs)


def decode(data):
    return json.loads(data, object_pairs_hook=unique)


def verify_node(key, payload, signature):
    import gate
    gate.verify_app()
    gate.verify_vendor()
    result = subprocess.run(
        [str(gate.NODE), "--permission", "-e", CHECK],
        input=json.dumps(dict(key=key,payload=payload,signature=signature)).encode(),
        cwd=gate.GUARD, env=gate.ENV, capture_output=True, timeout=10,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    require(result.returncode == 0)


def read_catalog(envelope, key, now, prior=None):
    require(isinstance(envelope, dict) and set(envelope) == {"payload","signature"})
    body, sig = envelope["payload"], envelope["signature"]
    require(isinstance(body,str) and 0 < len(body) <= 120000 and isinstance(sig,str) and len(sig) == 88)
    require(len(base64.b64decode(sig, validate=True)) == 64)
    raw = base64.b64decode(body, validate=True)
    verify_node(key, body, sig)
    value = decode(raw)
    require(set(value) == {"type","sequence","issued","expires","reports"}
            and value["type"] == "fundday-reviews/v1")
    seq, issued, end = (value[k] for k in ("sequence","issued","expires"))
    require(all(type(x) is int for x in (seq,issued,end)) and 0 < seq < 2**53
            and issued <= now < end <= issued + 30*86400)
    stamp = hashlib.sha256(raw).hexdigest()
    if prior:
        require(seq > prior["sequence"] or (seq == prior["sequence"] and stamp == prior["stamp"]))
    require(isinstance(value["reports"],list) and len(value["reports"]) <= 100)
    records = {}
    for row in value["reports"]:
        require(set(row) == {"name","from","version","sha256","manifest","verdict","note"}
                and all(isinstance(x,str) for x in row.values()))
        require(re.fullmatch("[A-Z0-9_]{1,96}",row["name"]) and all(
            re.fullmatch(r"[0-9]{1,6}(\.[0-9]{1,6}){2}", row[k]) for k in ("from","version")))
        require(all(re.fullmatch("[0-9a-f]{64}",row[k]) for k in ("sha256","manifest")))
        ident = (row["name"],row["from"],row["version"])
        require(ident not in records and row["verdict"] in ("low","hold","block")
                and 0 < len(row["note"].strip()) <= 400
                and not any(unicodedata.category(c) in ("Cf","Cc") for c in row["note"]))
        records[ident] = row
    return dict(sequence=seq,stamp=stamp,issued=issued,expires=end), records


def download(url):
    # Only a maintainer-pinned HTTPS file. Never accept an address from the client or a report.
    require(re.fullmatch(r"https://[A-Za-z0-9.-]+/[a-zA-Z0-9_./~-]+\.json",url)
            and ".." not in url)
    dest = urlsplit(url)
    conn = http.client.HTTPSConnection(dest.hostname,timeout=12,context=ssl.create_default_context())
    try:
        conn.request("GET",dest.path)
        with conn.getresponse() as response:
            require(response.status == 200)
            data = response.read(LIMIT+1)
            require(len(data) <= LIMIT)
            return decode(data)
    finally:
        conn.close()
