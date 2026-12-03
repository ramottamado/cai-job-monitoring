"""Minimal CML API v2 client (standard library only)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from .config import Settings


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def q(s: str) -> str:
    return urllib.parse.quote(s, safe="")


class CmlClient:
    """Calls CML on behalf of one caller; `auth_headers` carries that caller's credentials."""

    def __init__(self, settings: Settings, auth_headers: dict[str, str]):
        self.settings = settings
        self.auth_headers = auth_headers

    @property
    def base_url(self) -> str:
        return self.settings.base_url

    def get(self, path: str, params: dict | None = None) -> dict:
        if not self.base_url:
            raise ApiError(500, "CML_HOST (or CDSW_DOMAIN) is not set.")
        query = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v not in (None, "")})
        url = f"{self.base_url}{path}" + (f"?{query}" if query else "")
        req = urllib.request.Request(url, headers={**self.auth_headers, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, context=self.settings.ssl_context, timeout=60) as resp:
                return json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            try:
                body = json.loads(body).get("message", body)
            except (ValueError, AttributeError):
                pass
            raise ApiError(e.code, f"CML API {e.code} on {path}: {body}") from None
        except urllib.error.URLError as e:
            raise ApiError(502, f"Cannot reach CML at {self.base_url}: {e.reason}") from None

    def get_all(self, path: str, key: str, params: dict | None = None, limit: int | None = None) -> list:
        """Follow next_page_token until exhausted (or `limit` reached)."""
        params = dict(params or {}, page_size=self.settings.page_size)
        items: list = []
        while True:
            data = self.get(path, params)
            items.extend(data.get(key) or [])
            token = data.get("next_page_token")
            if not token or (limit and len(items) >= limit):
                return items[:limit] if limit else items
            params["page_token"] = token
