"""The HTTP server as a remote MCP client meets it: sign-in, token, tool call."""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
from urllib.parse import parse_qs, urlparse

import pytest
from starlette.testclient import TestClient

from mashu import remote

PUBLIC = "http://localhost"
PASSWORD = "correct horse battery staple"
STATIC = "s" * 40

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}
ACCEPT = {"Accept": "application/json, text/event-stream"}


@pytest.fixture
def client(dsn: str, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("MASHU_DATABASE_URL", dsn)
    monkeypatch.setattr(remote, "FAILED_LOGIN_DELAY", 0)
    auth = remote.auth_from_environment(
        {
            remote.PUBLIC_URL_ENV_VAR: PUBLIC,
            remote.SECRET_ENV_VAR: "k" * 32,
            remote.PASSWORD_ENV_VAR: PASSWORD,
            remote.STATIC_TOKEN_ENV_VAR: STATIC,
        }
    )
    with TestClient(remote.build_app(auth), base_url=PUBLIC) as http:
        yield http


def _call(http: TestClient, token: str | None, body: dict) -> object:
    headers = dict(ACCEPT)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return http.post("/mcp", json=body, headers=headers)


def _sign_in(
    http: TestClient, password: str, redirect: str, method: str = "client_secret_post"
) -> object:
    registered = http.post(
        "/register",
        json={
            "redirect_uris": [redirect],
            "client_name": "Claude",
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": method,
        },
    )
    assert registered.status_code == 201, registered.text
    client = registered.json()
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    started = http.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": redirect,
            "code_challenge": challenge.decode().rstrip("="),
            "code_challenge_method": "S256",
            "state": "st",
        },
        follow_redirects=False,
    )
    assert started.status_code == 302, started.text
    page = http.get(started.headers["location"])
    request = re.search(r'name="request" value="([^"]+)"', page.text).group(1)
    answered = http.post(
        "/login",
        data={"request": request, "password": password, "decision": "allow"},
        follow_redirects=False,
    )
    return client, verifier, answered


@pytest.mark.parametrize("method", ["client_secret_post", "none"])
def test_oauth_sign_in_reaches_the_tools(client: TestClient, method: str) -> None:
    assert _call(client, None, INITIALIZE).status_code == 401
    assert "resource_metadata" in _call(client, None, INITIALIZE).headers["www-authenticate"]

    redirect = "http://127.0.0.1:3118/callback"
    registered, verifier, answered = _sign_in(client, PASSWORD, redirect, method)
    secret = {"client_secret": registered["client_secret"]} if method != "none" else {}
    assert answered.status_code == 302
    back = urlparse(answered.headers["location"])
    query = parse_qs(back.query)
    assert f"{back.scheme}://{back.netloc}{back.path}" == redirect
    assert query["state"] == ["st"]

    token = client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": query["code"][0],
            "redirect_uri": redirect,
            "client_id": registered["client_id"],
            "code_verifier": verifier,
            **secret,
        },
    )
    assert token.status_code == 200, token.text
    tokens = token.json()
    assert _call(client, tokens["access_token"], INITIALIZE).status_code == 200

    refreshed = client.post(
        "/token",
        data={
            "grant_type": "refresh_token",
            "refresh_token": tokens["refresh_token"],
            "client_id": registered["client_id"],
            **secret,
        },
    )
    assert refreshed.status_code == 200, refreshed.text
    assert _call(client, refreshed.json()["access_token"], INITIALIZE).status_code == 200


def test_wrong_password_issues_no_code(client: TestClient) -> None:
    _, _, answered = _sign_in(client, "guess", "https://claude.ai/api/mcp/auth_callback")
    assert answered.status_code == 200
    assert "location" not in answered.headers


def test_registration_refuses_foreign_redirects(client: TestClient) -> None:
    refused = client.post(
        "/register",
        json={"redirect_uris": ["https://evil.example/callback"], "client_name": "x"},
    )
    assert refused.status_code == 400


def test_static_token_reaches_the_tools(client: TestClient) -> None:
    assert _call(client, STATIC, INITIALIZE).status_code == 200
    assert _call(client, STATIC[:-1] + "x", INITIALIZE).status_code == 401
    listed = _call(client, STATIC, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {tool["name"] for tool in listed.json()["result"]["tools"]}
    assert "session_bootstrap" in names
    called = _call(
        client,
        STATIC,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "session_bootstrap", "arguments": {}},
        },
    )
    assert called.json()["result"]["structuredContent"]["ok"] is True


def test_forged_and_expired_records_are_refused() -> None:
    now = [1000.0]
    sealer = remote.Sealer(b"k" * 32, clock=lambda: now[0])
    sealed = sealer.seal("access", {"client_id": "c"}, 60)
    assert sealer.open("access", sealed)["client_id"] == "c"
    assert sealer.open("refresh", sealed) is None
    body, _, mac = sealed.partition(".")
    assert sealer.open("access", f"{body}x.{mac}") is None
    now[0] += 61
    assert sealer.open("access", sealed) is None
