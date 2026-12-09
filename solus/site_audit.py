"""Manually invoked public homepage policy check. Two ordinary GET requests only.

Fixed owner-provided hostname; no redirect following, crawling, arbitrary paths,
model integration, or vulnerability exploitation.
"""
import http.client
import json
import sys
from urllib.parse import urljoin, urlsplit

HOST = "hunterfauntleroy.com"
TIMEOUT_SECONDS = 10
REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def fetch_homepage(connection_type):
    connection = connection_type(HOST, timeout=TIMEOUT_SECONDS)
    try:
        connection.request("GET", "/", headers={"User-Agent": "Solus-Site-Audit/1.0"})
        response = connection.getresponse()
        headers = {}
        for name, value in response.getheaders():
            headers.setdefault(name.lower(), []).append(value)
        return response.status, headers
    finally:
        connection.close()


def redirects_to_https(status, headers):
    locations = headers.get("location", [])
    if status not in REDIRECT_STATUSES or len(locations) != 1:
        return False
    location = locations[0].strip()
    if not location:
        return False
    try:
        target = urlsplit(urljoin(f"http://{HOST}/", location))
        return (target.scheme == "https" and target.hostname == HOST
                and target.port in (None, 443) and target.username is None
                and target.password is None)
    except ValueError:
        return False


def has_active_hsts(headers):
    # Conservative check: require one field and one unambiguous max-age.
    values = headers.get("strict-transport-security", [])
    if len(values) != 1:
        return False
    ages = []
    for directive in values[0].split(";"):
        name, separator, value = directive.partition("=")
        if name.strip().lower() == "max-age":
            ages.append(value.strip() if separator else "")
    return (len(ages) == 1 and ages[0].isascii()
            and ages[0].isdecimal() and bool(ages[0].strip("0")))


def has_frame_restriction(headers):
    for policy in headers.get("content-security-policy", []):
        # Only recognize a simple, unambiguous directive, not arbitrary CSP.
        directives = [d.lower().split() for d in policy.split(";")]
        frames = [d for d in directives if d and d[0] == "frame-ancestors"]
        if frames in ([["frame-ancestors", "'none'"]], [["frame-ancestors", "'self'"]]):
            return True
    options = headers.get("x-frame-options", [])
    return len(options) == 1 and options[0].strip().lower() in {"deny", "sameorigin"}


def assess(http_status, http_headers, https_status, https_headers):
    checks = {
        "http_redirects_to_same_host_https": (
            redirects_to_https(http_status, http_headers) if http_status is not None else None),
        "https_homepage_returns_200": https_status == 200 if https_status is not None else None,
        "hsts_enabled": None,
        "enforced_csp_present": None,
        "recognized_restrictive_frame_policy": None,
        "nosniff_enabled": None,
    }
    if https_status == 200:
        checks.update({
            "hsts_enabled": has_active_hsts(https_headers),
            "enforced_csp_present": any(v.strip() for v in https_headers.get("content-security-policy", [])),
            "recognized_restrictive_frame_policy": has_frame_restriction(https_headers),
            "nosniff_enabled": [v.strip().lower() for v in https_headers.get("x-content-type-options", [])] == ["nosniff"],
        })
    return checks


def audit():
    observations = []
    errors = {}
    for scheme, connection in (("http", http.client.HTTPConnection),
                               ("https", http.client.HTTPSConnection)):
        try:
            observations.append(fetch_homepage(connection))
        except (OSError, http.client.HTTPException) as error:
            errors[scheme] = type(error).__name__
            observations.append((None, {}))
    (http_status, http_headers), (https_status, https_headers) = observations
    return {
        "host": HOST,
        "http_status": http_status,
        "https_status": https_status,
        "checks": assess(http_status, http_headers, https_status, https_headers),
        "errors": errors,
        "limitations": [
            "True means the specific header or response check passed, not that the site is secure.",
            "False means review needed; null means not evaluated.",
            "CSP presence and recognized framing directives do not establish effective browser policy.",
            "HTTPS uses the standard library's default certificate and hostname validation.",
            "No redirects followed, no response body read, and no other paths requested.",
        ],
    }


def main():
    result = audit()
    print(json.dumps(result, indent=2))
    if result["errors"]:
        return 2
    return 0 if all(value is True for value in result["checks"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
