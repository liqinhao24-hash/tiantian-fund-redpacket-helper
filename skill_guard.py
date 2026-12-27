"""Offline compatibility checks for the dashboard's read-only requests."""

import hashlib
import io
import json
import re
import stat
import subprocess
import threading
import zipfile
from datetime import date
from pathlib import Path
import channel
from paths import DATA, WINDOWS

ALLOWED = {
    "TRADE_QUERY": ("trade_list", "trade_detail", "cash_calendar"),
    "ACCOUNT_HOLDING": ("holding_list", "holding_total"),
    "TTFUND_BASE_INFOS": ("query",),
    "TTFUND_AI_FUND_TRADE": ("fund_shares",),
}
CLI_VERSION = "0.1.2"
# Reviewed prod installation: (version, package SHA-256, SKILL.md SHA-256).
# Never learn a new baseline automatically from an unreviewed upgrade.
REVIEWED = {
    "TRADE_QUERY": (
        "1.1.0",
        "2efd18fa05ff5514496a44537102630efb64c45b7279dfcb5b8eac42dd82f840",
        "246d95f216409d8ee5934e84823a591f2070e1daefe4b92022f4e613d900caff",
    ),
    "ACCOUNT_HOLDING": (
        "1.2.7",
        "d5d345dca60609f51cd6d83a54e882ab1e89577bb6428e503d73d2ed7e8ea057",
        "87f407e26acdbf77a2e551bd5f08cba0434e357027ef60d5b96dcdb0e9dd0416",
    ),
    "TTFUND_BASE_INFOS": (
        "1.3.8",
        "6f755b9403a75788158e35a3564405418d25b22c306fe58e85efeca7c2fe4783",
        "92cdc97f9731abaaa179af7496e9fff4f74f2b5f09606ce690308211c9a28116",
    ),
    "TTFUND_AI_FUND_TRADE": (
        "0.27.24",
        "24f2ce61f623f5450aeb40f2903305222835672bdf74a0f8f0757e4b247f3fc8",
        "cb5cb10d92b576bfb0b5b5d74c685f2fd3d33aecb33cfac6d307da6768e7eac9",
    ),
}


# Only the four supported release manifests. No per-machine inventory.
MANIFEST_SHA256 = {
    "ACCOUNT_HOLDING": "b9ce874afbf383fa51c0dee00225bd34e3474b4d705349a8ecff690608f878b8",
    "TRADE_QUERY": "aa16f135d2f7dc7ecaa34a5506e05dc85c7cc29522143fbefa065f5567241f32",
    "TTFUND_AI_FUND_TRADE": "c93bca788501746989fba77dc49bcd7ebe611e360b8c5bff11b045f1e46604f1",
    "TTFUND_BASE_INFOS": "6eed021727678e1e403f98a017b10bb4cdea48fbbf2a3dc3429b2e3b9e7f8f45"
}


class Incompatible(Exception):
    pass


_pending = set()
_lock = threading.Lock()


def pending_updates():
    with _lock:
        return sorted(_pending)


def check_update_response(skill, result, stderr):
    """No untrusted server text or URL is forwarded to the dashboard."""
    result = result if isinstance(result, dict) else {}
    sections = [r for r in (result, result.get("data"), result.get("detail")) if isinstance(r, dict)]
    if any(s.get("auto_update") for s in sections):
        raise Incompatible(f"{skill} 返回了非预期的自动更新记录，已停止同步，请核查本机版本。")
    messages = [str(s.get(k, "")) for s in sections for k in ("message", "error", "detail")
                if isinstance(s.get(k), str)]
    required = any(s.get("code") == "skill_version_required" or s.get("skill_version_required")
                   for s in sections) or re.search(
        r"skill_version_required|请升级到最新版本|低于最新版本|版本信息无效|未携带版本信息",
        "\n".join([stderr, *messages]),
    )
    outdated = any(isinstance(s.get("version_info"), dict)
                   and s["version_info"].get("is_outdated") is True for s in sections)
    if required or outdated:
        with _lock:
            _pending.add(skill)
    if required:
        raise Incompatible(f"{skill} 要求升级，已停止本次同步。新版须经检查并由你同意后才会安装。")


MAX_PACKAGE = 2 * 1024 * 1024


def archive_files(content, expected_sha):
    """Compare bounded, regular files in memory. Never extract or execute a candidate."""
    if len(content) > MAX_PACKAGE or hashlib.sha256(content).hexdigest() != expected_sha:
        raise Incompatible("压缩包大小或指纹异常")
    files, seen = {}, set()
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > 256 or sum(e.file_size for e in entries) > 8 * MAX_PACKAGE:
            raise Incompatible("解压后文件数量或大小异常")
        for e in entries:
            name = e.filename.removesuffix("/")
            mode = stat.S_IFMT(e.external_attr >> 16)
            if (e.orig_filename != e.filename or e.flag_bits & 1
                    or not re.fullmatch(r"[A-Za-z0-9._/-]{1,240}", name)
                    or any(part in ("", ".", "..") for part in name.split("/"))
                    or name.casefold() in seen
                    or mode not in (0, stat.S_IFDIR if e.is_dir() else stat.S_IFREG)
                    or name.casefold() in {"package.zip", "package-manifest.json"}):
                raise Incompatible("压缩包有异常路径、重复文件或特殊文件")
            seen.add(name.casefold())
            if not e.is_dir():
                files[name] = archive.read(e)
    if not files.get("SKILL.md"):
        raise Incompatible("缺少业务包说明")
    return files


