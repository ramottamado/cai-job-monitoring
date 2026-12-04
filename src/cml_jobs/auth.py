"""Who is the visitor, and which projects may they see.

The CAI Application is public (``bypass_authentication``), but CAI's proxy still adds a
``Remote-User`` header (the username) for visitors who are signed in to CAI, and strips any
copy a client sends itself. No header means not signed in: the app then shows nothing.

The visitor's own CAI credentials never reach the app (the CAI login cookie is not sent to
the app's subdomain), so the app calls CAI with its own key (``CML_API_KEY``) and filters
every result to projects the visitor owns, collaborates on directly, or that are public.
Access granted only through a team is not recognised (fail closed).

Optionally (``CML_API_V1_KEY``, an MLAdmin's API v1 key) the visitor's site role is looked up
for display: API v2 has no role data, and API v1 only shows ``admin`` to an admin's key.
The role does not change what the visitor may see.
"""

from __future__ import annotations

import base64
import sys
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .client import ApiError, CmlClient, q
from .config import Settings

USER_HEADER = "Remote-User"
ADMIN, BUSINESS_USER, USER = "MLAdmin", "MLBusinessUser", "MLUser"


def role_of(user: dict) -> str | None:
    """Site role from an API v1 user record read with an admin's key; None if it cannot tell."""
    if "admin" not in user:  # not an admin's key: the field is hidden, so don't guess MLUser
        return None
    if user.get("admin"):
        return ADMIN
    return BUSINESS_USER if user.get("business_user") else USER


@dataclass(frozen=True)
class Viewer:
    username: str
    unrestricted: bool = False  # server-key mode (local use): no per-visitor filtering


class AccessControl:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = CmlClient(settings, {"Authorization": f"Bearer {settings.api_key}"})
        self._collab_cache: dict[str, tuple[float, frozenset[str]]] = {}
        self.v1_client = None
        if settings.api_v1_key:  # API v1: Basic auth, the key is the username
            token = base64.b64encode(f"{settings.api_v1_key}:".encode()).decode()
            self.v1_client = CmlClient(settings, {"Authorization": f"Basic {token}"})
        self._role_cache: dict[str, tuple[float, str | None]] = {}

    def viewer(self, headers: Mapping[str, str]) -> Viewer | None:
        """The signed-in visitor, or None (not signed in to CAI)."""
        if self.settings.auth_mode == "server-key":
            return Viewer("", unrestricted=True)
        username = (headers.get(USER_HEADER) or "").strip()
        return Viewer(username) if username else None

    def _collaborators(self, project_id: str) -> frozenset[str]:
        now = time.monotonic()
        hit = self._collab_cache.get(project_id)
        if hit and hit[0] > now:
            return hit[1]
        collabs = self.client.get_all(f"/api/v2/projects/{q(project_id)}/collaborators", "collaborators")
        names = frozenset((c.get("user") or {}).get("username", "") for c in collabs) - {""}
        if len(self._collab_cache) > 2000:
            self._collab_cache = {k: v for k, v in self._collab_cache.items() if v[0] > now}
        self._collab_cache[project_id] = (now + self.settings.access_cache_seconds, names)
        return names

    def can_see(self, viewer: Viewer, project: dict) -> bool:
        if viewer.unrestricted:
            return True
        if project.get("visibility") == "public":
            return True
        if (project.get("owner") or {}).get("username") == viewer.username:
            return True
        return viewer.username in self._collaborators(project.get("id", ""))

    def visible(self, viewer: Viewer, projects: list[dict]) -> list[dict]:
        with ThreadPoolExecutor(max_workers=8) as pool:
            allowed = list(pool.map(lambda p: self.can_see(viewer, p), projects))
        return [p for p, ok in zip(projects, allowed) if ok]

    def role(self, viewer: Viewer) -> str | None:
        """MLAdmin / MLBusinessUser / MLUser, or None when unknown or not configured. Cached."""
        if self.v1_client is None or not viewer.username:
            return None
        now = time.monotonic()
        hit = self._role_cache.get(viewer.username)
        if hit and hit[0] > now:
            return hit[1]
        try:
            role = role_of(self.v1_client.get(f"/api/v1/users/{q(viewer.username)}"))
        except ApiError as e:
            print(f"[role] {viewer.username}: {e}", file=sys.stderr, flush=True)
            role = None
        if len(self._role_cache) > 2000:
            self._role_cache = {k: v for k, v in self._role_cache.items() if v[0] > now}
        self._role_cache[viewer.username] = (now + self.settings.role_cache_seconds, role)
        return role
