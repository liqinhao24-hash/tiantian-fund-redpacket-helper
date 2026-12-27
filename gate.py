"""Supervisor for the live, read-only dashboard. Workers have no direct outbound access."""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import signal
import ssl
import subprocess
import sys
import threading
from urllib.parse import parse_qs, urlsplit

APP = Path(__file__).resolve().parent
GUARD = APP / "guard"
# The supervisor needs paths before the full tree check. Check that module first.
if __name__ == "__main__":
    try:
        source = APP / "paths.py"
        manifest = GUARD / "app.json"
        if (source.resolve() != source or manifest.resolve() != manifest
                or hashlib.sha256(source.read_bytes()).hexdigest()
                != json.loads(manifest.read_bytes())["paths.py"]):
            raise ValueError
    except (KeyError, OSError, TypeError, ValueError):
        raise SystemExit("无法核对路径配置，已停止。") from None
sys.path.insert(0, str(APP))
from paths import WINDOWS, HOME, ROOT, DATA, BUNDLE, ENTRY, NODE
HOOK = GUARD / "relay.cjs"
PYROOT = Path(sys.base_prefix).resolve()
PYTHON = PYROOT / "Resources/Python.app/Contents/MacOS/Python"
if not PYTHON.exists():
    PYTHON = Path(sys.executable).resolve()
API = "https://skills-api.tiantianfunds.com/ai-smart-skill-service/openapi/"
INVOKE = API + "skill/invoke"
TOKEN = API + "cli-login/session/token"
LOGIN = "https://skills.tiantianfunds.com/ttfund-skills/cli-login"
CALENDAR = "https://www.sse.com.cn/disclosure/dealinstruc/closed/"
FEE = re.compile(r"https://fundf10\.eastmoney\.com/jjfl_[0-9]{6}\.html")
ENV = {"HOME": str(HOME), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8",
       "PYTHONDONTWRITEBYTECODE": "1", "TZ": "Asia/Shanghai"}
