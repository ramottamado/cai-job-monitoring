"""Who is the visitor, and which projects may they see.

The CAI Application is public (``bypass_authentication``), but CAI's proxy still adds a
``Remote-User`` header (the username) for visitors who are signed in to CAI, and strips any
copy a client sends itself. No header means not signed in: the app then shows nothing.

The visitor's own CAI credentials never reach the app (the CAI login cookie is not sent to
the app's subdomain), so the app calls CAI with its own key (``CML_API_KEY``) and filters
every result to projects the visitor owns, collaborates on directly, or that are public.
Access granted only through a team is not recognised (fail closed).
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .client import CmlClient, q
from .config import Settings

USER_HEADER = "Remote-User"


@dataclass(frozen=True)
class Viewer:
    username: str
    unrestricted: bool = False  # server-key mode (local use): no per-visitor filtering


class AccessControl:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = CmlClient(settings, {"Authorization": f"Bearer {settings.api_key}"})
        self._collab_cache: dict[str, tuple[float, frozenset[str]]] = {}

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
