"""Settings read from the environment."""

from __future__ import annotations

import os
import ssl
from dataclasses import dataclass, field


def _base_url() -> str:
    url = os.environ.get("CML_HOST") or os.environ.get("CDSW_API_URL", "")
    if not url and os.environ.get("CDSW_DOMAIN"):
        url = "https://" + os.environ["CDSW_DOMAIN"]
    url = url.rstrip("/")
    # CDSW_API_URL ends with /api/v1 - strip any api suffix, we add /api/v2 ourselves
    for suffix in ("/api/v1", "/api/v2"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _ssl_context() -> ssl.SSLContext:
    if os.environ.get("CML_VERIFY_SSL", "true").lower() in ("0", "false", "no"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context(cafile=os.environ.get("CML_CA_BUNDLE") or None)


@dataclass(frozen=True)
class Settings:
    base_url: str
    bind_host: str = "127.0.0.1"
    port: int = 8100
    page_size: int = 100
    max_runs: int = 500
    usage_limit: int = 5000
    # "proxy-user": the visitor is the CAI proxy's Remote-User header (no header: show nothing)
    #               and results are limited to projects that visitor may see.
    # "server-key": no visitor check, everything the key sees (local use only).
    auth_mode: str = "proxy-user"
    api_key: str = ""  # dedicated CAI API v2 key the app calls CAI with (CML_API_KEY)
    include_all_projects: bool = False  # set for an admin key to search beyond its own projects
    access_cache_seconds: int = 60
    # optional MLAdmin's API v1 (legacy) key, only to look up each visitor's role (CML_API_V1_KEY)
    api_v1_key: str = ""
    role_cache_seconds: int = 300
    ssl_context: ssl.SSLContext = field(default_factory=ssl.create_default_context, compare=False)

    @classmethod
    def from_env(cls) -> "Settings":
        mode = os.environ.get("CML_AUTH_MODE", "proxy-user").lower()
        if mode not in ("proxy-user", "server-key"):
            raise SystemExit("CML_AUTH_MODE must be 'proxy-user' or 'server-key'")
        key = os.environ.get("CML_API_KEY", "")
        if not key:
            raise SystemExit("CML_API_KEY is not set: give the app a dedicated CAI API v2 key.")
        return cls(
            base_url=_base_url(),
            port=int(os.environ.get("CDSW_APP_PORT") or os.environ.get("CML_PORT") or 8100),
            max_runs=int(os.environ.get("CML_MAX_RUNS", "500")),
            usage_limit=int(os.environ.get("CML_USAGE_LIMIT", "5000")),
            auth_mode=mode,
            api_key=key,
            include_all_projects=os.environ.get("CML_INCLUDE_ALL_PROJECTS", "").lower() in ("1", "true", "yes"),
            api_v1_key=os.environ.get("CML_API_V1_KEY", "").strip(),
            ssl_context=_ssl_context(),
        )