if WINDOWS:
    system = Path(os.environ["SystemRoot"])
    ENV = {name: os.environ[name] for name in ("SystemRoot", "LOCALAPPDATA", "USERPROFILE", "TEMP", "TMP")
           if name in os.environ}
    ENV.update(PATH=str(system / "System32"), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")

MAX_BODY = 2 * 1024 * 1024
MAX_REPLY = 16 * 1024 * 1024
DENIED = "本机保护检查未通过，已停止。请核对程序、业务包和请求权限。"
APPROVED_HEADERS = {"content-type", "x-ttskill-env", "authorization", "x-session-id",
                    "x-timestamp", "x-nonce", "x-body-sha256", "x-signature"}


def require(ok):
    if not ok:
        raise PermissionError(DENIED)


def digest(path):
    require(path.resolve() == path and path.is_file())
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_tree(root, pins, exact=True):
    require(root.resolve() == root and root.is_dir())
    require(all(not Path(k).is_absolute() and ".." not in Path(k).parts for k in pins))
    if exact:
        actual = set()
        for f in root.rglob("*"):
            require(not f.is_symlink())
            if not f.is_dir():
                actual.add(f.relative_to(root).as_posix())
        require(actual == set(pins))
    for key, expected in pins.items():
        require(digest(root / key) == expected)


RUNTIME = {
    "review_updates.py", "review_center.py", "review_signatures.py", "review_http.py",
    "guard/review-trust.json", "web/security.css", "web/security.js", "web/security.html",
    "web/review-badge.js",
    "paths.py", "win_native.py", "win_live.py", "win_rpc.py",
    "guard/vendor-win.json", "guard/relay-win.cjs",
    "channel.py", "data.py", "demo.py", "engine.py", "server.py", "skill_guard.py",
    "gate.py", "guard/relay.cjs", "guard/vendor.json", "guard/base.sb",
    "guard/dashboard.sb", "guard/login.sb", "guard/node.sb",
    "web/app.js", "web/index.html", "web/style.css", "web/art.svg", "web/icon.svg",
}


def verify_app():
    manifest = GUARD / "app.json"
    require(not manifest.is_symlink())
    pins = json.loads(manifest.read_bytes())
    require(set(pins) == RUNTIME)
    return verify_tree(APP, {**pins, "guard/app.json": digest(manifest)}, exact=APP == ROOT / "app")


class EntryError(PermissionError):
    pass


def verify_vendor():
    # Never follow a replacement CLI into a different installation or bypass a wrapper.
    if not ENTRY.is_file():
        raise EntryError("未找到 ttskill。请检查依赖，或使用离线演示。")
    if WINDOWS:
        from win_live import check_entry
        if not check_entry(ENTRY):
            raise EntryError("Windows ttskill.cmd 与官方入口不符，已停止。")
        verify_tree(BUNDLE, json.loads((GUARD / "vendor-win.json").read_bytes()))
        return
    if not ENTRY.is_symlink() or ENTRY.resolve() != BUNDLE / "bin/ttskill":
        raise EntryError("ttskill 入口与支持的官方版本不符。请保留现有保护，暂用离线演示。")
    verify_tree(BUNDLE, json.loads((GUARD / "vendor.json").read_bytes()))


def sandbox(role, *, login=False, database=None):
    profile = ["base", role]
    params = dict(SKILLS=DATA / "skills", HOOK=HOOK)
    if role == "node":
        params.update(EXEC=NODE, ENTRY=ENTRY, LAUNCHER=BUNDLE / "bin/ttskill",
                      BUNDLE=BUNDLE, DATA=DATA, ROUTE=DATA / "agent-entry",
                      TEMP=DATA / "tmp", AUTH=DATA / "auth", CACHE=DATA / "cache",
                      CONFIG=DATA / "config", LOGS=DATA / "logs")
        if login:
            profile.append("login")
            params["LOCK"] = DATA / "tmp/login.lock.json"
    else:
        require(role == "dashboard" and not login)
        db = database or ROOT / "account.sqlite3"
        params.update(EXEC=PYTHON, PYROOT=PYROOT, APP=APP, ROOT=db.parent,
                      DB=db, JOURNAL=str(db)+"-journal", WAL=str(db)+"-wal", SHM=str(db)+"-shm")
    rules = [(GUARD / (name + ".sb")).read_text() for name in profile]
    if role == "dashboard":
        # A source checkout can also contain private exports. Do not expose the whole tree.
        for i, name in enumerate(sorted(RUNTIME)):
            if not name.startswith("guard/"):
                params[f"SOURCE{i}"] = APP / name
                rules.append(f'(allow file-read* (literal (param "SOURCE{i}")))')
    result = ["/usr/bin/sandbox-exec", "-p", "\n".join(rules)]
    for name, path in params.items():
        result.extend(["-D", f"{name}={path}"])
    return [*result, str(ENTRY if role == "node" else PYTHON)]


def serve_pipe(reader, writer, dispatch):
    with os.fdopen(reader, "rb") as src, os.fdopen(writer, "wb") as dst:
        while True:
            line = src.readline(4 * MAX_BODY)
            if not line or not line.endswith(b"\n"):
                return
            try:
                value = dispatch(json.loads(line))
                answer = json.dumps({"ok": True, "data": value}, ensure_ascii=False).encode()
            except Exception:
                # Do not log broker messages. They may contain financial or login data.
                answer = b'{"ok":false}'
            try:
                dst.write(answer + b"\n")
                dst.flush()
            except BrokenPipeError:
                return


def worker(command, dispatch, *, cwd, timeout=None, lanes=1, relay=False):
    pipes = [(*os.pipe(), *os.pipe()) for _ in range(lanes)]
    fds = tuple(fd for _, w, r, _ in pipes for fd in (w, r))
    env = dict(ENV, FUND_CHANNEL=";".join(f"{w},{r}" for _, w, r, _ in pipes))
    if relay:
        env["NODE_OPTIONS"] = "--require " + json.dumps(str(HOOK), ensure_ascii=False)
    try:
        p = subprocess.Popen(command, cwd=cwd, env=env, pass_fds=fds, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE if timeout else subprocess.DEVNULL,
                             stderr=subprocess.PIPE if timeout else None)
    except BaseException:
        for reader, _, _, writer in pipes:
            os.close(reader)
            os.close(writer)
        raise
    finally:
        for fd in fds:
            os.close(fd)
    for reader, _, _, writer in pipes:
        threading.Thread(target=serve_pipe, args=(reader, writer, dispatch), daemon=True).start()
    if not timeout:
        signal.signal(signal.SIGTERM, lambda *_: p.terminate())
    try:
        stdout, stderr = p.communicate(timeout=timeout)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    if not timeout:
        return p.returncode
    return dict(status=p.returncode, stdout=stdout.decode("utf-8"), stderr=stderr.decode("utf-8"))


def https(url, method="GET", headers=None, body=None):
    """Only preselected destinations. No redirects, environment proxies or arbitrary Host."""
    public = url == CALENDAR or FEE.fullmatch(url)
    require((method == "GET" and public and not body and not headers)
            or (method == "POST" and url in (INVOKE, TOKEN) and body and len(body) <= MAX_BODY))
    headers = headers or {}
    require(isinstance(headers, dict) and all(
        k.lower() in APPROVED_HEADERS and isinstance(v, str) and len(v) <= 16384
        and v.isascii() and v.isprintable() for k, v in headers.items()))
    dest = urlsplit(url)
    conn = http.client.HTTPSConnection(dest.hostname, timeout=12 if public else 35,
                                       context=ssl.create_default_context())
    try:
        conn.request(method, dest.path, body, {**headers, "User-Agent":"curl/8" if public else "node"})
        with conn.getresponse() as response:
            require(not 300 <= response.status < 400)
            limit = (3 * 1024 * 1024) if public else MAX_REPLY
            raw = response.read(limit + 1)
            require(len(raw) <= limit)
            return response.status, raw
    finally:
        conn.close()


def login_callback(url):
    require(url.startswith(LOGIN+"?") and len(url) < 8192 and url.isascii() and url.isprintable()
            and "#" not in url and " " not in url)
    query = parse_qs(urlsplit(url).query, strict_parsing=True)
    require(set(query) == {"client_name", "client_version", "platform", "machine_name",
        "machine_id", "callback_url", "device_public_key", "sign_algorithm", "callback_payload",
        "token_exchange", "local_callback_timeout_seconds", "local_callback_expires_at"})
    require(all(len(v) == 1 for v in query.values()) and len(url.split("&")) == len(query))
    require(re.fullmatch(r"http://127\.0\.0\.1:8765/callback\?state=[\w-]{24}", query["callback_url"][0]))
    return query["callback_url"][0]


def login_page(url):
    login_callback(url)
    return subprocess.run(["/usr/bin/open", url], env=ENV, capture_output=True, timeout=10).returncode


def keychain(command, args):
    """Keep the vendor's two existing Keychain records and their original access checks."""
    require(command in ("status", "invoke", "login"))
    allowed = {"find-generic-password"}
    if command == "login":
        allowed.add("add-generic-password")
    require(args[0] in allowed and args[1:4] == ["-s", "com.ttfund.ttskill.base", "-a"])
    ids = {label + ":" + hashlib.sha256(str(DATA / "auth" / (label+".json")).encode()).hexdigest()[:16]
           for label in ("token", "device-key")}
    require(args[4] in ids)
    if args[0] == "find-generic-password":
        require(args[5:] == ["-w"])
    else:
        require(len(args) == 8 and args[5] == "-w" and args[7] == "-U"
                and len(args[6]) <= 65536 and isinstance(json.loads(args[6]), dict))
    r = subprocess.run(["/usr/bin/security", *args], env=ENV, capture_output=True,
                       text=True, timeout=20)
    return {"status":r.returncode, "stdout":r.stdout if not r.returncode else "", "stderr":""}


def cli(args):
    """Accept exactly the commands constructed by the dashboard."""
    require(isinstance(args, list) and all(isinstance(x, str) and len(x) < MAX_BODY for x in args))
    require(bool(args))
    cmd = args[0]
    if cmd == "invoke":
        require(len(args) == 9 and args[2] == "--action" and args[4] == "--body")
        name, action = args[1], args[3]
        require(name in guard.REVIEWED)
        version = guard.REVIEWED[name][0]
        require(args[6:] == ["--skill-version", version, "--no-auto-update"])
        body = json.loads(args[5])
        require(guard.valid_request(name, action, body))
    else:
        require(args in (["status", "--json"], ["login"], ["login", "--force"],
                         ["--version"], ["skill", "list", "--json"]))
    verify_app()
    verify_vendor()
    if cmd == "invoke":
        index = DATA / "skills/index.json"
        require(index.resolve() == index)
        entries = json.loads(index.read_bytes())["skills"]
        matched = [e for e in entries if e["skill_id"] == name]
        require(len(matched) == 1)
        guard.check_package(name, matched[0], index.parent)
    sent = False

    def dispatch(msg):
        nonlocal sent
        if not WINDOWS and msg["op"] == "security":
            return keychain(cmd, msg["args"])
        if not WINDOWS and msg["op"] == "open":
            require(cmd == "login" and len(msg["args"]) == 1)
            return {"status": login_page(msg["args"][0])}
        require(msg["op"] == "https" and not sent)
        sent = True
        url = msg["url"]
        payload = base64.b64decode(msg["body"], validate=True)
        if cmd == "invoke":
            require(url == INVOKE and json.loads(payload) == {
                **body, "skill_id": name, "_skill_version": version, "action": action})
        else:
            require(cmd == "login" and url == TOKEN
                    and set(json.loads(payload)) == {"session_id", "device_code"})
        status, raw = https(url, msg["method"], msg["headers"], payload or None)
        return {"status": status, "body": base64.b64encode(raw).decode()}

    if WINDOWS:
        import win_live
        result = win_live.invoke(args, dispatch)
    else:
        command = sandbox("node", login=cmd == "login")
        result = worker([*command, *args], dispatch, cwd=BUNDLE, relay=True,
                        timeout=319 if cmd == "login" else 54)
    if cmd == "login":
        # Login output can contain private session URLs.
        result.update(stdout="", stderr="")
    return result


def dashboard_request(msg):
    if msg["op"] == "review":
        import review_center
        return review_center.dispatch(msg["action"],msg["body"])
    if msg["op"] == "cli":
        return cli(msg["args"])
    url = msg["url"]
    require(msg["op"] == "public" and (url == CALENDAR or FEE.fullmatch(url)))
    code, raw = https(url)
    require(code == 200)
    return raw.decode("utf-8")


def check():
    if not WINDOWS:
        require(Path("/usr/bin/sandbox-exec").is_file() and sys.platform == "darwin")
    try:
        verify_vendor()
    except EntryError as exc:
        raise guard.Incompatible(str(exc)) from None
    except (OSError, ValueError):
        raise guard.Incompatible("无法核对 ttskill 0.1.2 的官方运行文件。") from None
    version = cli(["--version"])
    require(version["status"] == 0 and version["stdout"].strip() == guard.CLI_VERSION)
    packages = cli(["skill", "list", "--json"])
    require(packages["status"] == 0)
    entries = json.loads(packages["stdout"])["skills"]
    for name in guard.REVIEWED:
        matches = [e for e in entries if e["skill_id"] == name]
        if len(matches) != 1:
            raise guard.Incompatible(f"{name} 安装信息缺失或重复。")
        guard.check_package(name, matches[0], DATA / "skills")


def main():
    global guard
    os.umask(0o077)
    os.environ.clear()
    os.environ.update(ENV)
    verify_app()
    sys.path.insert(0, str(APP))
    import skill_guard as guard
    args = sys.argv[1:]
    require(args in (["check"], ["dashboard"], ["dashboard", "--open"]))
    if WINDOWS:
        sys.modules["gate"] = sys.modules[__name__]
        import win_live
        return win_live.run(args)
    try:
        check()
    except guard.Incompatible as exc:
        print(str(exc), file=sys.stderr)
        return 77
    if args == ["check"]:
        print(f"检查通过。ttskill {guard.CLI_VERSION} 和四个业务包符合要求。")
        return 0
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(ROOT.resolve() == ROOT)
    command = [*sandbox("dashboard"), "-ISB", "-c",
               "import sys;sys.path.insert(0,sys.argv[1]);import channel;channel.attach();"
               "import server;server.serve(live=True, launch=len(sys.argv)>2)", str(APP), *args[1:]]

    allow_open = "--open" in args

    def dispatch(msg):
        nonlocal allow_open
        if msg["op"] == "open_dashboard":
            require(allow_open)
            allow_open = False
            return subprocess.run(["/usr/bin/open", "http://127.0.0.1:18373/"], env=ENV,
                                  timeout=10, capture_output=True).returncode
        return dashboard_request(msg)

    print("账户模式  http://127.0.0.1:18373/  按 Control+C 停止。", flush=True)
    sys.modules["gate"] = sys.modules[__name__]
    import review_center
    review_center.start(ROOT)
    return worker(command, dispatch, cwd=APP, lanes=3)


if __name__ != "__main__":
    import skill_guard as guard
else:
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        print(DENIED, type(exc).__name__, file=sys.stderr)
        sys.exit(77)
