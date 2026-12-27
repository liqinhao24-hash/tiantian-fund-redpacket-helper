"""Read-only public release check. No ttskill execution, credentials or installation."""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path

import skill_guard as guard
import gate

SKILLS = guard.SKILLS
API = "https://skills-api.tiantianfunds.com/ai-smart-skill-service/openapi/skill-package/resolve"
CDN = "https://skills.tiantianfunds.com/ttskill/packages"


def require(condition, msg):
    if not condition:
        raise guard.Incompatible(msg)


def get(url, limit=131072):
    # Only fixed HTTPS endpoints, no cookies, .curlrc, redirects or account API.
    require(re.fullmatch(re.escape(API) + r"\?env=prod&skill_id=[A-Z0-9_]{1,96}", url)
            or re.fullmatch(re.escape(CDN) + r"/[A-Z0-9_]{1,96}/[0-9]{1,6}(?:\.[0-9]{1,6}){2}/package(?:\.zip|-manifest\.json)", url),
            "未登记的发布地址")
    if gate.WINDOWS:
        import http.client
        import ssl
        from urllib.parse import urlsplit
        target = urlsplit(url)
        conn = http.client.HTTPSConnection(target.hostname, timeout=12, context=ssl.create_default_context())
        try:
            conn.request("GET", target.path + ("?" + target.query if target.query else ""))
            with conn.getresponse() as response:
                require(response.status == 200, "公开文件不可用或发生跳转")
                content = response.read(limit + 1)
                require(len(content) <= limit, "公开文件过大")
                return content
        finally:
            conn.close()
    raw = subprocess.check_output(
        ["/usr/bin/curl", "-q", "--noproxy", "*", "--proto", "=https", "--connect-timeout", "5",
         "--max-time", "12", "--max-filesize", str(limit), "--fail", "--silent",
         "--write-out", "%{http_code}", url], timeout=15, env=gate.ENV,
    )
    require(raw[-3:] == b"200" and len(raw) <= limit + 3, "公开文件不可用或发生跳转")
    return raw[:-3]


def version(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){2}", value),
            "版本号无法核对")
    return tuple(int(n) for n in value.split("."))


def compare(name, entry, old, old_meta, diff=False):
    response = json.loads(get(f"{API}?env=prod&skill_id={name}"))
    require(response["code"] == 0, "未取得正式发布信息")
    current = response["data"]
    require(current["skill_id"] == name and current["package_name"] == entry["package_name"]
            and current["env"] == "prod" and current["status"] == "enabled", "发布信息变化")
    latest, sha = current["version"], current["sha256"]
    require(re.fullmatch("[0-9a-f]{64}", sha), "指纹格式异常")
    info = {"包名": name, "本机": entry["version"], "发布版": latest,
            "本机 SHA256": entry["sha256"], "发布版 SHA256": sha}
    new, previous = version(latest), version(entry["version"])
    if new == previous and latest == entry["version"]:
        require(sha == entry["sha256"] and sorted(current["files"]) == sorted(old)
                and current["size_bytes"] == entry["size_bytes"], "同版本发布信息变化，暂停更新")
        return None
    require(new > previous, "发布版本回退或版本号异常")
    try:
        url = f"{CDN}/{name}/{latest}"
        require(0 < current["size_bytes"] <= guard.MAX_PACKAGE, "包大小异常")
        # Ignore URLs supplied by the service and keep all bytes in memory.
        blob = get(f"{url}/package.zip", guard.MAX_PACKAGE)
        require(len(blob) == current["size_bytes"], "大小不符")
        files = guard.archive_files(blob, sha)
        manifest = get(f"{url}/package-manifest.json")
        meta = json.loads(manifest)
        require(all(meta[k] == current[k] for k in ("skill_id", "version", "package_name", "sha256", "files"))
                and sorted(files) == sorted(meta["files"]), "发布清单与包内容不符")
        changed = sorted(k for k in old.keys() | files.keys() if old.get(k) != files.get(k))
        scripts = any(k.startswith("scripts/") or not k.endswith((".md", ".json")) for k in changed)
        permissions = any(old_meta.get(k) != meta.get(k) for k in ("scripts", "permissions"))
        flags = {"联网": r"https?://|请求接口|联网|上传|fetch\(",
                 "交易动作": r"申购|赎回|下单|撤单|银行卡|submit|purchase|redeem",
                 "本地资料": r"本地|凭证|文件|钥匙串|keychain|readFile|open\("}
        # Scan changed files, including removals, without running a quadratic text diff.
        changes = "\n".join(content.get(k, b"").decode("utf8", "replace")
                            for k in changed for content in (old, files))
        hosts = set()
        for key in changed:
            new_text = files.get(key, b"").decode("utf8", "replace")
            old_text = old.get(key, b"").decode("utf8", "replace")
            pattern = r"https?://([a-zA-Z0-9.-]{1,253})"
            hosts.update(set(re.findall(pattern,new_text)) - set(re.findall(pattern,old_text)))
        info.update({
            "新增域名线索": sorted(hosts)[:30], "未显示域名数":max(0,len(hosts)-30),
            "变更文件": changed,
            "涉及脚本或权限": scripts or permissions,
            "变更文件关键词（仍须人工复核）": [k for k, pattern in flags.items() if re.search(pattern, changes, re.I)],
            "清单指纹": hashlib.sha256(manifest).hexdigest(),
            "结论": "尚未安装。须复核内容和来源，等待用户明确同意。",
        })
        if diff:
            # Only display untrusted text as quoted JSON data.
            def lines(raw):
                require(len(raw) <= 512 * 1024 and raw.count(b"\n") <= 8000, "差异过大，需单独核对")
                return raw.decode("utf-8").splitlines()
            info["内容差异"] = {
                k: list(difflib.unified_diff(lines(old.get(k, b"")), lines(files.get(k, b"")), n=2))
                for k in changed
            }
            info["脚本清单"] = [old_meta.get("scripts"), meta.get("scripts")]
            info["权限清单"] = [old_meta.get("permissions"), meta.get("permissions")]
    except Exception as exc:
        info["异常"] = str(exc) if isinstance(exc, guard.Incompatible) else type(exc).__name__
        info["结论"] = "发现新版但检查未完成，不安装。"
    return info


