from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import zhihu_oauth as oauth
from app.config import Settings

ORIGIN = "https://demo.example"
CALLBACK = f"{ORIGIN}/auth/zhihu/callback?application=ocean"
PROFILE = {"uid": 9007199254740993, "fullname": "海客", "phone_no": "private"}


def browser(settings):
    app = FastAPI()
    app.include_router(oauth.create_router(settings))
    return TestClient(app, base_url=ORIGIN, follow_redirects=False)


@pytest.fixture
def flow(monkeypatch):
    calls = []

    def provider(request):
        calls.append(request)
        if request.url.path == "/access_token":
            return httpx.Response(200, json={"code": 20000, "data": {"access_token": "private", "expires_in": 3600}})
        return httpx.Response(200, json=PROFILE)

    class MockClient(httpx.AsyncClient):
        def __init__(self, **options):
            super().__init__(transport=httpx.MockTransport(provider), **options)

    monkeypatch.setattr(oauth.httpx, "AsyncClient", MockClient)
    settings = Settings(zhihu_oauth_app_id="app-id", zhihu_oauth_app_key="app-key", zhihu_oauth_redirect_uri=CALLBACK)
    return browser(settings), calls


def begin_login(client, return_to="/"):
    response = client.get("/auth/zhihu/login", params={"return_to": return_to})
    target = urlsplit(response.headers["location"])
    query = parse_qs(target.query)
    assert response.status_code == 303 and target.netloc == "openapi.zhihu.com" and target.path == "/authorize"
    assert query["redirect_uri"] == [CALLBACK] and query["app_id"] == ["app-id"]
    assert response.headers["cache-control"] == "no-store"
    assert "app-key" not in response.headers["location"]
    assert {"HttpOnly", "Secure", "SameSite=lax"} <= set(response.headers["set-cookie"].split("; "))
    return query["state"][0]


def test_login_logout_and_token_exchange(flow):
    client, calls = flow
    state = begin_login(client)
    callback = client.get(CALLBACK, params={"state": state, "authorization_code": "provider-code"})
    assert callback.headers["location"] == "/?zhihu_login=ok"
    assert "private" not in str(callback.headers)
    assert parse_qs(calls[0].content.decode()) == {
        "app_id": ["app-id"], "app_key": ["app-key"], "grant_type": ["authorization_code"],
        "redirect_uri": [CALLBACK], "code": ["provider-code"],
    }
    assert calls[1].url.path == "/user" and calls[1].headers["authorization"] == "Bearer private"
    assert client.get("/auth/zhihu/session").json() == {
        "enabled": True, "origin": ORIGIN, "user": {"id": "9007199254740993", "name": "海客"},
    }
    assert client.post("/auth/zhihu/logout").status_code == 403
    assert client.post("/auth/zhihu/logout", headers={"X-Ocean-Auth": "logout"}).status_code == 204
    assert client.get("/auth/zhihu/session").json()["user"] is None
    assert client.get(CALLBACK, params={"state": state, "authorization_code": "provider-code"}).headers["location"] == "/?zhihu_login=expired"
    assert len(calls) == 2


@pytest.mark.parametrize(("state", "outcome"), [(None, "missing_state"), ("wrong", "state")])
def test_rejects_missing_or_wrong_state_without_consuming_valid_attempt(flow, state, outcome):
    client, calls = flow
    valid_state = begin_login(client, return_to="/workbench?case=trade")
    params = {"authorization_code": "provider-code"}
    if state is not None:
        params["state"] = state
    assert client.get(CALLBACK, params=params).headers["location"] == f"/workbench?case=trade&zhihu_login={outcome}"
    assert calls == []
    params["state"] = valid_state
    assert client.get(CALLBACK, params=params).headers["location"] == "/workbench?case=trade&zhihu_login=ok"


@pytest.mark.parametrize("target", ["//external.example/workbench", "https://external.example/", "/api/health"])
def test_login_cannot_redirect_away_from_workbench(flow, target):
    client, _ = flow
    state = begin_login(client, return_to=target)
    callback = client.get(CALLBACK, params={"state": state, "authorization_code": "provider-code"})
    assert callback.headers["location"] == "/?zhihu_login=ok"


def test_session_ends_at_token_expiry(flow, monkeypatch):
    client, calls = flow
    monkeypatch.setattr(oauth, "monotonic", lambda: 100)
    state = begin_login(client)
    assert client.get(CALLBACK, params={"state": state, "code": "provider-code"}).headers["location"] == "/?zhihu_login=ok"
    monkeypatch.setattr(oauth, "monotonic", lambda: 3700)
    assert client.get("/auth/zhihu/session").json()["user"] is None
    assert len(calls) == 2


def test_provider_profile_error_does_not_create_session(flow, monkeypatch):
    client, calls = flow

    async def missing_profile(_, url, **options):
        request = httpx.Request("GET", url, headers=options["headers"])
        return httpx.Response(200, request=request, json={"code": 404, "data": "User don't exist"})

    monkeypatch.setattr(oauth.httpx.AsyncClient, "get", missing_profile)
    state = begin_login(client)
    callback = client.get(CALLBACK, params={"state": state, "authorization_code": "provider-code"})
    assert callback.headers["location"] == "/?zhihu_login=failed"
    assert client.get("/auth/zhihu/session").json()["user"] is None
    assert len(calls) == 1


def test_access_secret_does_not_enable_login():
    client = browser(Settings(zhihu_access_secret="access-secret"))
    assert client.get("/auth/zhihu/session").json() == {"enabled": False, "origin": None, "user": None}
    assert client.get("/auth/zhihu/login").headers["location"] == "/?zhihu_login=unavailable"
