"""Inherited, private IPC for the sandboxed local dashboard. No listening control port."""
import json
import os
import queue
import subprocess

_channels = queue.SimpleQueue()
ACTIVE = False
_transport = None


def attach():
    """Only the live child accepts descriptors from its supervisor."""
    global ACTIVE
    for pair in os.environ.pop("FUND_CHANNEL").split(";"):
        w, r = map(int, pair.split(","))
        _channels.put((os.fdopen(w, "wb"), os.fdopen(r, "rb")))
    ACTIVE = True


def attach_rpc(transport):
    global ACTIVE, _transport
    _transport = transport
    ACTIVE = True


def ask(op, **params):
    if _transport is not None:
        return _transport(dict(op=op, **params))
    if not ACTIVE:
        raise PermissionError("需要通过受保护的启动器运行")
    writer, reader = _channels.get()
    try:
        writer.write(json.dumps(dict(op=op, **params), ensure_ascii=False).encode() + b"\n")
        writer.flush()
        reply = json.loads(reader.readline(48 * 1024 * 1024))
        if not reply["ok"]:
            raise PermissionError("保护检查未通过，或指定服务无法连接")
        return reply["data"]
    finally:
        _channels.put((writer, reader))


def cli(*args):
    res = ask("cli", args=args)
    return subprocess.CompletedProcess(args, res["status"], res["stdout"], res["stderr"])
