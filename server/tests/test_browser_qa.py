import importlib.util
from contextlib import redirect_stdout
import io
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("browser_qa", Path(__file__).resolve().parents[1]/"tools/browser_qa.py")
browser_qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(browser_qa)


class BrowserDiagnosticTests(unittest.TestCase):
    def test_native_qa_status_failure_does_not_print_one_time_approval_credentials(self):
        spec=importlib.util.spec_from_file_location("analysis_qa",Path(__file__).resolve().parents[1]/"tools/analysis_qa.py")
        analysis_qa=importlib.util.module_from_spec(spec);spec.loader.exec_module(analysis_qa)
        class Response(io.BytesIO):
            status=200
            headers={}
        with patch.object(analysis_qa,"urlopen",return_value=Response(b'{"approval_token":"private-once-only"}')):
            with self.assertRaises(AssertionError) as failure:
                analysis_qa.Api().request("/assistant/proposals/qa/approve",{},expected=201)
        self.assertNotIn("private-once-only",str(failure.exception))
        self.assertIn("authentication response omitted",str(failure.exception))

    def test_auth_headers_are_removed_from_plain_and_json_escaped_errors(self):
        raw = 'Expected enabled\r\n - cookie: pcb_access=private; pcb_refresh=other\r\n - AUTHORIZATION: Bearer hidden\n{"message":"route failed\\n - cookie: session=secret\\nPOST /execute"}\nPOST /execute timed out\n'
        safe = browser_qa.safe_browser_output(raw)
        self.assertNotIn("private", safe)
        self.assertNotIn("other", safe)
        self.assertNotIn("hidden", safe)
        self.assertNotIn("secret", safe)
        self.assertIn("Expected enabled", safe)
        self.assertIn("POST /execute timed out", safe)
        self.assertEqual(safe.count("[Authentication diagnostic redacted]"), 3)

    def test_failed_runner_and_timeout_only_print_sanitized_output(self):
        for failure in [subprocess.CompletedProcess(["node"], 1, stdout="cookie: session=secret\nAssertion failed"), subprocess.TimeoutExpired(["node"], 10, output=b"Authorization: Bearer secret\nAssertion failed")]:
            with self.subTest(failure=type(failure).__name__), patch.object(browser_qa.subprocess, "run", **({"side_effect": failure} if isinstance(failure, Exception) else {"return_value": failure})), patch("builtins.print") as output:
                with self.assertRaises(RuntimeError):
                    browser_qa.run_browser(["node"], cwd=".", env={}, timeout=10)
                rendered = output.call_args.args[0]
                self.assertNotIn("secret", rendered)
                self.assertIn("Assertion failed", rendered)

    def test_real_failed_child_does_not_expose_authentication_output(self):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaises(RuntimeError) as failure:
            browser_qa.run_browser([sys.executable, "-c", "import sys; print('Cookie: private-test-cookie'); print('Assertion failed', file=sys.stderr); sys.exit(3)"], cwd=".", env={}, timeout=10)
        self.assertNotIn("private-test-cookie", output.getvalue())
        self.assertIn("Assertion failed", output.getvalue())
        self.assertIn("exit code 3", str(failure.exception))

    def test_windows_console_encoding_preserves_failure_and_redaction(self):
        buffer = io.BytesIO()
        stream = io.TextIOWrapper(buffer, encoding="cp1252")
        result = subprocess.CompletedProcess(["node"], 3, stdout="Assertion → 🧪\nCookie: private-test-cookie")
        with redirect_stdout(stream), patch.object(browser_qa.subprocess, "run", return_value=result), self.assertRaises(RuntimeError) as failure:
            browser_qa.run_browser(["node"], cwd=".", env={}, timeout=10)
        stream.flush()
        rendered = buffer.getvalue().decode("cp1252")
        self.assertIn(r"\u2192", rendered)
        self.assertIn(r"\U0001f9ea", rendered)
        self.assertNotIn("private-test-cookie", rendered)
        self.assertIn("exit code 3", str(failure.exception))