def inspect(only=None, *, details=True):
    require(only is None or only in guard.REVIEWED, "仅检查助手依赖的四个业务包")
    index = SKILLS / "index.json"
    require(index.resolve() == index, "安装清单路径异常")
    entries = json.loads(index.read_bytes())["skills"]
    issues, updates = [], []
    try:
        gate.verify_app()
        gate.verify_vendor()
        if not gate.WINDOWS and not Path("/usr/bin/sandbox-exec").is_file():
            issues.append("本机隔离工具不可用。")
    except Exception:
        issues.append("请核查 CLI 入口、官方程序或看板文件。未执行任何业务包。")
    checked = 0
    for name in ([only] if only else sorted(guard.REVIEWED)):
        try:
            matches = [e for e in entries if e.get("skill_id") == name]
            require(len(matches) == 1, "本机安装信息缺失或重复")
            entry = matches[0]
            old, meta = guard.check_package(name, entry, SKILLS)
            info = compare(name, entry, old, meta, diff=bool(only) and details)
            if info:
                updates.append(info)
                if "异常" in info:
                    issues.append(f"{name} 新版检查未完成")
            checked += 1
        except Exception as exc:
            reason = str(exc) if isinstance(exc, guard.Incompatible) else type(exc).__name__
            issues.append(f"{name} 核对失败，{reason}")
        if not only:
            time.sleep(0.2)
    return {"已比对": checked, "新版": updates, "异常": issues, "安装数": 0,
            "应比对": 1 if only else len(guard.REVIEWED)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="仅检查已登记的业务包，不安装任何版本")
    parser.add_argument("--diff", metavar="包名", help="只检查一个业务包并显示新版文本差异")
    try:
        report = inspect(parser.parse_args().diff)
    except Exception as exc:
        reason = str(exc) if isinstance(exc, guard.Incompatible) else "无法读取已安装的业务包信息"
        report = {"已比对": 0, "新版": [], "异常": [reason], "安装数": 0}
    output = json.dumps(report, ensure_ascii=False, indent=2)
    # Keep remote control/formatting characters inert even in a terminal.
    print(re.sub(r"[\x7f-\x9f\u202a-\u202e\u2066-\u2069]", lambda m: ascii(m[0])[1:-1], output))
    raise SystemExit(1 if report["异常"] else 0)
