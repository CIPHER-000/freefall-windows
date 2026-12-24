"""Helpers for user-defined OpenAI-compatible API providers.

The API key is never stored here. Each provider has its own user environment
variable name, derived from its stable vendor id, so keys for different
providers cannot overwrite one another. These endpoints are deliberately
limited to the Chat Completions API; a different API shape needs its own
adapter instead of being silently treated as compatible.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import secrets
import socket
import ssl
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

CUSTOM_PROVIDER_ID = "custom"
NAME_MAX = 80
MODEL_MAX = 200
BASE_URL_MAX = 2048
_CUSTOM_VENDOR_RE = re.compile(r"^custom-[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$")
_REDACT_RE = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+")
_KEYLIKE_RE = re.compile(r"\b(?:sk|pk|key|token)[-_][A-Za-z0-9._-]{8,}\b", re.IGNORECASE)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A connection test must not forward its Authorization header elsewhere."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    name = host.strip("[]").lower().rstrip(".")
    if name == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def validate_custom_vendor(vendor: str) -> str:
    value = str(vendor or "").strip().lower()
    if not _CUSTOM_VENDOR_RE.fullmatch(value):
        raise ValueError("That custom provider id is not valid.")
    return value


def custom_key_env(vendor: str) -> str:
    vendor = validate_custom_vendor(vendor)
    return f"FREEFALL_{vendor.upper().replace('-', '_')}_API_KEY"


def custom_base_url_env(vendor: str) -> str:
    vendor = validate_custom_vendor(vendor)
    return f"FREEFALL_{vendor.upper().replace('-', '_')}_BASE_URL"


def new_custom_provider_id(name: str, existing: set[str] | list[str] | tuple[str, ...] = ()) -> str:
    """Return a stable, unique vendor id derived from the display name."""
    slug = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")[:28].strip("-")
    slug = slug or "provider"
    taken = {str(item) for item in existing}
    for _ in range(100):
        candidate = f"custom-{slug}-{secrets.token_hex(3)}"
        if candidate not in taken:
            return candidate
    raise RuntimeError("could not create a unique custom provider id")


def validate_custom_base_url(url: str) -> str:
    """Validate and normalize a user-entered OpenAI-compatible base URL.

    Credentials in the URL are always rejected. Remote endpoints must use
    https://; plain http:// is allowed only for a loopback host, matching the
    brain's existing base-URL security rule.
    """
    value = str(url or "").strip()
    if not value:
        raise ValueError("Enter the API base URL (it must start with http:// or https://).")
    if len(value) > BASE_URL_MAX:
        raise ValueError("The API base URL is too long.")
    if any(ch.isspace() or ord(ch) < 32 for ch in value):
        raise ValueError("The API base URL must not contain spaces or control characters.")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        _ = parts.port
    except ValueError:
        raise ValueError("The API base URL is not a valid URL.") from None
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("The API base URL must not contain a username or password.")
    if parts.scheme.lower() not in ("http", "https") or not host:
        raise ValueError("The API base URL must start with http:// or https:// and include a host.")
    if parts.query or parts.fragment:
        raise ValueError("The API base URL must not include a query string or fragment.")
    if (
        parts.scheme.lower() == "http"
        and not _is_loopback(host)
        and os.environ.get("FREEFALL_ALLOW_CLEARTEXT_BASE_URL") != "1"
    ):
        raise ValueError(
            "Remote API base URLs must use https://. Plain http:// is allowed only for localhost or 127.0.0.1."
        )
    return value.rstrip("/")


@dataclass(frozen=True)
class CustomProvider:
    id: str
    name: str
    base_url: str
    model: str

    @property
    def env_var(self) -> str:
        return custom_key_env(self.id)

    @property
    def base_url_env(self) -> str:
        return custom_base_url_env(self.id)


def validate_custom_provider(
    id: str, name: str, base_url: str, model: str
) -> CustomProvider:
    vendor = validate_custom_vendor(id)
    name = str(name or "").strip()
    if not name:
        raise ValueError("Enter a name for this custom provider.")
    if len(name) > NAME_MAX:
        raise ValueError(f"Provider name must be {NAME_MAX} characters or fewer.")
    model = str(model or "").strip()
    if not model:
        raise ValueError("Enter the Model ID for this custom provider.")
    if len(model) > MODEL_MAX:
        raise ValueError(f"Model ID must be {MODEL_MAX} characters or fewer.")
    base = validate_custom_base_url(base_url)
    return CustomProvider(vendor, name, base, model)


def normalize_custom_providers(raw: Any) -> list[CustomProvider]:
    """Load custom providers from settings JSON, dropping malformed records."""
    rows = raw if isinstance(raw, list) else []
    out: list[CustomProvider] = []
    seen: set[str] = set()
    for row in rows:
        try:
            if isinstance(row, CustomProvider):
                vendor, name, base_url, model = row.id, row.name, row.base_url, row.model
            elif isinstance(row, dict):
                vendor = row.get("id", "")
                name = row.get("name", "")
                base_url = row.get("base_url", "")
                model = row.get("model", "")
            else:
                continue
            provider = validate_custom_provider(vendor, name, base_url, model)
        except (KeyError, TypeError, ValueError):
            continue
        if provider.id in seen:
            continue
        seen.add(provider.id)
        out.append(provider)
    return out


def _safe_error_text(text: str, api_key: str = "") -> str:
    if api_key:
        text = text.replace(api_key, "[redacted]")
    text = _REDACT_RE.sub("Bearer [redacted]", text)
    text = _KEYLIKE_RE.sub("[redacted]", text)
    return " ".join(text.split())[:240]


def _provider_error_text(body: str, api_key: str = "") -> str:
    try:
        data = json.loads(body)
    except (TypeError, ValueError):
        return _safe_error_text(body, api_key)
    if isinstance(data, dict):
        err: Any = data.get("error", data)
        if isinstance(err, list) and err:
            err = err[0]
        if isinstance(err, dict):
            message = err.get("message") or err.get("type") or err.get("status") or err.get("detail")
            if message:
                return _safe_error_text(str(message), api_key)
        return _safe_error_text(str(err), api_key)
    return _safe_error_text(str(data), api_key)


def probe_openai_compatible(
    base_url: str, model: str, api_key: str, *, timeout: float = 15.0
) -> tuple[bool, str]:
    """Send one small Chat Completions request and turn failures into plain advice.

    This is an explicit user-requested connection test. It never logs the API
    key, and error text is scrubbed before it is returned to the UI.
    """
    try:
        base = validate_custom_base_url(base_url)
    except ValueError as exc:
        return False, str(exc)
    model = str(model or "").strip()
    if not model:
        return False, "Enter the Model ID before testing."
    if not str(api_key or "").strip():
        return False, "Enter the API key before testing."
    url = f"{base}/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "max_tokens": 8,
        "stream": False,
    }
    try:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "freefall-windows-custom-provider-test",
            },
        )
        # Match the brain's HTTP policy: direct loopback traffic ignores an
        # ambient proxy, while remote traffic may use the system proxy.
        proxy = urllib.request.ProxyHandler({}) if _is_loopback(urlsplit(base).hostname) else urllib.request.ProxyHandler()
        opener = urllib.request.build_opener(proxy, _NoRedirect())
        with opener.open(request, timeout=timeout) as response:
            body = response.read(64 * 1024)
            try:
                data = json.loads(body.decode("utf-8", "replace"))
            except ValueError:
                return (
                    False,
                    "The endpoint answered, but not with an OpenAI Chat Completions JSON response. "
                    "This service may need a different adapter.",
                )
            if not isinstance(data, dict) or not isinstance(data.get("choices"), list):
                return (
                    False,
                    "The endpoint answered, but not with an OpenAI Chat Completions response. "
                    "This service may need a different adapter.",
                )
            return True, "Connection succeeded. The endpoint accepted the model and API key."
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read(64 * 1024).decode("utf-8", "replace")
        except OSError:
            pass
        detail = _provider_error_text(body, api_key)
        code = int(exc.code)
        if code in (401, 403):
            return False, f"The API key was rejected by the endpoint (HTTP {code}). Check the key and try again."
        if code == 404:
            return (
                False,
                "The endpoint or model was not found (HTTP 404). Check the API base URL and Model ID.",
            )
        if code in (400, 422):
            hint = " Check the Model ID and that the endpoint supports OpenAI Chat Completions."
            suffix = f" Provider said: {detail}" if detail else ""
            return False, f"The endpoint rejected the request (HTTP {code}).{hint}{suffix}"
        if code == 429:
            return False, "The endpoint is rate-limiting requests (HTTP 429). Try again in a moment."
        if 300 <= code < 400:
            return False, (
                f"The endpoint redirected the request (HTTP {code}). Enter the final API base URL directly; "
                "the test does not forward your key to another address."
            )
        if code >= 500:
            return False, f"The endpoint returned a server error (HTTP {code}). Try again shortly."
        return False, f"The endpoint rejected the test (HTTP {code})." + (f" Provider said: {detail}" if detail else "")
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            return False, "The endpoint timed out. Check the API base URL and your network connection."
        if isinstance(reason, ssl.SSLError):
            return False, "Could not make a secure TLS connection. Check the HTTPS URL and certificate."
        if isinstance(reason, socket.gaierror):
            return False, "The endpoint host could not be found. Check the API base URL for a typo."
        return False, "The endpoint could not be reached. Check the API base URL and your network connection."
    except (TimeoutError, socket.timeout):
        return False, "The endpoint timed out. Check the API base URL and your network connection."
    except Exception as exc:  # noqa: BLE001 - the test action must always report a plain message
        return False, f"The connection test failed: {_safe_error_text(str(exc), api_key) or type(exc).__name__}"
