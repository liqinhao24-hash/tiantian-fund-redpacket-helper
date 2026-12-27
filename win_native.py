"""Small Win32 boundary. No network capabilities and no inherited parent environment."""
import ctypes as c
from ctypes import wintypes as w
from contextlib import contextmanager, ExitStack
import os
from pathlib import Path
import subprocess
import sys
import threading

P = c.c_void_p
DWORD = w.DWORD
SIZE = c.c_size_t
PTR = c.POINTER
ref = c.byref
_lock = threading.Lock()


def api(dll, name, result, *args):
    fn = getattr(c.WinDLL(dll, use_last_error=True, winmode=0x800), name)
    fn.argtypes, fn.restype = args, result
    return fn


def checked(ok):
    if not ok:
        raise c.WinError(c.get_last_error())


def compatible():
    import sysconfig
    return (sys.platform == "win32" and sys.getwindowsversion().major >= 10
            and c.sizeof(P) == 8 and sys.implementation.name == "cpython"
            and sys.version_info >= (3, 10) and sysconfig.get_platform() == "win-amd64")


class Blob(c.Structure):
    _fields_ = [("size", DWORD), ("data", P)]


def dpapi(raw, *, protect):
    """Windows current-user DPAPI with no optional entropy or password prompt."""
    buf = c.create_string_buffer(raw)
    src, dest = Blob(len(raw), c.cast(buf, P)), Blob()
    operation = "CryptProtectData" if protect else "CryptUnprotectData"
    crypt = api("crypt32", operation, w.BOOL, PTR(Blob), P, P, P, P, DWORD, PTR(Blob))
    checked(crypt(ref(src), None, None, None, None, 1, ref(dest)))
    try:
        return c.string_at(dest.data, dest.size)
    finally:
        c.memset(dest.data, 0, dest.size)
        api("kernel32", "LocalFree", P, P)(dest.data)


@contextmanager
def profile(role, *, temporary=False):
    import secrets
    name = "FundDayOpen." + role + ("." + secrets.token_hex(8) if temporary else "")
    sid = P()
    create = api("userenv", "CreateAppContainerProfile", c.c_long,
                 w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, P, DWORD, PTR(P))
    hr = create(name, name, "FundDay isolated worker", None, 0, ref(sid))
    if hr & 0xffffffff == 0x800700b7 and not temporary:
        hr = api("userenv", "DeriveAppContainerSidFromAppContainerName", c.c_long,
                 w.LPCWSTR, PTR(P))(name, ref(sid))
    if hr != 0 or not sid.value:
        raise OSError("无法创建 Windows AppContainer")
    try:
        text = w.LPWSTR()
        checked(api("advapi32", "ConvertSidToStringSidW", w.BOOL, P, PTR(w.LPWSTR))(sid, ref(text)))
        try:
            yield sid, text.value
        finally:
            api("kernel32", "LocalFree", P, P)(c.cast(text, P))
    finally:
        api("advapi32", "FreeSid", P, P)(sid)
        if temporary:
            api("userenv", "DeleteAppContainerProfile", c.c_long, w.LPCWSTR)(name)


