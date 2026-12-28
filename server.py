"""Local-only dashboard. No user-supplied arguments are passed to the CLI."""

import argparse
import json
import threading
import time
import os
import subprocess
import secrets
import select
from datetime import datetime, timedelta
import sys
from pathlib import Path
from paths import WINDOWS
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import data
import engine
import demo
import channel
import skill_guard
import review_http

WEB = Path(__file__).resolve().parent / "web"
DEMO_PORT = 18372
LIVE_PORT = 18373
SLOTS = ("09:40", "15:10")
AUTH_INTERVAL = 60
PROGRESS_INTERVAL = 3
AUTH_ERROR = "无法读取天天基金授权状态，请检查本机 ttskill 后重试。"


class Service:
    def __init__(self):
        self.changed = threading.Condition()
        self.revision = 0
        self.busy = False
        self.message = ""
        self.problem = ""
        self.login = False
        self.expired = False
        self.lastTry = 0
        self.lastAuth = 0
        self.snap = None
        self.prepared = None
        self.verified = False

    def publish(self, snap):
        # Use the same calculation time after a restart as at the original sync.
        # A sync that itself crossed 15:00 still goes through the engine's checks.
        prepared = engine.dashboard(snap, datetime.fromisoformat(snap["at"])) if snap else None
        with self.changed:
            self.prepared = (snap, prepared) if snap else None
            self.snap = snap

    def check(self):
        with self.changed:
            before = (self.verified, self.login, self.snap is not None)
            self.check_account()
            self.lastAuth = time.monotonic()
            if before != (self.verified, self.login, self.snap is not None):
                self.notify()
            return self.verified

    def check_account(self):
        self.expired = False
        try:
            key = data.account()
            owner = data.load("owner")
            if key != owner:
                self.publish(None)
            elif not self.verified or self.snap is None:
                self.publish(data.latest_snapshot())
            self.verified = True
            self.login = False
            if self.problem == AUTH_ERROR:
                self.problem = ""
        except data.LoginRequired as exc:
            self.expired = isinstance(exc, data.ExpiredLogin)
            self.login = True
            self.publish(None)
            self.verified = False
            self.problem = ""
        except Exception:
            self.publish(None)
            self.problem = AUTH_ERROR
            self.login = False
            self.verified = False

    def start(self, mode):
        with self.changed:
            if self.busy or (mode != "login" and (self.login or data.limited())):
                return
            if mode != "login" and time.monotonic() - self.lastTry < 10:
                return
            if mode == "scheduled":
                # Claim the minute before syncing, even if the request fails or we restart.
                slot = data.clock().isoformat(timespec="minutes")
                if data.load("last_scheduled_slot") == slot:
                    return
                data.save("last_scheduled_slot", slot)
            self.busy = True
            self.lastTry = time.monotonic()
            self.message = "正在检查本机授权" if mode == "login" else "正在连接天天基金"
            threading.Thread(target=self.run, args=(mode,), daemon=True).start()
            self.notify()
            return True

    def notify(self):
        # Record even a sync that finished before a waiting tab woke up.
        self.revision += 1
        self.changed.notify_all()

    def progress(self, label):
        self.message = label

    def report_failure(self, message):
        self.problem = message + ("已保留上次记录，提交前请刷新核对。" if self.snap else "")

    def run(self, mode):
        try:
            # Another client may have completed authorization since the page loaded.
            ready = self.check()
            if mode == "login" and self.login:
                self.progress("请在天天基金官方页面按提示完成授权")
                command = ["login"]
                # ttskill 0.1.2 can report an expired stored token as already logged in.
                if self.expired:
                    command.append("--force")
                try:
                    result = channel.cli(*command)
                except (TimeoutError, subprocess.TimeoutExpired):
                    self.problem = "授权等待超时，请重试。"
                    return
                except PermissionError:
                    self.problem = "授权中断，请检查隔离环境或稍后重试。"
                    return
                if result.returncode:
                    self.problem = "未完成授权，请重试。"
                    return
                ready = self.check()
            if not ready:
                return
            snap = data.synchronize(self.progress, force=True)
            # Run reconciliation even when a scheduled sync has no open tab.
            self.progress("逐笔核对剩余份额和免赎计划")
            self.publish(snap)
            self.problem = ""
            self.login = False
            self.verified = True
            self.lastAuth = time.monotonic()
        except data.Quota:
            self.problem = ""
        except data.LoginRequired:
            self.login = True
            self.verified = False
            self.publish(None)
            self.problem = ""
        except (data.Unavailable, skill_guard.Incompatible) as e:
            self.report_failure(str(e))
        except Exception as e:
            self.report_failure("同步失败，请检查网络连接。")
            print("sync:", type(e).__name__, file=sys.stderr, flush=True)
        finally:
            with self.changed:
                self.message = ""
                self.busy = False
                self.notify()

    def refresh(self, view=False):
        with self.changed:
            if self.busy:
                return
            if time.monotonic() - self.lastAuth >= AUTH_INTERVAL and (view or self.login):
                self.check()
            if view or self.login:
                return
        now = data.clock()  # Asia/Shanghai
        if now.weekday() < 5 and now.strftime("%H:%M") in SLOTS:
            self.start("scheduled")

    def notices(self, connected):
        """Visible tabs wait for state changes. Idle timeouts only check local login."""
        seen = previous = expires = None
        while connected():
            self.refresh(view=True)
            with self.changed:
                now = data.clock()
                revision = self.revision
                busy = self.busy
                if seen != revision:
                    # Schedule a single display change using the sync timestamp.
                    expires = (datetime.fromisoformat(self.snap["started"]) + engine.SNAPSHOT_AGE
                               if self.verified and self.snap else None)
                current = (now.date(), now.hour >= 15, expires is not None and now > expires)
                if seen != revision:
                    event = {"view": True}
                elif previous != current:
                    # Keep dates correct without requesting holdings or transactions.
                    event = {"clock": now.isoformat(timespec="seconds")}
                    if previous[0] != current[0] and self.verified and self.prepared:
                        snap, checked = self.prepared
                        calendar = engine.plan_calendar(checked["funds"], engine.Market(snap["calendar"]), now.date())
                        event.update(calendar=calendar, closed=not calendar[0]["open"],
                                     limited=data.limited(), usage=data.usage())
                elif busy:
                    event = {"progress": self.message}
                else:
                    event = None
                seen, previous = revision, current
            yield event
            boundary = now.replace(hour=0, minute=0, second=0, microsecond=0)
            boundary += timedelta(hours=15 if now.hour < 15 else 24)
            if expires and expires >= now:
                boundary = min(boundary, expires + timedelta(seconds=1))
            # Switching tabs or hitting a display boundary must not defer the
            # shared login check for another full minute.
            delay = PROGRESS_INTERVAL if busy else max(0, self.lastAuth + AUTH_INTERVAL - time.monotonic())
            timeout = min(delay, (boundary - now).total_seconds())
            with self.changed:
                self.changed.wait_for(lambda: self.revision != seen, timeout=timeout)

    def info(self):
        self.refresh(True)
        limited = data.limited()
        usage = data.usage()
        # Read the authorization state and the corresponding snapshot together.
        with self.changed:
            login = self.login
            prepared = self.prepared if self.verified and not login else None
            problem = self.problem
            busy, progress = self.busy, self.message
        result = None
        if prepared:
            snap, checked = prepared
            now = data.clock()
            asof = datetime.fromisoformat(checked["asof"])
            # The wall clock controls freshness and the calendar window, never
            # a fund's last reconciled status, portions, or estimated value.
            result = dict(checked, now=now.isoformat(timespec="seconds"),
                          plansAsOf=None if checked["stale"] else checked["asof"],
                          stale=checked["stale"] or bool(problem) or limited or engine.expired(snap, now))
            if now.date() != asof.date() or (now.hour < 15) != (asof.hour < 15):
                market = engine.Market(snap["calendar"])
                result.update(closed=not market.open(now.date()), trade=str(market.trade(now)))
                if now.date() != asof.date():
                    result["calendar"] = engine.plan_calendar(checked["funds"], market, now.date())
        return dict(
            busy=busy,
            limited=limited,
            usage=usage,
            progress=progress,
            pendingUpdates=skill_guard.pending_updates(),
            problem=problem,
            login=login,
            data=result,
        )

    def scheduler(self):
        while True:
            try:
                self.refresh()
            except Exception:
                pass
            time.sleep(20)


