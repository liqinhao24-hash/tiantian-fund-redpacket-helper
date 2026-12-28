"""Bounded, duplex JSON calls on anonymous pipes. No additional local control ports."""
import json
import queue
import sys
import threading

MAX_LINE = 48 * 1024 * 1024


class Endpoint:
    def __init__(self, reader, writer, dispatch):
        self.reader, self.writer, self.dispatch = reader, writer, dispatch
        self.send_lock = threading.Lock()
        self.lock = threading.Lock()
        self.pending = {}
        self.capacity = threading.BoundedSemaphore(8)
        self.closed = threading.Event()
        self.counter = 0

    def send(self, message):
        wire = json.dumps(message, ensure_ascii=False, allow_nan=False).encode() + b"\n"
        if len(wire) > MAX_LINE:
            raise ValueError("响应过大")
        with self.send_lock:
            self.writer.write(wire)
            self.writer.flush()

    def call(self, data, timeout=335):
        with self.lock:
            if self.closed.is_set() or len(self.pending) >= 16:
                raise PermissionError("隔离通道不可用")
            self.counter += 1
            key = self.counter
            reply = self.pending[key] = queue.Queue()
        try:
            self.send({"call": key, "data": data})
            result = reply.get(timeout=timeout)
            if not result or not result.get("ok"):
                raise PermissionError("隔离操作失败，请核查依赖和网络。")
            return result["data"]
        except queue.Empty:
            raise TimeoutError("隔离操作超时") from None
        finally:
            with self.lock:
                self.pending.pop(key, None)

    def handle(self, key, data):
        try:
            self.send({"reply": key, "ok": True, "data": self.dispatch(data)})
        except Exception:
            # Errors must not include paths, session material or application records.
            try:
                self.send({"reply": key, "ok": False})
            except OSError:
                pass
        finally:
            self.capacity.release()

    def serve(self):
        try:
            while True:
                raw = self.reader.readline(MAX_LINE)
                if not raw.endswith(b"\n"):
                    return
                msg = json.loads(raw)
                if "reply" in msg:
                    with self.lock:
                        if target := self.pending.get(msg["reply"]):
                            target.put(msg)
                elif "call" in msg and self.capacity.acquire(blocking=False):
                    threading.Thread(target=self.handle, args=(msg["call"], msg["data"]), daemon=True).start()
                else:
                    return
        except (OSError, ValueError, KeyError, TypeError):
            pass
        finally:
            with self.lock:
                self.closed.set()
                for waiter in self.pending.values():
                    waiter.put(None)


def calculate():
    """Run inside the dashboard AppContainer. Only the parent binds the HTTP port."""
    import channel
    import data
    import server
    from pathlib import Path
    import sqlite3
    import os
    if sys.platform == "win32":
        import msvcrt
        for fd in (0, 1):
            msvcrt.setmode(fd, os.O_BINARY)
    data.ROOT = Path(sys.argv[2])
    data.DB = data.ROOT / "account.sqlite3"
    svc = server.Service()
    started = False
    notices = None

    def dispatch(msg):
        nonlocal started, notices
        action = msg["op"]
        if action == "probe" and not started:
            # Confirm the sandbox can use its own scratch directory but not a sibling.
            try:
                Path(sys.argv[3]).read_bytes()
            except PermissionError:
                pass
            else:
                raise PermissionError("隔离未生效")
            import tempfile
            with tempfile.NamedTemporaryFile(dir=data.ROOT, delete=False) as fp:
                scratch = Path(fp.name)
            try:
                db = sqlite3.connect(scratch)
                try:
                    db.execute("CREATE TABLE probe(x)")
                finally:
                    db.close()
            finally:
                scratch.unlink(missing_ok=True)
            return True
        if action == "start" and not started:
            started = True
            svc.check()
            threading.Thread(target=svc.scheduler, daemon=True).start()
            return True
        if not started:
            raise PermissionError
        if action == "info":
            return svc.info()
        if action == "notice":
            if msg["reset"] or notices is None:
                notices = svc.notices(lambda: True)
            return next(notices)
        if action == "login_state":
            return svc.login
        if action == "manual" or (action == "login" and svc.login):
            return bool(svc.start(action))
        raise PermissionError

    endpoint = Endpoint(sys.stdin.buffer, sys.stdout.buffer, dispatch)
    channel.attach_rpc(endpoint.call)
    endpoint.serve()


class ServiceProxy:
    _waiting = object()  # None is a valid idle heartbeat.

    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.changed = threading.Condition()
        self.listeners = {}
        self.reading = False
        self.reset_stream = True

    def notices(self, connected):
        # Share one blocking pipe request across tabs. Keep the remaining
        # RPC slots free for page reads, status checks and sync commands.
        tab, waiting = object(), self._waiting
        with self.changed:
            self.listeners[tab] = {"view": True} if self.listeners else waiting
        try:
            while connected():
                with self.changed:
                    self.changed.wait_for(lambda: not self.reading or self.listeners[tab] is not waiting)
                    event = self.listeners[tab]
                    if event is waiting:
                        self.reading = True
                    else:
                        self.listeners[tab] = waiting
                if event is waiting:
                    try:
                        event = self.endpoint.call({"op": "notice", "reset": self.reset_stream})
                        with self.changed:
                            self.reset_stream = False
                            for other, pending in self.listeners.items():
                                if other is not tab:
                                    # A slow tab can catch up from a single local view.
                                    self.listeners[other] = event if pending is waiting else {"view": True}
                    finally:
                        with self.changed:
                            self.reading = False
                            self.changed.notify_all()
                yield event
        finally:
            with self.changed:
                del self.listeners[tab]
                if not self.listeners:
                    self.reset_stream = True

    def info(self):
        return self.endpoint.call({"op": "info"})

    @property
    def login(self):
        return self.endpoint.call({"op": "login_state"})

    def start(self, mode):
        return self.endpoint.call({"op": mode})
