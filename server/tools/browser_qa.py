"""Keep private browser authentication headers out of verifier console logs."""
import re
import subprocess
import sys


_AUTHENTICATION = re.compile(r"(?:cookie|authorization|proxy-authorization|approval_token)\s*[\\\"']*\s*[:=]|\bpcb_(?:access|refresh)=", re.IGNORECASE)


def safe_browser_output(output):
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    # Redact the whole diagnostic line, including JSON-escaped error messages.
    # Never try to parse individual cookie/token values from an HTTP header.
    return "\n".join("[Authentication diagnostic redacted]" if _AUTHENTICATION.search(line) else line for line in (output or "").splitlines())


def print_browser_output(output):
    message = safe_browser_output(output)
    encoding = sys.stdout.encoding or "utf-8"
    # Windows pipe consoles may use cp1252 even when Node emits UTF-8. Keep
    # nonrepresentable diagnostics as explicit escapes rather than losing the
    # browser's actual exit status to an output-encoding exception.
    print(message.encode(encoding, errors="backslashreplace").decode(encoding), flush=True)


def run_browser(command, *, cwd, env, timeout):
    try:
        result = subprocess.run(command, cwd=cwd, env=env, timeout=timeout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as error:
        print_browser_output(error.output)
        raise RuntimeError("Browser verification exceeded its deadline; inspect the private local report") from None
    print_browser_output(result.stdout)
    if result.returncode:
        raise RuntimeError(f"Browser verification failed with exit code {result.returncode}; inspect the private local report")
