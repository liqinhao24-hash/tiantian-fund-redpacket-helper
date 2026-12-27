"""Single setup entry for WorkBuddy, Codex and local terminals. Never changes ttskill."""
import argparse
import http.client
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

SOURCE = Path(__file__).resolve().parent
sys.path.insert(0, str(SOURCE))
import gate
import install_guard
import win_native

ROOT = gate.ROOT
APP = ROOT / "app"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
LABEL = "FundDayOpen"
URL = "http://127.0.0.1:18373/"


def windows_command():
    python = Path(sys.executable).resolve().with_name("pythonw.exe")
    gate.require(python.is_file() and python.resolve() == python)
    command = f'"{python}" -ISB "{APP / "gate.py"}" dashboard'
    gate.require(len(command) <= 260)
    return command


def startup(value=...):
    """Touch only our own HKCU value, never a machine-wide key or another launcher."""
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
        try:
            current, kind = winreg.QueryValueEx(key, LABEL)
            gate.require(kind == winreg.REG_SZ and current == windows_command())
        except FileNotFoundError:
            current = None
        if value is None and current is not None:
            winreg.DeleteValue(key, LABEL)
        elif value is not ... and value is not None:
            gate.require(value == windows_command())
            winreg.SetValueEx(key, LABEL, 0, winreg.REG_SZ, value)
        return current


def health():
    connection = http.client.HTTPConnection("127.0.0.1", 18373, timeout=2)
    try:
        connection.request("GET", "/health")
        with connection.getresponse() as response:
            return response.status == 200 and response.read(32) == b"fundday-live"
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def start():
    process = subprocess.Popen(windows_command(), cwd=APP, env=gate.ENV,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        for _ in range(180):
            if process.poll() is not None:
                break
            if health():
                return
            time.sleep(0.5)
        raise RuntimeError("健康检查未通过")
    except BaseException:
        if process.poll() is None:
            try:
                win_native.stop_installed()
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(10)
        raise


def activate(staged):
    command = windows_command()
    previous = startup()
    gate.require(APP.resolve() == APP and not APP.is_symlink())
    if APP.exists():
        # A different app or a changed copy is never silently made the rollback baseline.
        gate.require(APP.is_dir() and (APP / "guard/app.json").is_file())
        import json
        manifest = APP / "guard/app.json"
        pins = json.loads(manifest.read_bytes())
        gate.require("gate.py" in pins and "server.py" in pins)
        gate.verify_tree(APP, {**pins, "guard/app.json": gate.digest(manifest)})
    backups = ROOT / "backups"
    gate.require(backups.resolve() == backups)
    backups.mkdir(exist_ok=True)
    backup = Path(tempfile.mkdtemp(dir=backups, prefix="dashboard-"))
    running = win_native.stop_installed()
    try:
        with socket.socket() as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", 18373))
        if APP.exists():
            APP.rename(backup / "app")
        staged.rename(APP)
        start()
        startup(command)
    except BaseException:
        if not staged.exists():
            win_native.stop_installed()
            APP.rename(staged)
        if (backup / "app").exists():
            (backup / "app").rename(APP)
        startup(previous)
        if running and APP.exists():
            start()
        raise
    finally:
        if not any(backup.iterdir()):
            backup.rmdir()


def setup_windows(option):
    if option in ("--stop", "--disable"):
        if option == "--disable":
            startup(None)
        win_native.stop_installed()
        print("已停用登录启动并停止后台服务，保留本地数据。" if option == "--disable"
              else "已停止本次后台服务，保留登录启动设置。")
        return 0
    if option == "--check":
        return subprocess.call([sys.executable, "-ISB", str(SOURCE / "gate.py"), "check"], env=gate.ENV)
    gate.require(gate.ROOT.resolve() == gate.ROOT)
    gate.verify_app()
    gate.verify_vendor()
    ROOT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        staged = Path(temp).resolve() / "app"
        install_guard.stage(staged)
        install_guard.check(staged)
        activate(staged)
    print("账户看板已启动 " + URL)
    if not option:
        os.startfile(URL)
    return 0


def main():
    parser = argparse.ArgumentParser(description="天天基金红包助手，自动识别操作系统。")
    group = parser.add_mutually_exclusive_group()
    for name, help_text in (("check", "仅检查，不安装或登录"), ("no-open", "设置登录启动，不打开浏览器"),
                            ("stop", "停止已安装的 Windows 服务"), ("disable", "停用 Windows 登录启动")):
        group.add_argument("--" + name, action="store_const", const="--" + name, dest="option", help=help_text)
    args = parser.parse_args()
    if gate.WINDOWS:
        return setup_windows(args.option)
    if sys.platform == "darwin" and args.option not in ("--stop", "--disable"):
        return subprocess.call(["/bin/zsh", str(SOURCE / "install.command"), *sys.argv[1:]])
    parser.error("此操作不适用于当前系统，请参考 README。")


if __name__ == "__main__":
    try:
        sys.exit(main())
    except gate.EntryError as exc:
        raise SystemExit(str(exc)) from None
    except Exception as exc:
        print("操作未完成，请核对系统、依赖、端口及启动项。", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
