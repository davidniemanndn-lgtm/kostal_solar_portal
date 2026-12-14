"""Small async client for the (undocumented) KOSTAL Solar Portal API.

Login works like the portal's own web app: Azure AD B2C sign-in with
authorization code + PKCE. The sign-in form is submitted the same way the
B2C page does it via JavaScript (SelfAsserted + confirmed), then the code is
exchanged for tokens. The refresh token is used afterwards; when it expires
(B2C limits refresh tokens of browser apps to about 24 h) the client simply
signs in again with the stored credentials.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import secrets
import time
from datetime import date, datetime
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlparse

import aiohttp

from .const import (
    API_BASE,
    B2C_AUTHORIZE_URL,
    B2C_HOST,
    B2C_TOKEN_URL,
    CLIENT_ID,
    PORTAL_ORIGIN,
    REDIRECT_URI,
    SCOPE,
    USER_AGENT,
)

_LOGGER = logging.getLogger(__name__)

_SETTINGS_RE = re.compile(r"var\s+SETTINGS\s*=\s*(\{.*?\});", re.DOTALL)
_TIMEOUT = aiohttp.ClientTimeout(total=30)


class KostalPortalError(Exception):
    """Generic error talking to the portal."""


class KostalPortalAuthError(KostalPortalError):
    """Credentials were rejected."""


def new_cookie_jar() -> aiohttp.CookieJar:
    """Cookie jar for the B2C sign-in.

    B2C cookie values contain characters that aiohttp would quote when sending
    them back, which makes B2C reject the sign-in with HTTP 400.
    """
    return aiohttp.CookieJar(quote_cookie=False)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class KostalPortalApi:
    """Client for kostal-solar-portal.com."""

    def __init__(self, session: aiohttp.ClientSession, email: str, password: str) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._expires_at: float = 0
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ auth

    async def async_login(self) -> None:
        """Sign in with e-mail and password and fetch tokens."""
        verifier = _b64url(secrets.token_bytes(48))
        challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
        params = {
            "client_id": CLIENT_ID,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "response_mode": "query",
            "scope": SCOPE,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": secrets.token_urlsafe(16),
            "nonce": secrets.token_urlsafe(16),
            "prompt": "login",
        }
        authorize_url = f"{B2C_AUTHORIZE_URL}?{urlencode(params)}"
        headers = {"User-Agent": USER_AGENT, "Accept-Language": "de-DE,de;q=0.9"}

        async with self._session.get(authorize_url, headers=headers, timeout=_TIMEOUT) as resp:
            html = await resp.text()
            page_url = str(resp.url)
            if resp.status != 200:
                raise KostalPortalError(f"Sign-in page returned HTTP {resp.status}")

        match = _SETTINGS_RE.search(html)
        if not match:
            raise KostalPortalError("Could not find SETTINGS on the B2C sign-in page")
        try:
            settings = json.loads(match.group(1))
            csrf = settings["csrf"]
            trans_id = settings["transId"]
            tenant = settings["hosts"]["tenant"]
            policy = settings["hosts"]["policy"]
            api_name = settings.get("api", "CombinedSigninAndSignup")
        except (ValueError, KeyError) as err:
            raise KostalPortalError(f"Unexpected B2C SETTINGS format: {err}") from err

        # The tenant is appended to the host name and the password is posted
        # there: it must be a plain path, or it could point to another host.
        if (
            not isinstance(tenant, str)
            or not tenant.startswith("/")
            or "@" in tenant
            or "//" in tenant
        ):
            raise KostalPortalError("Unexpected tenant path in B2C SETTINGS")

        base = f"{B2C_HOST}{tenant}"
        query = urlencode({"tx": trans_id, "p": policy})
        post_headers = {
            **headers,
            "X-CSRF-TOKEN": csrf,
            "X-Requested-With": "XMLHttpRequest",
            "Referer": page_url,
            "Origin": B2C_HOST,
        }
        form = {
            "request_type": "RESPONSE",
            "signInName": self._email,
            "password": self._password,
        }
        async with self._session.post(
            f"{base}/SelfAsserted?{query}",
            data=form,
            headers=post_headers,
            allow_redirects=False,  # a 307/308 would resend the password
            timeout=_TIMEOUT,
        ) as resp:
            text = await resp.text()
            if resp.status != 200:
                raise KostalPortalError(
                    f"Sign-in POST returned HTTP {resp.status}: {text[:200]}"
                )
        try:
            result = json.loads(text)
        except ValueError as err:
            raise KostalPortalError("Sign-in POST returned no JSON") from err
        if str(result.get("status")) != "200":
            # 400 = wrong e-mail or password (message is localised)
            raise KostalPortalAuthError(result.get("message") or "Sign-in rejected")

        confirmed = (
            f"{base}/api/{api_name}/confirmed?"
            + urlencode({"rememberMe": "false", "csrf_token": csrf, "tx": trans_id, "p": policy})
        )
        code = await self._follow_to_code(confirmed, {**headers, "Referer": page_url})
        await self._token_request(
            {
                "grant_type": "authorization_code",
                "client_id": CLIENT_ID,
                "code": code,
                "redirect_uri": REDIRECT_URI,
                "code_verifier": verifier,
                "scope": SCOPE,
            }
        )
        _LOGGER.debug("Signed in to KOSTAL Solar Portal")

    async def _follow_to_code(self, url: str, headers: dict[str, str]) -> str:
        """Follow B2C redirects until the redirect URI carries the code."""
        for _ in range(10):
            async with self._session.get(
                url, headers=headers, allow_redirects=False, timeout=_TIMEOUT
            ) as resp:
                location = resp.headers.get("Location")
                if resp.status in (301, 302, 303, 307, 308) and location:
                    url = urljoin(url, location)
                    if url.startswith(REDIRECT_URI) or url.startswith(PORTAL_ORIGIN):
                        qs = parse_qs(urlparse(url).query)
                        frag = parse_qs(urlparse(url).fragment)
                        code = (qs.get("code") or frag.get("code") or [None])[0]
                        if code:
                            return code
                        err = (qs.get("error_description") or frag.get("error_description") or [""])[0]
                        raise KostalPortalError(f"No authorization code returned. {err}".strip())
                    continue
                body = await resp.text()
                raise KostalPortalError(
                    f"Unexpected response while finishing sign-in (HTTP {resp.status}): {body[:200]}"
                )
        raise KostalPortalError("Too many redirects while finishing sign-in")

    async def _token_request(self, data: dict[str, str]) -> None:
        headers = {
            "User-Agent": USER_AGENT,
            # Browser (SPA) clients must send an Origin header when redeeming codes.
            "Origin": PORTAL_ORIGIN,
            "Content-Type": "application/x-www-form-urlencoded",
        }
        async with self._session.post(
            B2C_TOKEN_URL, data=data, headers=headers, timeout=_TIMEOUT
        ) as resp:
            payload = await resp.json(content_type=None)
            if resp.status != 200 or "access_token" not in payload:
                raise KostalPortalError(
                    f"Token request failed (HTTP {resp.status}): "
                    f"{payload.get('error')}: {str(payload.get('error_description', ''))[:200]}"
                )
        self._access_token = payload["access_token"]
        self._refresh_token = payload.get("refresh_token", self._refresh_token)
        self._expires_at = time.time() + int(payload.get("expires_in", 3600)) - 120

    async def _ensure_token(self) -> str:
        async with self._lock:
            if self._access_token and time.time() < self._expires_at:
                return self._access_token
            if self._refresh_token:
                try:
                    await self._token_request(
                        {
                            "grant_type": "refresh_token",
                            "client_id": CLIENT_ID,
                            "refresh_token": self._refresh_token,
                            "scope": SCOPE,
                        }
                    )
                    return self._access_token  # type: ignore[return-value]
                except KostalPortalError as err:
                    _LOGGER.debug("Token refresh failed, signing in again: %s", err)
                    self._refresh_token = None
            await self.async_login()
            return self._access_token  # type: ignore[return-value]

    # ------------------------------------------------------------------- api

    async def _get(self, path: str, params: dict[str, str] | None = None) -> Any:
        for attempt in range(2):
            token = await self._ensure_token()
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
                "Origin": PORTAL_ORIGIN,
                "Referer": f"{PORTAL_ORIGIN}/",
            }
            async with self._session.get(
                f"{API_BASE}{path}", params=params, headers=headers, timeout=_TIMEOUT
            ) as resp:
                if resp.status == 401 and attempt == 0:
                    self._access_token = None
                    self._expires_at = 0
                    continue
                if resp.status != 200:
                    raise KostalPortalError(f"GET {path} returned HTTP {resp.status}")
                return await resp.json(content_type=None)
        raise KostalPortalError(f"GET {path} unauthorized")

    async def async_get_plants(self) -> list[dict[str, Any]]:
        data = await self._get(
            "/plants", {"order_by.id": "ASC", "pageSize": "50", "pageNumber": "0"}
        )
        if isinstance(data, dict):
            for key in ("content", "items", "data", "plants"):
                if isinstance(data.get(key), list):
                    return data[key]
        if isinstance(data, list):
            return data
        raise KostalPortalError("Unexpected format of plant list")

    async def async_get_device_ids(self) -> dict[int, list[int]]:
        """Return {plant_id: [device_id, ...]} for all plants of the user."""
        data = await self._get(
            "/plants/user/device-ids",
            {"order_by.id": "ASC", "pageSize": "50", "pageNumber": "0"},
        )
        result: dict[int, list[int]] = {}
        for item in data if isinstance(data, list) else []:
            try:
                result[int(item["plantId"])] = [int(d) for d in item.get("deviceIds", [])]
            except (KeyError, TypeError, ValueError):
                continue
        return result

    async def async_get_device_chart(
        self, plant_id: int, device_id: int, kind: str, start: date, end: date, interval: str
    ) -> dict[str, list[dict[str, Any]]]:
        """Return the timeSeries dict of a per-device chart-data endpoint."""
        data = await self._get(
            f"/chart-data/{plant_id}/devices/{device_id}/{kind}",
            {"from": _fmt(start, False), "to": _fmt(end, True), "interval": interval},
        )
        return (data or {}).get("timeSeries") or {}

    async def async_get_plant(self, plant_id: int) -> dict[str, Any]:
        return await self._get(f"/plants/{plant_id}")

    async def async_get_status(self, plant_id: int) -> dict[str, Any]:
        return await self._get(f"/plants/{plant_id}/status")

    async def async_get_chart(
        self, plant_id: int, kind: str, start: datetime | date, end: datetime | date, interval: str
    ) -> dict[str, list[dict[str, Any]]]:
        """Return the timeSeries dict of a chart-data endpoint."""
        data = await self._get(
            f"/chart-data/{plant_id}/{kind}",
            {"from": _fmt(start, False), "to": _fmt(end, True), "interval": interval},
        )
        return (data or {}).get("timeSeries") or {}


def _fmt(value: datetime | date, end: bool) -> str:
    day = value.date() if isinstance(value, datetime) else value
    return f"{day.isoformat()}T23:59:59.999" if end else f"{day.isoformat()}T00:00:00.000"
