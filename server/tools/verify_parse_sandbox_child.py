"""QA-only actual syscall/filesystem probes; no PDF result is fabricated."""
import errno
import json
import os
from pathlib import Path
import resource
import socket

from server.assistant.document_parse_sandbox import restrict_parser


def main():
    resource.setrlimit(resource.RLIMIT_AS, (256*1024**2, 256*1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
    resource.setrlimit(resource.RLIMIT_FSIZE, (8192, 8192))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    root = Path.cwd().parent
    sandbox = restrict_parser(Path.cwd(), input_directory=root/"input")
    checks = {}

    def denied(name, action):
        try:
            result = action()
        except PermissionError as error:
            checks[name] = error.errno in {errno.EACCES, errno.EPERM}
        else:
            checks[name] = False
            if hasattr(result, "close"):
                result.close()
            elif isinstance(result, int) and name == "truncate_open":
                os.close(result)

    denied("outside_read", lambda: (root/"secret.txt").read_bytes())
    denied("outside_write", lambda: (root/"escape.txt").open("xb"))
    denied("proc_self_read", lambda: Path("/proc/self/environ").read_bytes())
    denied("proc_parent_read", lambda: Path(f"/proc/{os.getppid()}/environ").read_bytes())
    denied("input_write", lambda: (root/"input/document.pdf").open("ab"))
    denied("truncate_open", lambda: os.open(root/"input/document.pdf", os.O_RDONLY | os.O_TRUNC))
    denied("truncate_syscall", lambda: os.truncate(root/"input/document.pdf", 0))
    denied("outside_chmod", lambda: os.chmod(root/"secret.txt", 0o777))
    denied("network_socket", lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM))
    denied("signal_parent", lambda: os.kill(os.getppid(), 0))
    try:
        pid = os.fork()
    except PermissionError:
        checks["fork_denied"] = True
    else:
        if pid == 0:
            os._exit(0)
        os.waitpid(pid, 0)
        checks["fork_denied"] = False
    with Path("allowed.bin").open("xb") as output:
        output.write(b"allowed-write"); output.flush()
        denied("ftruncate_syscall", lambda: os.ftruncate(output.fileno(), 0))
    checks["input_read"] = (root/"input/document.pdf").read_bytes() == b"immutable-input"
    checks["output_write"] = Path("allowed.bin").read_bytes() == b"allowed-write"
    checks["parent_secret_absent"] = "PARENT_PARSE_SECRET" not in os.environ
    with Path("probe.json").open("x", encoding="utf-8") as output:
        json.dump({"sandbox": sandbox, "checks": checks}, output)


if __name__ == "__main__":
    main()
