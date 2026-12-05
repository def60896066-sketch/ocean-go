"""Authorization-code login for the single-process Ocean go workbench."""
from __future__ import annotations

import hmac
import logging
import secrets
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from app.config import Settings

AUTH_PATH = "/auth/zhihu"
CALLBACK_PATH = f"{AUTH_PATH}/callback"
PROVIDER = "https://openapi.zhihu.com"
PENDING_COOKIE = "ocean_zhihu_login"
SESSION_COOKIE = "ocean_zhihu_session"
PENDING_TTL = 600
HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


def callback_origin(uri: str) -> str:
    try:
        url = urlsplit(uri)
        port = url.port
    except ValueError:
        return ""
    loopback = url.hostname in {"localhost", "127.0.0.1", "::1"}
    if not (url.scheme == "https" or (url.scheme == "http" and loopback)):
        return ""
    if not url.hostname or url.username is not None or url.fragment or url.path != CALLBACK_PATH:
        return ""
    if {"state", "authorization_code", "code", "error"} & parse_qs(url.query, keep_blank_values=True).keys():
        return ""
    host = f"[{url.hostname}]" if ":" in url.hostname else url.hostname
    default_port = 443 if url.scheme == "https" else 80
    port_suffix = f":{port}" if port is not None and port != default_port else ""
    return f"{url.scheme}://{host}{port_suffix}"


def provider_data(response: httpx.Response) -> dict:
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict) or body.get("code") not in (None, 0, 20000, "0", "20000"):
        raise ValueError("Invalid Zhihu response")
    return body["data"] if isinstance(body.get("data"), dict) else body


async def fetch_identity(settings: Settings, code: str) -> tuple[dict, int]:
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as client:
        token = provider_data(await client.post(f"{PROVIDER}/access_token", data={
            "app_id": settings.zhihu_oauth_app_id,
            "app_key": settings.zhihu_oauth_app_key,
            "grant_type": "authorization_code",
            "redirect_uri": settings.zhihu_oauth_redirect_uri,
            "code": code,
        }))
        access_token = token.get("access_token")
        expires_in = token.get("expires_in")
        if not isinstance(access_token, str) or not access_token or any(c.isspace() for c in access_token):
            raise ValueError("Invalid Zhihu access token")
        if type(expires_in) is not int or expires_in <= 0:
            raise ValueError("Invalid Zhihu access token lifetime")
        deadline = monotonic() + min(expires_in, 86400)
        profile = provider_data(await client.get(f"{PROVIDER}/user", headers={"Authorization": f"Bearer {access_token}"}))

    uid = profile.get("uid")
    if type(uid) is int and uid > 0:
        uid = str(uid)
    if not isinstance(uid, str) or not uid.isascii() or not uid.isdecimal() or not uid.strip("0"):
        raise ValueError("Missing Zhihu user ID")
    ttl = int(deadline - monotonic())
    if ttl <= 0:
        raise ValueError("Expired Zhihu access token")
    name = profile.get("fullname")
    return {"id": uid, "name": name.strip()[:80] if isinstance(name, str) and name.strip() else "知乎用户"}, ttl


class OAuthAccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn includes query strings in the request target. Keep the route and status only.
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            if args[2].partition("?")[0] == CALLBACK_PATH:
                record.args = (*args[:2], CALLBACK_PATH, *args[3:])
        return True


def create_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix=AUTH_PATH)
    origin = callback_origin(settings.zhihu_oauth_redirect_uri)
    enabled = bool(settings.zhihu_oauth_app_id and settings.zhihu_oauth_app_key and origin)
    secure = origin.startswith("https:")
    # Each entry is (expiry, value). The app runs in one process with one event loop.
    pending: dict[str, tuple[float, str]] = {}
    sessions: dict[str, tuple[float, dict]] = {}
    cookie_options = {"path": AUTH_PATH, "httponly": True, "secure": secure, "samesite": "lax"}

    def prune() -> None:
        now = monotonic()
        for entries in (pending, sessions):
            for key, (expiry, _) in list(entries.items()):
                if expiry <= now:
                    del entries[key]

    def complete(outcome: str) -> RedirectResponse:
        response = RedirectResponse(f"/?zhihu_login={outcome}", status_code=303, headers=HEADERS)
        response.delete_cookie(PENDING_COOKIE, **cookie_options)
        return response

    @router.get("/login")
    async def login(request: Request) -> Response:
        if not enabled:
            return complete("unavailable")
        prune()
        pending.pop(request.cookies.get(PENDING_COOKIE, ""), None)
        key, state = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        pending[key] = (monotonic() + PENDING_TTL, state)
        query = urlencode({"response_type": "code", "redirect_uri": settings.zhihu_oauth_redirect_uri,
                           "app_id": settings.zhihu_oauth_app_id, "state": state})
        response = RedirectResponse(f"{PROVIDER}/authorize?{query}", status_code=303, headers=HEADERS)
        response.set_cookie(PENDING_COOKIE, key, max_age=PENDING_TTL, **cookie_options)
        return response

    @router.get("/callback")
    async def callback(request: Request) -> Response:
        if not enabled:
            return complete("unavailable")
        prune()
        attempt = pending.pop(request.cookies.get(PENDING_COOKIE, ""), None)
        query = request.query_params
        if "error" in query:
            return complete("cancelled")
        states = query.getlist("state")
        if not attempt or len(states) != 1 or not hmac.compare_digest(attempt[1].encode(), states[0].encode()):
            return complete("state")
        codes = query.getlist("authorization_code") + query.getlist("code")
        if len(codes) != 1 or not codes[0].strip():
            return complete("failed")
        try:
            user, ttl = await fetch_identity(settings, codes[0])
        except (httpx.HTTPError, ValueError):
            return complete("failed")
        sessions.pop(request.cookies.get(SESSION_COOKIE, ""), None)
        key = secrets.token_urlsafe(32)
        sessions[key] = (monotonic() + ttl, user)
        response = complete("ok")
        response.set_cookie(SESSION_COOKIE, key, max_age=ttl, **cookie_options)
        return response

    @router.get("/session")
    async def session(request: Request) -> Response:
        prune()
        key = request.cookies.get(SESSION_COOKIE, "")
        entry = sessions.get(key)
        body = {"enabled": enabled, "origin": origin if enabled else None, "user": entry[1] if entry else None}
        response = JSONResponse(body, headers=HEADERS)
        if key and not entry:
            response.delete_cookie(SESSION_COOKIE, **cookie_options)
        return response

    @router.post("/logout")
    async def logout(request: Request) -> Response:
        if request.headers.get("X-Ocean-Auth") != "logout":
            return Response(status_code=403, headers=HEADERS)
        pending.pop(request.cookies.get(PENDING_COOKIE, ""), None)
        sessions.pop(request.cookies.get(SESSION_COOKIE, ""), None)
        response = Response(status_code=204, headers=HEADERS)
        response.delete_cookie(SESSION_COOKIE, **cookie_options)
        response.delete_cookie(PENDING_COOKIE, **cookie_options)
        return response

    return router
