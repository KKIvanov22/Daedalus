"""Read-only deployment audit; S3 authentication is separate from public domains.

Cloudflare management credentials belong only in this operator tool. Keep them
out of deployed service environments; this tool does not pass them to browser
tests or remote document hosts.
"""
import json
import os
import re
from urllib.parse import quote, urlsplit

import httpx


def anonymous_read_rejected(response):
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    error = response.get("Error", {})
    return status in {403, 404} or (
        status == 400 and error.get("Code") == "InvalidArgument" and error.get("Message", "").strip().lower() == "authorization"
    )


def r2_domain_verdict(managed, custom):
    if not isinstance(managed, dict) or not isinstance(custom, dict) or type(managed.get("enabled")) is not bool:
        raise ValueError("Invalid R2 managed-domain response")
    domains = custom.get("domains")
    if not isinstance(domains, list) or any(not isinstance(row, dict) or type(row.get("enabled")) is not bool for row in domains):
        raise ValueError("Invalid R2 custom-domain response")
    enabled = sum(row["enabled"] for row in domains)
    return {"status": "public_domains_enabled" if managed["enabled"] or enabled else "public_domains_disabled", "managed_enabled": managed["enabled"], "enabled_custom_domains": enabled}


def bucket_public_access(endpoint, bucket):
    hostname = urlsplit(endpoint).hostname or ""
    match = re.fullmatch(r"([0-9a-f]{32})\.r2\.cloudflarestorage\.com", hostname)
    if match is None:
        return {"status": "not_verified", "reason": "provider_settings_audit_required"}
    token = os.environ.get("CLOUDFLARE_API_TOKEN")
    if not token:
        return {"status": "not_verified", "reason": "cloudflare_settings_access_required"}
    base = f"https://api.cloudflare.com/client/v4/accounts/{match[1]}/r2/buckets/{quote(bucket, safe='')}/domains/"
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=httpx.Timeout(10, connect=5), headers={"Authorization": "Bearer "+token, "Accept": "application/json", "Accept-Encoding": "identity"}) as client:
            results = []
            for suffix in ("managed", "custom"):
                with client.stream("GET", base+suffix) as response:
                    if response.status_code != 200:
                        return {"status": "not_verified", "reason": "cloudflare_settings_http_error", "http_status": response.status_code}
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ValueError("Unexpected settings content encoding")
                    body = bytearray()
                    for chunk in response.iter_raw():
                        body.extend(chunk)
                        if len(body) > 131072:
                            raise ValueError("Settings response exceeds budget")
                value = json.loads(body)
                if not isinstance(value, dict) or value.get("success") is not True or not isinstance(value.get("result"), dict):
                    raise ValueError("Unsuccessful settings response")
                results.append(value["result"])
            return r2_domain_verdict(*results)
    except (httpx.HTTPError, ValueError, TypeError):
        return {"status": "not_verified", "reason": "cloudflare_settings_unavailable_or_invalid"}
