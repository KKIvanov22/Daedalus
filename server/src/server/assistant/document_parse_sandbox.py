"""Linux filesystem and syscall policy for an already-started PDF child.

Landlock ABI 1 denies reads/writes outside allowed paths. Uniform seccomp rules
also deny all truncation operations (including open flags), closing the older
ABI's truncate gap. Output is exclusively created, never overwritten.
"""
import ctypes
import errno
import os
from pathlib import Path
import platform
import sys

from .document_sources import DocumentError


class Ruleset(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64)]


class PathRule(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


class Comparison(ctypes.Structure):
    _fields_ = [("arg", ctypes.c_uint), ("op", ctypes.c_int), ("datum_a", ctypes.c_uint64), ("datum_b", ctypes.c_uint64)]


def restrict_parser(directory, *, input_directory=None):
    if sys.platform != "linux" or platform.machine() not in {"x86_64", "aarch64"}:
        raise DocumentError("parse_sandbox_unavailable")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    libc.prctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong]
    try:
        seccomp = ctypes.CDLL("libseccomp.so.2", use_errno=True)
    except OSError as error:
        raise DocumentError("parse_sandbox_unavailable") from error
    abi = libc.syscall(444, None, 0, 1)
    if abi < 1 or libc.prctl(38, 1, 0, 0, 0):  # PR_SET_NO_NEW_PRIVS
        raise DocumentError("parse_sandbox_unavailable")
    handled = (1 << 13)-1  # ABI 1: execute through make_symlink
    if abi >= 2:
        handled |= 1 << 13  # REFER
    if abi >= 3:
        handled |= 1 << 14  # TRUNCATE
    ruleset = Ruleset(handled)
    descriptor = libc.syscall(444, ctypes.byref(ruleset), ctypes.sizeof(ruleset), 0)
    if descriptor < 0:
        raise DocumentError("parse_sandbox_unavailable")
    read = (1 << 2) | (1 << 3)
    write = read | (1 << 1) | (1 << 4) | (1 << 5) | (1 << 7) | (1 << 8)
    if abi >= 3:
        write |= 1 << 14
    # Runtime libraries are readable; /proc, /etc, project files and other
    # temporary directories are absent from this filesystem allowlist.
    paths = [(Path(directory).resolve(), write)]
    if input_directory is not None:
        paths.append((Path(input_directory).resolve(), read))
    paths += [(Path(path).resolve(), read) for path in {sys.base_prefix, sys.prefix, "/lib", "/usr/lib"} if Path(path).is_dir()]
    try:
        for path, access in paths:
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            try:
                rule = PathRule(access, fd)
                if libc.syscall(445, descriptor, 1, ctypes.byref(rule), 0):
                    raise DocumentError("parse_sandbox_unavailable")
            finally:
                os.close(fd)
        if libc.syscall(446, descriptor, 0):
            raise DocumentError("parse_sandbox_unavailable")
    finally:
        os.close(descriptor)

    seccomp.seccomp_init.argtypes = [ctypes.c_uint32]
    seccomp.seccomp_init.restype = ctypes.c_void_p
    seccomp.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    seccomp.seccomp_syscall_resolve_name.restype = ctypes.c_int
    seccomp.seccomp_rule_add_array.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint, ctypes.POINTER(Comparison)]
    seccomp.seccomp_load.argtypes = [ctypes.c_void_p]
    seccomp.seccomp_release.argtypes = [ctypes.c_void_p]
    seccomp.seccomp_release.restype = None
    context = seccomp.seccomp_init(0x7fff0000)  # SCMP_ACT_ALLOW
    if not context:
        raise DocumentError("parse_sandbox_unavailable")
    deny = 0x00050000 | errno.EPERM

    def rule(name, comparison=None):
        number = seccomp.seccomp_syscall_resolve_name(name.encode())
        if number < 0:
            # These legacy syscalls do not exist in the AArch64 ABI. Unknown
            # policy syscalls otherwise fail closed, including newer syscalls
            # that an old libseccomp might not know but the kernel implements.
            absent_arm64 = {"open", "creat", "fork", "vfork", "chmod", "chown", "lchown", "utime", "utimes", "futimesat", "tkill"}
            if platform.machine() == "aarch64" and name in absent_arm64:
                return
            raise DocumentError("parse_sandbox_unavailable")
        if seccomp.seccomp_rule_add_array(context, deny, number, int(comparison is not None), ctypes.byref(comparison) if comparison is not None else None):
            raise DocumentError("parse_sandbox_unavailable")

    try:
        for name in ("socket", "socketpair", "connect", "bind", "listen", "accept", "accept4", "sendto", "sendmsg", "sendmmsg", "recvfrom", "recvmsg", "recvmmsg", "fork", "vfork", "clone", "clone3", "execve", "execveat", "ptrace", "process_vm_readv", "process_vm_writev", "kill", "tkill", "tgkill", "pidfd_send_signal", "truncate", "ftruncate", "creat", "openat2", "setrlimit", "prlimit64", "io_uring_setup", "io_uring_enter", "io_uring_register"):
            rule(name)
        for name in ("chmod", "fchmod", "fchmodat", "fchmodat2", "chown", "fchown", "fchownat", "lchown", "setxattr", "lsetxattr", "fsetxattr", "removexattr", "lremovexattr", "fremovexattr", "utime", "utimes", "utimensat", "futimesat", "open_by_handle_at", "pidfd_getfd", "bpf", "perf_event_open"):
            rule(name)
        rule("open", Comparison(1, 7, os.O_TRUNC, os.O_TRUNC))  # SCMP_CMP_MASKED_EQ
        rule("openat", Comparison(2, 7, os.O_TRUNC, os.O_TRUNC))
        if seccomp.seccomp_load(context):
            raise DocumentError("parse_sandbox_unavailable")
    finally:
        seccomp.seccomp_release(context)
    return {"filesystem": "landlock", "landlock_abi": abi, "syscalls": "deny_network_process_truncate/1"}
