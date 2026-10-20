"""Linux solver child: apply hard limits, discard secrets, then exec ngspice.

This module deliberately imports no application configuration, ORM or provider.
The parent owns a private temporary working directory with fixed filenames.
"""
import argparse
import os
import resource
import shutil


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cpu-seconds", type=int, required=True)
    parser.add_argument("--memory-bytes", type=int, required=True)
    parser.add_argument("--file-bytes", type=int, required=True)
    args = parser.parse_args()
    if not (1 <= args.cpu_seconds <= 120 and 64*1024*1024 <= args.memory_bytes <= 2*1024**3 and 1024 <= args.file_bytes <= 128*1024*1024):
        raise SystemExit("Invalid solver resource limits")
    binary = shutil.which("ngspice")
    if binary is None:
        raise SystemExit("ngspice is not installed")
    for kind, limit in ((resource.RLIMIT_CPU, args.cpu_seconds), (resource.RLIMIT_AS, args.memory_bytes), (resource.RLIMIT_FSIZE, args.file_bytes), (resource.RLIMIT_NOFILE, 32), (resource.RLIMIT_NPROC, 0), (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(kind, (limit, limit))
    environment = {"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C", "HOME": os.getcwd(), "SPICE_ASCIIRAWFILE": "1", "OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"}
    os.execve(binary, [binary, "-n", "-b", "-r", "result.raw", "input.cir"], environment)


if __name__ == "__main__":
    main()
