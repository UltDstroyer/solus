"""Filesystem boundary for Solus. All durable writes are directory-relative."""
from __future__ import annotations

import contextlib
import ctypes
import errno
import fcntl
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import stat
import sys

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,159}$")
STATE_NAME = "Solus"
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_SAFE_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class BoundaryError(RuntimeError):
    """The designated state folder or OS protection could not be verified."""


def _basename(name: str) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise BoundaryError("Expected a single safe state filename")
    return name


class Store:
    """Owner-private, flat, descriptor-relative state with atomic replacements."""

    def __init__(self, vault: Path, state_name: str = STATE_NAME, create: bool = False):
        self.vault = Path(vault).resolve(strict=True)
        self.state_name = _basename(state_name)
        self.root = self.vault / self.state_name
        vault_fd = os.open(self.vault, _DIR)
        try:
            if create:
                try:
                    os.mkdir(self.state_name, mode=0o700, dir_fd=vault_fd)
                except FileExistsError:
                    pass
            self.fd = os.open(self.state_name, _DIR, dir_fd=vault_fd)
        finally:
            os.close(vault_fd)
        info = os.fstat(self.fd)
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            self.close()
            raise BoundaryError("The Solus folder must be owned by you and private (mode 0700)")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def _open(self, name, flags, mode=0o600):
        fd = os.open(_basename(name), flags | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                     mode, dir_fd=self.fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            os.close(fd)
            raise BoundaryError("State entries must be private regular files, not links")
        return fd

    @contextlib.contextmanager
    def lock(self):
        fd = self._open("state.lock", os.O_CREAT | os.O_RDWR)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def read_text(self, name, default=None):
        try:
            fd = self._open(name, _SAFE_READ)
        except FileNotFoundError:
            return default
        with os.fdopen(fd, "r", encoding="utf-8") as item:
            return item.read()

    def read_json(self, name, default=None):
        value = self.read_text(name)
        return default if value is None else json.loads(value)

    def write_text(self, name, text):
        name = _basename(name)
        # Refuse a preexisting symlink/hardlink/special node instead of silently
        # replacing it. Races still cannot redirect the final rename.
        try:
            os.close(self._open(name, _SAFE_READ))
        except FileNotFoundError:
            pass
        temp = "tmp-" + secrets.token_hex(16)
        fd = self._open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as item:
                item.write(text)
                item.flush()
                os.fsync(item.fileno())
            os.replace(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
            os.fsync(self.fd)
        finally:
            try:
                os.unlink(temp, dir_fd=self.fd)
            except FileNotFoundError:
                pass

    def write_json(self, name, obj):
        self.write_text(name, json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n")

    def unlink(self, name, missing_ok=True):
        try:
            os.unlink(_basename(name), dir_fd=self.fd)
            os.fsync(self.fd)
        except FileNotFoundError:
            if not missing_ok:
                raise

    def restrict(self):
        """Deny filesystem data writes outside the state folder (Landlock ABI 3+)."""
        # Linux uses these syscall numbers on the supported Linux architectures.
        if sys.platform != "linux" or platform.machine() not in {"x86_64", "aarch64", "riscv64"}:
            raise BoundaryError("Solus requires Linux with Landlock ABI 3 or newer")
        libc = ctypes.CDLL(None, use_errno=True)
        libc.syscall.restype = ctypes.c_long
        create, add, restrict = 444, 445, 446

        def call(number, *args):
            res = libc.syscall(number, *args)
            if res == -1:
                err = ctypes.get_errno()
                raise OSError(err, os.strerror(err))
            return res

        class Ruleset(ctypes.Structure):
            _fields_ = [("handled_access_fs", ctypes.c_uint64)]

        class PathRule(ctypes.Structure):
            _pack_ = 1
            _fields_ = [("access", ctypes.c_uint64), ("parent", ctypes.c_int32)]

        handled = (1 << 1) | sum(1 << n for n in range(4, 15))
        allowed = sum(1 << n for n in (1, 5, 8, 13, 14))  # write/remove/create regular, refer, truncate
        try:
            if call(create, 0, 0, 1) < 3:
                raise BoundaryError("Solus requires Landlock ABI 3 or newer")
            ruleset = Ruleset(handled)
            fd = call(create, ctypes.byref(ruleset), ctypes.c_size_t(ctypes.sizeof(ruleset)), 0)
            try:
                # The ruleset is not inherited as a live fd by anything else.
                os.set_inheritable(fd, False)
                attr = PathRule(allowed, self.fd)
                call(add, fd, 1, ctypes.byref(attr), 0)
                if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
                    err = ctypes.get_errno() or errno.EPERM
                    raise OSError(err, os.strerror(err))
                call(restrict, fd, 0)
            finally:
                os.close(fd)
        except OSError as e:
            raise BoundaryError(f"Could not enforce the write boundary using Landlock: {e.strerror}") from e

    def mount_boundary(self):
        """Verify a re-executed bubblewrap process really has only this writable mount."""
        if os.environ.get("SOLUS_MOUNT_BOUNDARY") != str(self.root):
            return False
        if not os.statvfs("/").f_flag & os.ST_RDONLY:
            return False
        if os.statvfs(self.root).f_flag & os.ST_RDONLY:
            return False
        found = False
        with open("/proc/self/mountinfo", encoding="utf-8") as info:
            for line in info:
                fields = line.split(" - ", 1)[0].split()
                if len(fields) < 6 or "rw" not in fields[5].split(","):
                    continue
                mount = Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[4]))
                if mount == self.root:
                    found = True
                elif not mount.is_relative_to(self.root):
                    return False
        return found

    def bubblewrap(self, args, reason):
        """Re-execute with the host mounted read-only except the designated state."""
        binary = shutil.which("bwrap")
        if not binary:
            raise BoundaryError(f"{reason}. Install bubblewrap or enable Landlock ABI 3 or newer.")
        if os.environ.get("SOLUS_MOUNT_BOUNDARY"):
            raise BoundaryError("Could not verify the bubblewrap write boundary")
        env = dict(os.environ, SOLUS_MOUNT_BOUNDARY=str(self.root),
                   PYTHONPATH=str(Path(__file__).resolve().parents[1]), PYTHONNOUSERSITE="1")
        cmd = [binary, "--die-with-parent", "--ro-bind", "/", "/",
               "--bind", str(self.root), str(self.root), "--",
               sys.executable, "-P", "-s", "-B", "-m", "solus", *args]
        os.execve(binary, cmd, env)