def grant(folder, profile_sid, *, writable=False):
    """Only used for dedicated, application-owned directories. Never grant a user profile."""
    if folder.resolve() != folder or not folder.is_dir():
        raise PermissionError("隔离目录异常")
    cmd = [str(Path(os.environ["SystemRoot"]) / "System32/icacls.exe"), str(folder)]

    def apply(*args):
        subprocess.run([*cmd, *args], check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    if writable:
        apply("/setintegritylevel", "(OI)(CI)L")
    apply("/grant:r", "*" + profile_sid + ":(OI)(CI)" + ("M" if writable else "RX"))


class Capabilities(c.Structure):
    _fields_ = [("sid", P), ("caps", P), ("count", DWORD), ("reserved", DWORD)]


class Startup(c.Structure):
    _fields_ = [
        ("cb", DWORD), ("reserved", P), ("desktop", P), ("title", P),
        ("x", DWORD), ("y", DWORD), ("cx", DWORD), ("cy", DWORD),
        ("cols", DWORD), ("rows", DWORD), ("fill", DWORD), ("flags", DWORD),
        ("show", w.WORD), ("size", w.WORD), ("data", P),
        ("stdin", P), ("stdout", P), ("stderr", P), ("attributes", P),
    ]


class ProcessInfo(c.Structure):
    _fields_ = [("process", P), ("thread", P), ("pid", DWORD), ("tid", DWORD)]


def _spawn(command, cwd, sid, env, handles):
    """CreateProcessW with an AppContainer SID, a strict handle list and child process denial."""
    k = "kernel32"
    init = api(k, "InitializeProcThreadAttributeList", w.BOOL, P, DWORD, DWORD, PTR(SIZE))
    update = api(k, "UpdateProcThreadAttribute", w.BOOL, P, DWORD, SIZE, P, SIZE, P, P)
    size = SIZE()
    init(None, 3, 0, ref(size))
    attrs = c.create_string_buffer(size.value)
    checked(init(attrs, 3, 0, ref(size)))
    try:
        caps = Capabilities(sid, None, 0, 0)
        inherited = (P * len(handles))(*handles)
        no_children = DWORD(1)
        for key, value in ((0x20009, caps), (0x20002, inherited), (0x2000e, no_children)):
            checked(update(attrs, 0, key, ref(value), c.sizeof(value), None, None))
        start = Startup(cb=c.sizeof(Startup), flags=0x100, stdin=handles[0], stdout=handles[1],
                        stderr=handles[2], attributes=c.cast(attrs, P))
        info = ProcessInfo()
        line = c.create_unicode_buffer(subprocess.list2cmdline(command))
        block = c.create_unicode_buffer("\0".join(k + "=" + str(env[k]) for k in sorted(env, key=str.upper)) + "\0")
        create = api(k, "CreateProcessW", w.BOOL, w.LPCWSTR, w.LPWSTR, P, P, w.BOOL, DWORD,
                     P, w.LPCWSTR, PTR(Startup), PTR(ProcessInfo))
        # CREATE_NO_WINDOW | EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
        with _lock:
            try:
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                checked(create(str(command[0]), line, None, None, True, 0x08080400,
                               block, str(cwd), ref(start), ref(info)))
            finally:
                for handle in handles:
                    os.set_handle_inheritable(handle, False)
        api(k, "CloseHandle", w.BOOL, P)(info.thread)
        return info.process
    finally:
        api(k, "DeleteProcThreadAttributeList", None, P)(attrs)


class Process:
    def __init__(self, handle, reader, writer):
        self.handle, self.reader, self.writer = handle, reader, writer

    def wait(self, seconds):
        wait = api("kernel32", "WaitForSingleObject", DWORD, P, DWORD)
        result = wait(self.handle, int(seconds * 1000))
        if result == 258:
            raise TimeoutError("隔离进程等待超时")
        checked(result == 0)
        code = DWORD()
        checked(api("kernel32", "GetExitCodeProcess", w.BOOL, P, PTR(DWORD))(self.handle, ref(code)))
        return code.value


@contextmanager
def process(command, cwd, sid, env):
    import msvcrt
    with ExitStack() as parent:
        with ExitStack() as child:
            r1, w1 = os.pipe()
            r2, w2 = os.pipe()
            reader = parent.enter_context(os.fdopen(r2, "rb"))
            writer = parent.enter_context(os.fdopen(w1, "wb"))
            child.callback(os.close, r1)
            child.callback(os.close, w2)
            null = child.enter_context(open(os.devnull, "wb"))
            handles = [msvcrt.get_osfhandle(fd) for fd in (r1, w2, null.fileno())]
            handle = _spawn(command, cwd, sid, env, handles)
        proc = Process(handle, reader, writer)
        try:
            yield proc
        finally:
            try:
                proc.wait(0)
            except TimeoutError:
                api("kernel32", "TerminateProcess", w.BOOL, P, DWORD)(handle, 1)
                proc.wait(5)
            finally:
                api("kernel32", "CloseHandle", w.BOOL, P)(handle)


_STOP = "Local\\FundDayOpen.Dashboard.Stop"


@contextmanager
def stop_event():
    """Only the installed Windows instance listens for this session-local signal."""
    kernel = "kernel32"
    create = api(kernel, "CreateEventW", P, P, w.BOOL, w.BOOL, w.LPCWSTR)
    c.set_last_error(0)
    event = create(None, True, False, _STOP)
    checked(event)
    try:
        if c.get_last_error() == 183:
            raise FileExistsError("账户模式已启动")
        wait = api(kernel, "WaitForSingleObject", DWORD, P, DWORD)
        yield lambda: wait(event, 0) == 0
    finally:
        api(kernel, "CloseHandle", w.BOOL, P)(event)


def stop_installed():
    import time
    kernel = "kernel32"
    acquire = api(kernel, "OpenEventW", P, DWORD, w.BOOL, w.LPCWSTR)
    event = acquire(2, False, _STOP)
    if not event:
        checked(c.get_last_error() == 2)
        return False
    close = api(kernel, "CloseHandle", w.BOOL, P)
    try:
        checked(api(kernel, "SetEvent", w.BOOL, P)(event))
    finally:
        close(event)
    for _ in range(120):
        time.sleep(0.25)
        handle = acquire(2, False, _STOP)
        if not handle:
            checked(c.get_last_error() == 2)
            return True
        close(handle)
    raise TimeoutError("旧服务未能按时退出")