class DashboardServer(ThreadingHTTPServer):
    """Bind each mode to its own loopback origin. Only live mode creates a Service."""

    if WINDOWS:
        allow_reuse_address = False

        def server_bind(self):
            import socket
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            super().server_bind()

    def __init__(self, *, live=False, port=None, service=None):
        if port is None:
            port = LIVE_PORT if live else DEMO_PORT
        if service is not None and not live:
            raise ValueError("demo cannot attach a live service")
        self.service = (service if service is not None else Service()) if live else None
        self.sample = None if live else demo.view()
        self.token = secrets.token_urlsafe(32)
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = "http://" + self.host


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def headers_for(self, code, mime, length=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        if length is not None:
            self.send_header("Content-Length", str(length))
        else:
            self.send_header("Connection", "close")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; connect-src 'self'",
        )
        self.end_headers()

    def reply(self, code, body=b"", mime="text/plain; charset=utf-8"):
        self.headers_for(code, mime, len(body))
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def events(self):
        self.close_connection = True
        self.connection.settimeout(10)
        self.headers_for(200, "application/x-ndjson")
        try:
            # On this dedicated response a readable socket means the tab left.
            for event in self.server.service.notices(lambda: not select.select([self.connection], [], [], 0)[0]):
                line = json.dumps(event, ensure_ascii=False).encode() if event else b""
                self.wfile.write(line + b"\n")
                self.wfile.flush()
        except OSError:
            pass

    def valid(self):
        return (
            self.headers.get("Host") == self.server.host
            and self.headers.get("Sec-Fetch-Site", "none") in ("same-origin", "none")
            and self.headers.get("Origin", self.server.origin) == self.server.origin
        )

    def do_GET(self):
        if not self.valid():
            return self.reply(403)
        if self.path == "/health":
            # Allow installation checks without retrieving the page key or account data.
            return self.reply(200, b"fundday-live" if self.server.service is not None else b"fundday-demo")
        if self.path.startswith("/api/reviews/"):
            if self.headers.get("X-Fund-Day") != self.server.token:
                return self.reply(403)
            return review_http.reply(self, demo=self.server.service is None)
        if self.path in ("/api/view", "/api/events"):
            if self.headers.get("X-Fund-Day") != self.server.token:
                return self.reply(403)
            svc = self.server.service
            if self.path == "/api/events":
                # The demo has a fixed clock and a single read-only sample.
                return self.events() if svc is not None else self.reply(204)
            try:
                view = svc.info() if svc is not None else self.server.sample
                return self.reply(
                    200, json.dumps(view, ensure_ascii=False).encode(), "application/json"
                )
            except Exception as e:
                print("view:", type(e).__name__, file=sys.stderr, flush=True)
                return self.reply(500)
        files = {
            **review_http.ASSETS,
            "/": ("index.html", "text/html; charset=utf-8"),
            "/app.js": ("app.js", "text/javascript; charset=utf-8"),
            "/style.css": ("style.css", "text/css; charset=utf-8"),
            "/icon.svg": ("icon.svg", "image/svg+xml"),
            "/art.svg": ("art.svg", "image/svg+xml"),
        }
        if self.path not in files:
            return self.reply(404)
        f, mime = files[self.path]
        self.reply(200, (WEB / f).read_bytes().replace(b"__LOCAL_KEY__", self.server.token.encode()), mime)

    def do_POST(self):
        if (
            not self.valid()
            or self.headers.get("Origin") != self.server.origin
            or self.headers.get("X-Fund-Day") != self.server.token
        ):
            return self.reply(403)
        svc = self.server.service
        if svc is None:
            return self.reply(403)
        if self.path.startswith("/api/reviews/"):
            return review_http.reply(self, demo=self.server.service is None)
        if self.path == "/api/refresh":
            started = svc.start("manual")
        elif self.path == "/api/login" and svc.login:
            started = svc.start("login")
        else:
            return self.reply(404)
        self.reply(202 if started else 204)


