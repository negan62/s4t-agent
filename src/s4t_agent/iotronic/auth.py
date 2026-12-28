"""Keystone login."""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

import httpx

from s4t_agent.config import Settings
from s4t_agent.iotronic.errors import NotAllowed, ServiceUnavailable

REFRESH_EARLY = 60.0  # seconds before the token expires


@dataclass(frozen=True)
class Session:
    token: str = field(repr=False)
    user_id: str
    valid_until: float  # on the clock below


class Keystone:
    """Logs in when needed, and keeps the token until shortly before it expires."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        settings: Settings,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._http = http
        self._settings = settings
        self._clock = clock
        self._session: Session | None = None
        self._lock = asyncio.Lock()

    async def session(self) -> Session:
        async with self._lock:  # many boards at once must cause only one login
            if self._session is None or self._clock() >= self._session.valid_until:
                self._session = await self._login()
            return self._session

    def forget(self, session: Session) -> None:
        """Log in again next time, unless someone else already did."""
        if self._session is session:
            self._session = None

    async def _login(self) -> Session:
        settings, domain = self._settings, {"id": "default"}
        user = {
            "name": settings.username,
            "domain": domain,
            "password": settings.password.get_secret_value(),
        }
        body = {
            "auth": {
                "identity": {"methods": ["password"], "password": {"user": user}},
                "scope": {"project": {"name": settings.project_name, "domain": domain}},
            }
        }
        url = f"{str(settings.auth_url).rstrip('/')}/auth/tokens"
        started = self._clock()
        try:
            response = await self._http.post(url, json=body)
        except httpx.RequestError as error:
            raise ServiceUnavailable(f"Keystone did not answer: {type(error).__name__}") from error
        if response.status_code in (401, 403):
            raise NotAllowed(
                "Keystone refused the login. Check OS_USERNAME, OS_PASSWORD and OS_PROJECT_NAME."
            )
        if response.status_code != 201:
            raise ServiceUnavailable(f"Keystone answered {response.status_code}")
        try:
            token = response.json()["token"]
            # Use the difference, because the clock of the server may be wrong.
            lifetime = datetime.fromisoformat(token["expires_at"]) - datetime.fromisoformat(
                token["issued_at"]
            )
            return Session(
                token=response.headers["X-Subject-Token"],
                user_id=token["user"]["id"],
                valid_until=started + lifetime.total_seconds() - REFRESH_EARLY,
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ServiceUnavailable("Keystone sent an answer we don't understand") from error
