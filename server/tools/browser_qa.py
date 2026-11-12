"""Keep private browser authentication headers out of verifier console logs."""
import re
import subprocess


_AUTHENTICATION = re.compile(r"(?:cookie|authorization|proxy-authorization)\s*[\\\"']*\s*[:=]|\bpcb_(?:access|refresh)=", re.IGNORECASE)


def safe_browser_output(output):
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    # Redact the whole diagnostic line, including JSON-escaped error messages.
    # Never try to parse individual cookie/token values from an HTTP header.
    return "\n".join("[Authentication diagnostic redacted]" if _AUTHENTICATION.search(line) else line for line in (output or "").splitlines())


def run_browser(command, *, cwd, env, timeout):
    try:
        result = subprocess.run(command, cwd=cwd, env=env, timeout=timeout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as error:
        print(safe_browser_output(error.output), flush=True)
        raise RuntimeError("Browser verification exceeded its deadline; inspect the private local report") from None
    print(safe_browser_output(result.stdout), flush=True)
    if result.returncode:
        raise RuntimeError(f"Browser verification failed with exit code {result.returncode}; inspect the private local report")