def main():
    parser = argparse.ArgumentParser(description="天天基金红包助手，默认使用离线演示数据。")
    parser.add_argument("--live", action="store_true", help="通过本机 ttskill 读取登录账户")
    parser.add_argument("--open", action="store_true", help="启动后打开默认浏览器")
    args = parser.parse_args()
    os.umask(0o077)
    if args.live:
        gate = str(WEB.parent / "gate.py")
        cmd = [sys.executable, "-ISB", gate, "dashboard"]
        if args.open:
            cmd.append("--open")
        if WINDOWS:
            raise SystemExit(subprocess.call(cmd))
        os.execv(sys.executable, cmd)
    serve(launch=args.open)


def serve(*, live=False, launch=False):
    if live and not channel.ACTIVE:
        raise PermissionError("账户模式需要通过受保护的启动器运行")
    try:
        server = DashboardServer(live=live)
    except OSError:
        raise SystemExit("无法启动本地服务，请检查端口是否已占用。") from None
    with server:
        svc = server.service
        if svc is not None:
            svc.check()
            threading.Thread(target=svc.scheduler, daemon=True).start()
        if live:
            if launch:
                channel.ask("open_dashboard")
        else:
            print(f"离线演示（全部为虚构数据）  {server.origin}/  按 Control+C 停止。", flush=True)
            if launch:
                import webbrowser
                webbrowser.open(server.origin + "/")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
