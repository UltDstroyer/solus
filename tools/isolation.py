"""Validate candidate results outside the worker, without parsing its output."""
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile
import time


class Rejected(RuntimeError):
    pass


def execute(source, items, *, timeout=5):
    if sys.platform != "linux" or len(source.encode()) > 65536:
        raise Rejected("unsupported platform or oversized source")
    payload = json.dumps([source, items], ensure_ascii=True).encode("ascii")
    if len(payload) > 262144:
        raise Rejected("oversized request")
    env = {}
    if "SOLUS_SECCOMP_LIB" in os.environ:
        env["SOLUS_SECCOMP_LIB"] = os.environ["SOLUS_SECCOMP_LIB"]
    cmd = [sys.executable, "-I", "-S", "-B", str(Path(__file__).resolve().with_name("_worker.py"))]
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryFile() as request:
        request.write(payload)
        request.seek(0)
        with subprocess.Popen(cmd, stdin=request, stdout=subprocess.PIPE, env=env,
                              stderr=subprocess.DEVNULL, close_fds=True, cwd=root,
                              start_new_session=True) as proc, selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            deadline = time.monotonic() + timeout
            result = bytearray()
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not sel.select(remaining):
                        raise Rejected("worker timeout")
                    chunk = os.read(proc.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    result.extend(chunk)
                    if len(result) > 131072:
                        raise Rejected("excess output")
                status = proc.wait(timeout=max(0, deadline - time.monotonic()))
                if status == -signal.SIGSYS:
                    raise Rejected("prohibited system call")
                if status:
                    raise Rejected("worker unavailable or candidate failed")
                return bytes(result)
            except subprocess.TimeoutExpired:
                raise Rejected("worker timeout") from None
            finally:
                if proc.poll() is None:
                    proc.kill()


def expected_output(reference, items):
    expected = []
    for expr in items:
        try:
            value = reference(expr)
        except ValueError as error:
            expected.append(["error", str(error)])
        else:
            expected.append(["ok", str(value)])
    return json.dumps(expected, ensure_ascii=True).encode("ascii")


def verify(source, reference, items):
    if execute(source, items) != expected_output(reference, items):
        raise Rejected("candidate output mismatch")
    return len(items)