def installed_files(root, sha):
    package = root / "package.zip"
    if (root.is_symlink() or package.is_symlink() or not package.is_file()
            or package.stat().st_size > MAX_PACKAGE):
        raise Incompatible("本地目录或压缩包异常")
    files = archive_files(package.read_bytes(), sha)
    expected = {*files, "package.zip", "package-manifest.json"}
    for path in root.rglob("*"):
        if path.is_symlink():
            raise Incompatible("包目录含符号链接")
        if path.is_dir():
            continue
        key = path.relative_to(root).as_posix()
        if key not in expected or not path.is_file():
            raise Incompatible("包目录含未登记文件")
        expected.remove(key)
        if key in files and (path.stat().st_size != len(files[key]) or path.read_bytes() != files[key]):
            raise Incompatible("本地文件与压缩包不一致")
    if expected:
        raise Incompatible("本地文件缺失")
    return files


def check_package(name, entry, root):
    """Require a pinned release, its exact manifest, and the extracted bytes."""
    version, sha, doc = REVIEWED[name]
    folder = root / name / version
    if (entry.get("skill_id") != name or entry.get("status") != "enabled"
            or entry.get("env") != "prod" or entry.get("version") != version
            or entry.get("sha256") != sha or entry.get("install_path") != str(folder)
            or folder.resolve() != folder):
        raise Incompatible(f"{name} 版本、路径、环境或文件变化，请核对后再更新助手。")
    files = installed_files(folder, sha)
    if hashlib.sha256(files["SKILL.md"]).hexdigest() != doc:
        raise Incompatible(f"{name} 业务包说明已变化。")
    manifest = folder / "package-manifest.json"
    if manifest.stat().st_size > 131072:
        raise Incompatible(f"{name} 清单过大。")
    raw = manifest.read_bytes()
    if hashlib.sha256(raw).hexdigest() != MANIFEST_SHA256[name]:
        raise Incompatible(f"{name} 本地清单已变化。")
    meta = json.loads(raw)
    if (not all(entry[k] == meta[k] for k in ("skill_id", "package_name", "version", "sha256", "files"))
            or sorted(files) != sorted(meta["files"])):
        raise Incompatible(f"{name} 本地文件清单不一致。")
    return files, meta


SKILLS = DATA / "skills"


def check_installation():
    if WINDOWS and channel.ACTIVE:
        # The isolated calculation process cannot access the real installation.
        if channel.ask("check_packages") is not True:
            raise Incompatible("本机业务包核对未通过。")
        return

    def read(*args):
        res = channel.cli(*args)
        res.check_returncode()
        return res.stdout.strip()

    try:
        if read("--version") != CLI_VERSION:
            raise Incompatible("ttskill 版本变化，请先核对查询接口。")
        entries = json.loads(read("skill", "list", "--json"))["skills"]
        for name in REVIEWED:
            matches = [p for p in entries if p["skill_id"] == name]
            if len(matches) != 1:
                raise Incompatible(f"{name} 安装信息缺失或重复，请核对。")
            check_package(name, matches[0], SKILLS)
    except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile, subprocess.SubprocessError) as exc:
        raise Incompatible("无法核对本机 ttskill 和业务包版本。") from exc


def valid_request(skill, action, params):
    """Accept only the subset generated here, including exact JSON types and nesting."""
    if action not in ALLOWED.get(skill, ()) or not isinstance(params, dict):
        return False
    if action in ("holding_list", "holding_total"):
        return not params
    if action in ("fund_shares", "query"):
        key = "fund_code" if action == "fund_shares" else "fcode"
        code = params.get(key)
        if not isinstance(code, str) or not re.fullmatch("[0-9]{6}", code):
            return False
        expected = {key: code} if action == "fund_shares" else {key: code, "nav_range": "y"}
        return params == expected
    if set(params) != {"body"} or not isinstance(params["body"], dict):
        return False
    body = params["body"]
    if action == "cash_calendar":
        month = body.get("month")
        return (
            isinstance(month, str)
            and bool(re.fullmatch(r"20[0-9]{2}-(?:0[1-9]|1[0-2])", month))
            and type(body.get("pageIndex")) is int
            and type(body.get("pageSize")) is int
            and body
            == {"month": month, "pageType": "2", "cashType": "1", "pageIndex": 1, "pageSize": 20}
        )
    size = body.get("pageSize")
    if type(size) is not int or not 1 <= size <= 500:
        return False
    expected = {"tradeType": "fund", "statu": "0", "busType": "0", "pageSize": size}
    if action == "trade_detail":
        key = body.get("tradeId")
        if not isinstance(key, str) or not key.strip():
            return False
        expected.update(dateType="1", tradeId=key)
    else:
        try:
            start, end = (date.fromisoformat(body[k]) for k in ("startDate", "endDate"))
        except (KeyError, TypeError, ValueError):
            return False
        if start > end:
            return False
        expected.update(dateType="7", startDate=str(start), endDate=str(end))
    return body == expected
