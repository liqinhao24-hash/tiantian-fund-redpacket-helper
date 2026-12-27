"""Stage only the reviewed dashboard. Never install a CLI or change its launcher."""
import http.client
import json
import os
from pathlib import Path
import plistlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

SOURCE = Path(__file__).resolve().parent
sys.path.insert(0, str(SOURCE))
import gate

BASE = gate.ROOT
APP = BASE / "app"
LABEL = "local.fundday.open.dashboard"
PLIST = gate.HOME / "Library/LaunchAgents" / (LABEL + ".plist")
DOMAIN = "" if gate.WINDOWS else f"gui/{os.getuid()}"
SERVICE = DOMAIN + "/" + LABEL


def ctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, timeout=20).returncode


def check(folder):
    subprocess.run([sys.executable, "-ISB", str(folder / "gate.py"), "check"],
                   check=True, timeout=90, env=gate.ENV)


def stage(folder):
    gate.verify_app()
    for name in sorted(gate.RUNTIME | {"guard/app.json"}):
        src, dst = SOURCE / name, folder / name
        gate.require(src.resolve() == src)
        dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        dst.chmod(0o600)
    pins = json.loads((SOURCE / "guard/app.json").read_bytes())
    gate.verify_tree(folder, {**pins, "guard/app.json": gate.digest(SOURCE / "guard/app.json")})


def start():
    for _ in range(6):
        if not ctl("bootstrap", DOMAIN, str(PLIST)):
            break
        time.sleep(0.6)
    else:
        raise RuntimeError("启动项注册失败")
    for _ in range(60):
        time.sleep(0.25)
        connection = http.client.HTTPConnection("127.0.0.1", 18373, timeout=2)
        try:
            connection.request("GET", "/health")
            with connection.getresponse() as response:
                if response.status == 200 and response.read(32) == b"fundday-live":
                    return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            connection.close()
    raise RuntimeError("看板未启动")


def activate(staged, job):
    # Keep the last app and job together, separate from the database and logs.
    running = not ctl("print", SERVICE)
    gate.require(not PLIST.is_symlink() and not APP.is_symlink())
    if PLIST.exists():
        old = plistlib.loads(PLIST.read_bytes())
        gate.require(old.get("Label") == LABEL and old.get("WorkingDirectory") == str(APP))
    else:
        gate.require(not running)
    if not running:
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", 18373))
    backups = BASE / "backups"
    gate.require(backups.resolve() == backups)
    backups.mkdir(mode=0o700, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="dashboard-", dir=backups))
    if PLIST.exists():
        shutil.copyfile(PLIST, backup / PLIST.name)
    if running:
        gate.require(not ctl("bootout", SERVICE))
    try:
        if APP.exists():
            APP.rename(backup / "app")
        staged.rename(APP)
        os.replace(job, PLIST)
        start()
    except BaseException:
        if not staged.exists():
            ctl("bootout", SERVICE)
            APP.rename(staged)
        if (backup / "app").exists():
            (backup / "app").rename(APP)
        if (backup / PLIST.name).exists():
            shutil.copyfile(backup / PLIST.name, PLIST)
        else:
            PLIST.unlink(missing_ok=True)
        if running:
            start()
        raise
    finally:
        if not any(backup.iterdir()):
            backup.rmdir()


def install():
    os.umask(0o077)
    gate.require(BASE.resolve() == BASE and PLIST.parent.resolve() == PLIST.parent)
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    PLIST.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BASE) as temp:
        staged = Path(temp) / "app"
        stage(staged)
        check(staged)
        job = Path(temp) / "job.plist"
        job.write_bytes(plistlib.dumps(dict(
            Label=LABEL, WorkingDirectory=str(APP), RunAtLoad=True, KeepAlive=True,
            ProgramArguments=[sys.executable, "-ISB", str(APP / "gate.py"), "dashboard"],
            StandardErrorPath=str(BASE / "errors.log"), ProcessType="Background",
            Umask=0o077, ThrottleInterval=15,
        )))
        activate(staged, job)


if __name__ == "__main__":
    if gate.WINDOWS:
        raise SystemExit("Windows 请运行 install.cmd。")
    try:
        install()
    except Exception as exc:
        print("安装未完成，请检查依赖、端口和启动项。", type(exc).__name__, file=sys.stderr)
        raise SystemExit(1)
