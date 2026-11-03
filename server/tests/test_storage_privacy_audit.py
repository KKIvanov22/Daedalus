import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import httpx

spec = importlib.util.spec_from_file_location("storage_privacy_audit", Path(__file__).resolve().parents[1]/"tools/storage_privacy_audit.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


class StoragePrivacyAuditTests(unittest.TestCase):
    def test_r2_authentication_error_is_not_a_public_domain_verdict(self):
        response = {"ResponseMetadata": {"HTTPStatusCode": 400}, "Error": {"Code": "InvalidArgument", "Message": "Authorization"}}
        self.assertTrue(audit.anonymous_read_rejected(response))
        self.assertFalse(audit.anonymous_read_rejected({**response, "Error": {"Code": "InvalidArgument", "Message": "Bucket"}}))
        with patch.dict(os.environ, {"CLOUDFLARE_API_TOKEN": ""}):
            result = audit.bucket_public_access("https://"+"a"*32+".r2.cloudflarestorage.com", "owned-bucket")
        self.assertEqual(result["status"], "not_verified")

    def test_both_public_domain_settings_must_be_authoritatively_disabled(self):
        self.assertEqual(audit.r2_domain_verdict({"enabled": False}, {"domains": []})["status"], "public_domains_disabled")
        self.assertEqual(audit.r2_domain_verdict({"enabled": True}, {"domains": []})["status"], "public_domains_enabled")
        self.assertEqual(audit.r2_domain_verdict({"enabled": False}, {"domains": [{"enabled": True}]})["status"], "public_domains_enabled")
        for managed, custom in [({}, {"domains": []}), ({"enabled": "false"}, {"domains": []}), ({"enabled": False}, {}), ({"enabled": False}, {"domains": [{"enabled": None}]})]:
            with self.subTest(managed=managed, custom=custom), self.assertRaises(ValueError):
                audit.r2_domain_verdict(managed, custom)

    def test_settings_token_is_scoped_to_official_api_and_redirects_are_not_followed(self):
        original_client = httpx.Client
        requests = []

        def transport(request):
            requests.append(request)
            self.assertEqual(request.url.host, "api.cloudflare.com")
            self.assertEqual(request.headers["Authorization"], "Bearer operator-qa-marker")
            result = {"enabled": False} if request.url.path.endswith("/managed") else {"domains": []}
            return httpx.Response(200, stream=httpx.ByteStream(json.dumps({"success": True, "result": result}).encode()), headers={"Content-Type": "application/json"})

        def client(**kwargs):
            self.assertFalse(kwargs["trust_env"])
            self.assertFalse(kwargs["follow_redirects"])
            return original_client(transport=httpx.MockTransport(transport), **kwargs)

        endpoint = "https://"+"a"*32+".r2.cloudflarestorage.com"
        with patch.dict(os.environ, {"CLOUDFLARE_API_TOKEN": "operator-qa-marker"}), patch.object(audit.httpx, "Client", side_effect=client):
            self.assertEqual(audit.bucket_public_access(endpoint, "owned-bucket")["status"], "public_domains_disabled")
        self.assertEqual(len(requests), 2)
        requests.clear()

        def redirect(request):
            requests.append(request)
            return httpx.Response(302, headers={"Location": "https://untrusted.example/settings"})

        with patch.dict(os.environ, {"CLOUDFLARE_API_TOKEN": "operator-qa-marker"}), patch.object(audit.httpx, "Client", side_effect=lambda **kwargs: original_client(transport=httpx.MockTransport(redirect), **kwargs)):
            self.assertEqual(audit.bucket_public_access(endpoint, "owned-bucket")["status"], "not_verified")
        self.assertEqual(len(requests), 1)


if __name__ == "__main__":
    unittest.main()
