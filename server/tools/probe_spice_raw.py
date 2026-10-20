"""Inspect real ngspice raw output in the isolated analysis image.

Small owned fixtures only; no credentials or user netlists are consumed.
"""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def main():
    cases = [(".op", "DC 5"), (".tran 0.00001 0.001", "PULSE(0 5 0.0001 0.000001 0.000001 0.002 0.004)"), (".ac dec 2 10 1000", "DC 5 AC 1"), (".dc v1 0 5 1", "DC 5"), (".dc i1 0 .01 .002", None)]
    if "--current-source-only" in sys.argv:
        cases = cases[-1:]
    for analysis, source in cases:
        with TemporaryDirectory(prefix="spice-probe-") as directory:
            path = Path(directory)
            netlist = "Owned ngspice format probe\n"+("i1 in 0 DC 0\nr1 in 0 1000\n.save v(in)\n" if source is None else "v1 in 0 "+source+"\nr1 in out 1000\nc1 out 0 1e-7\n.save v(in) v(out) i(v1)\n")+analysis+"\n.end\n"
            path.joinpath("input.cir").write_text(netlist, encoding="ascii")
            result = subprocess.run([sys.executable, "-m", "server.assistant.spice_exec", "--cpu-seconds", "10", "--memory-bytes", str(512*1024*1024), "--file-bytes", str(16*1024*1024)], cwd=directory, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, capture_output=True, timeout=20)
            print(analysis, "exit", result.returncode)
            if result.returncode:
                print(result.stderr.decode(errors="replace")[-1000:])
                raise SystemExit(1)
            print("\n".join(path.joinpath("result.raw").read_text(encoding="ascii").splitlines()[:27]))


if __name__ == "__main__":
    main()
