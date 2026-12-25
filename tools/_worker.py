"""Private, single-use Linux arithmetic worker. Load trusted dependencies first."""
import __future__
import ast
import ctypes as c
from fractions import Fraction
import json
import operator
import os
import re
import resource
import socket
import sys
import time


def restrict():
    lib = c.CDLL(os.environ.pop("SOLUS_SECCOMP_LIB", "libseccomp.so.2"))
    for kind, limit in (
        (resource.RLIMIT_AS, 192 << 20),
        (resource.RLIMIT_CPU, 2),
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_NOFILE, 3),
    ):
        resource.setrlimit(kind, (limit, limit))
    ptr = c.c_void_p
    lib.seccomp_init.restype = ptr
    lib.seccomp_init.argtypes = [c.c_uint32]
    lib.seccomp_syscall_resolve_name.argtypes = [c.c_char_p]
    lib.seccomp_rule_add.argtypes = [ptr, c.c_uint32, c.c_int, c.c_uint]
    lib.seccomp_load.argtypes = [ptr]
    # SCMP_ACT_KILL_PROCESS by default. The only writable descriptors are
    # a bounded parent pipe and /dev/null. No input descriptor remains.
    ctx = lib.seccomp_init(0x80000000)
    if not ctx:
        raise RuntimeError
    for name in ("write", "exit", "exit_group", "brk", "mmap", "munmap",
                 "mremap", "madvise", "clock_gettime", "rt_sigreturn", "futex"):
        number = lib.seccomp_syscall_resolve_name(name.encode("ascii"))
        if number < 0 or lib.seccomp_rule_add(ctx, 0x7fff0000, number, 0):
            raise RuntimeError
    if lib.seccomp_load(ctx):
        raise RuntimeError


def run():
    raw = sys.stdin.buffer.read(262145)
    os.close(0)
    if len(raw) > 262144:
        raise ValueError
    restrict()
    source, items = json.loads(raw)
    scope = {"__name__": "candidate"}
    exec(compile(source, "<candidate>", "exec", dont_inherit=True), scope)
    calculate = scope["calculate"]
    rows = []
    for expr in items:
        try:
            value = calculate(expr)
        except ValueError as error:
            rows.append(["error", str(error)])
        else:
            if type(value) is not Fraction:
                raise TypeError
            rows.append(["ok", str(value)])
    sys.stdout.buffer.write(json.dumps(rows, ensure_ascii=True).encode("ascii"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    try:
        run()
    except BaseException:
        os._exit(1)
    os._exit(0)
