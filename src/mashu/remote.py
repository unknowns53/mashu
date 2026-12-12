"""Serve the MCP tools over Streamable HTTP, for agents that cannot start a local process.

A cloud agent reaches Mashu only through HTTPS, so this server answers on one URL and lets in
two kinds of caller:

- an MCP client that signs in with OAuth (claude.ai custom connectors, Claude Code). The one
  person who owns the store approves each sign-in with a password on a page this server shows.
- a client that sends a fixed bearer token in a request header (Claude Code's `.mcp.json`).

Every OAuth artifact (client registration, pending sign-in, code, access and refresh token) is
an HMAC-sealed record rather than a row, so the server survives restarts and scale-to-zero.
The one thing kept in the store is a hash of each code already exchanged, which makes a code
usable once. Changing MASHU_AUTH_SECRET signs every client out.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from mashu import db, server

PUBLIC_URL_ENV_VAR = "MASHU_PUBLIC_URL"
SECRET_ENV_VAR = "MASHU_AUTH_SECRET"
PASSWORD_ENV_VAR = "MASHU_LOGIN_PASSWORD"
STATIC_TOKEN_ENV_VAR = "MASHU_HTTP_TOKEN"

#: The redirect URI the hosted Claude apps (web, desktop, mobile) send.
CLAUDE_CALLBACK = "https://claude.ai/api/mcp/auth_callback"
#: Hosts a native client such as Claude Code redirects to on an ephemeral port.
LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]", "::1"})

SIGN_IN_SECONDS = 600
CODE_SECONDS = 300
ACCESS_SECONDS = 3600
REFRESH_SECONDS = 30 * 24 * 3600
#: Slows a password guesser without holding a worker thread.
FAILED_LOGIN_DELAY = 1.0

MCP_PATH = "/mcp"


class ConfigError(Exception):
    """The environment does not describe a server that can be reached and protected."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Sealer:
    """Sign small records so that only this server can have issued them."""

    def __init__(self, key: bytes, clock: Callable[[], float] = time.time):
        if len(key) < 32:
            raise ConfigError(f"{SECRET_ENV_VAR} must be at least 32 bytes")
        self._key = key
        self._clock = clock

    def _mac(self, kind: str, body: str) -> str:
        return _b64(hmac.new(self._key, f"{kind}.{body}".encode(), hashlib.sha256).digest())

    def seal(self, kind: str, record: dict[str, Any], seconds: int | None = None) -> str:
        if seconds is not None:
            record = {**record, "exp": int(self._clock()) + seconds}
        body = _b64(json.dumps(record, separators=(",", ":"), sort_keys=True).encode())
        return f"{body}.{self._mac(kind, body)}"

    def open(self, kind: str, sealed: str) -> dict[str, Any] | None:
        """The record, or None when it is forged, of another kind, or expired."""
        body, _, mac = sealed.partition(".")
        # Bytes, because compare_digest refuses a str holding anything but ASCII.
        expected = self._mac(kind, body).encode()
        if not body or not mac or not hmac.compare_digest(mac.encode(), expected):
            return None
        try:
            record = json.loads(_unb64(body))
        except ValueError:
            return None
        if not isinstance(record, dict):
            return None
        expires = record.get("exp")
        if expires is not None and expires < self._clock():
            return None
        return record

    def derive(self, label: str, value: str) -> str:
        """A value only this server can compute from `value`, such as a client secret."""
        return self._mac(label, value)


def _spend_code(code: str) -> bool:
    """Record the code as exchanged; False when it already was (RFC 6749 4.1.2)."""
    digest = hashlib.sha256(code.encode()).hexdigest()
    with db.transaction() as cur:
        cur.execute(
            "INSERT INTO oauth_code_used (code_hash) VALUES (%s) "
            "ON CONFLICT DO NOTHING RETURNING code_hash",
            (digest,),
        )
        return cur.fetchone() is not None


def allowed_redirect(uri: str) -> bool:
    """Claude's hosted callback, or a loopback redirect on any port."""
    if uri == CLAUDE_CALLBACK:
        return True
    parsed = urlparse(uri)
    return parsed.scheme == "http" and parsed.hostname in LOOPBACK_HOSTS


class OwnerAuth:
    """An OAuth authorization server with one resource owner, who signs in with a password."""

    def __init__(
        self,
        public_url: str,
        secret: bytes,
        password: str | None,
        static_token: str | None = None,
        clock: Callable[[], float] = time.time,
    ):
        self.public_url = public_url.rstrip("/")
        self.resource = self.public_url + MCP_PATH
        self.password = password
        self.static_token = static_token
        self.sealer = Sealer(secret, clock)

    # Clients. The client id is the sealed registration, so nothing has to be stored.

    async def get_client(self, client_id: str) -> Any:
        from mcp.shared.auth import OAuthClientInformationFull

        record = self.sealer.open("client", client_id)
        if record is None:
            return None
        info = dict(record["info"])
        if info.get("token_endpoint_auth_method") != "none":
            info["client_secret"] = self.sealer.derive("client-secret", client_id)
            info["client_secret_expires_at"] = 0
        return OAuthClientInformationFull.model_validate({**info, "client_id": client_id})

    async def register_client(self, client_info: Any) -> None:
        from mcp.server.auth.provider import RegistrationError

        uris = [str(uri) for uri in client_info.redirect_uris or []]
        refused = [uri for uri in uris if not allowed_redirect(uri)]
        if not uris or refused:
            raise RegistrationError(
                "invalid_redirect_uri",
                "redirect URIs must be Claude's callback or a loopback address: "
                + ", ".join(refused or ["none given"]),
            )
        info = client_info.model_dump(
            mode="json",
            exclude={"client_id", "client_secret", "client_secret_expires_at"},
            exclude_none=True,
        )
        client_id = self.sealer.seal("client", {"info": info})
        # The SDK answers the registration with this same object, so the sealed id and the
        # secret derived from it are what the client receives.
        client_info.client_id = client_id
        if client_info.client_secret is not None:
            client_info.client_secret = self.sealer.derive("client-secret", client_id)

    # Authorization: send the owner to the password page, which issues the code.

    async def authorize(self, client: Any, params: Any) -> str:
        request = self.sealer.seal(
            "sign-in",
            {
                "client_id": client.client_id,
                "client_name": client.client_name,
                "redirect_uri": str(params.redirect_uri),
                "explicit": params.redirect_uri_provided_explicitly,
                "challenge": params.code_challenge,
                "state": params.state,
                "scopes": params.scopes or [],
                "resource": params.resource,
            },
            SIGN_IN_SECONDS,
        )
        return f"{self.public_url}/login?request={request}"

    def issue_code(self, request: dict[str, Any]) -> str:
        return self.sealer.seal("code", request, CODE_SECONDS)

    async def load_authorization_code(self, client: Any, authorization_code: str) -> Any:
        from mcp.server.auth.provider import AuthorizationCode

        record = self.sealer.open("code", authorization_code)
        if record is None or record["client_id"] != client.client_id:
            return None
        return AuthorizationCode(
            code=authorization_code,
            scopes=record["scopes"],
            expires_at=record["exp"],
            client_id=record["client_id"],
            code_challenge=record["challenge"],
            redirect_uri=record["redirect_uri"],
            redirect_uri_provided_explicitly=record["explicit"],
            resource=record["resource"],
            subject="owner",
        )

    def _tokens(self, client_id: str, scopes: list[str], resource: str | None) -> Any:
        from mcp.shared.auth import OAuthToken

        grant = {"client_id": client_id, "scopes": scopes, "resource": resource}
        return OAuthToken(
            access_token=self.sealer.seal("access", grant, ACCESS_SECONDS),
            token_type="Bearer",
            expires_in=ACCESS_SECONDS,
            refresh_token=self.sealer.seal(
                "refresh", {**grant, "nonce": secrets.token_hex(8)}, REFRESH_SECONDS
            ),
            scope=" ".join(scopes) or None,
        )

    async def exchange_authorization_code(self, client: Any, authorization_code: Any) -> Any:
        import anyio
        from mcp.server.auth.provider import TokenError

        if not await anyio.to_thread.run_sync(_spend_code, authorization_code.code):
            raise TokenError("invalid_grant", "authorization code was already used")
        return self._tokens(
            client.client_id, authorization_code.scopes, authorization_code.resource
        )

    async def load_refresh_token(self, client: Any, refresh_token: str) -> Any:
        from mcp.server.auth.provider import RefreshToken

        record = self.sealer.open("refresh", refresh_token)
        if record is None or record["client_id"] != client.client_id:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=record["client_id"],
            scopes=record["scopes"],
            expires_at=record["exp"],
            subject="owner",
        )

    async def exchange_refresh_token(
        self, client: Any, refresh_token: Any, scopes: list[str]
    ) -> Any:
        record = self.sealer.open("refresh", refresh_token.token) or {}
        scopes = scopes or refresh_token.scopes
        return self._tokens(client.client_id, scopes, record.get("resource"))

    async def load_access_token(self, token: str) -> Any:
        from mcp.server.auth.provider import AccessToken

        if self.static_token and hmac.compare_digest(token.encode(), self.static_token.encode()):
            return AccessToken(token=token, client_id="static-token", scopes=[], subject="owner")
        record = self.sealer.open("access", token)
        if record is None:
            return None
        return AccessToken(
            token=token,
            client_id=record["client_id"],
            scopes=record["scopes"],
            expires_at=record["exp"],
            resource=record["resource"],
            subject="owner",
        )

    async def revoke_token(self, token: Any) -> None:
        """Sealed tokens cannot be revoked one by one; rotating the secret revokes them all."""

    def password_matches(self, attempt: str) -> bool:
        if not self.password:
            return False
        return hmac.compare_digest(attempt.encode(), self.password.encode())


_PAGE = """<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mashu sign-in</title>
<style>
body {{ font-family: system-ui, sans-serif; max-width: 26rem; margin: 4rem auto; padding: 0 1rem; }}
input, button {{ font-size: 1rem; padding: .5rem; margin: .25rem 0; width: 100%; }}
input, button {{ box-sizing: border-box; }}
.warn {{ color: #a33; }}
</style></head><body>
<h1>Mashu</h1>
<p><strong>{client}</strong> が Mashu の読み書きを求めています。</p>
<p>承認すると <code>{host}</code> へ戻ります。{loopback}</p>
{error}
<form method="post">
<input type="hidden" name="request" value="{request}">
<input type="password" name="password" placeholder="パスワード" autofocus>
<button name="decision" value="allow">承認する</button>
<button name="decision" value="deny">拒否する</button>
</form></body></html>
"""


def _page(auth: OwnerAuth, request: str, record: dict[str, Any], error: str = "") -> Any:
    from starlette.responses import HTMLResponse

    target = urlparse(record["redirect_uri"])
    loopback = (
        '<br><span class="warn">戻り先はこのコンピュータ上のプログラムです。'
        "自分で始めたサインインでなければ拒否してください。</span>"
        if target.hostname in LOOPBACK_HOSTS
        else ""
    )
    return HTMLResponse(
        _PAGE.format(
            client=html.escape(record.get("client_name") or "MCP client"),
            host=html.escape(target.netloc),
            loopback=loopback,
            error=f'<p class="warn">{html.escape(error)}</p>' if error else "",
            request=html.escape(request),
        ),
        headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"},
    )


def add_routes(mcp_server: Any, auth: OwnerAuth) -> None:
    """The password page that ends an OAuth sign-in, and a health check."""
    import anyio
    from mcp.server.auth.provider import construct_redirect_uri
    from starlette.requests import Request
    from starlette.responses import JSONResponse, PlainTextResponse, RedirectResponse

    # A guesser who sends attempts in parallel would otherwise wait the delay once for all of
    # them; holding the lock through the check and the delay takes them one at a time.
    attempts = anyio.Lock()

    @mcp_server.custom_route("/healthz", methods=["GET"])
    async def healthz(request: Request) -> Any:
        return JSONResponse({"ok": True})

    @mcp_server.custom_route("/login", methods=["GET", "POST"])
    async def login(request: Request) -> Any:
        if request.method == "GET":
            sealed = request.query_params.get("request", "")
        else:
            form = await request.form()
            sealed = str(form.get("request", ""))
        record = auth.sealer.open("sign-in", sealed)
        if record is None:
            return PlainTextResponse(
                "This sign-in has expired. Start it again from the client.", status_code=400
            )
        if request.method == "GET":
            return _page(auth, sealed, record)
        if form.get("decision") != "allow":
            return RedirectResponse(
                construct_redirect_uri(
                    record["redirect_uri"], error="access_denied", state=record["state"]
                ),
                status_code=302,
            )
        async with attempts:
            matched = auth.password_matches(str(form.get("password", "")))
            if not matched:
                await anyio.sleep(FAILED_LOGIN_DELAY)
        if not matched:
            return _page(auth, sealed, record, "パスワードが違います。")
        code = auth.issue_code(record)
        return RedirectResponse(
            construct_redirect_uri(record["redirect_uri"], code=code, state=record["state"]),
            status_code=302,
        )


def auth_from_environment(environ: dict[str, str] | None = None) -> OwnerAuth:
    environ = dict(os.environ if environ is None else environ)
    public_url = environ.get(PUBLIC_URL_ENV_VAR)
    secret = environ.get(SECRET_ENV_VAR)
    password = environ.get(PASSWORD_ENV_VAR) or None
    static_token = environ.get(STATIC_TOKEN_ENV_VAR) or None
    required = ((PUBLIC_URL_ENV_VAR, public_url), (SECRET_ENV_VAR, secret))
    missing = [name for name, value in required if not value]
    if missing:
        raise ConfigError(f"set {', '.join(missing)} to serve over HTTP")
    if not password and not static_token:
        raise ConfigError(
            f"set {PASSWORD_ENV_VAR} for OAuth sign-in, {STATIC_TOKEN_ENV_VAR} for a fixed "
            "bearer token, or both; without either nobody could connect"
        )
    if static_token and len(static_token) < 32:
        raise ConfigError(f"{STATIC_TOKEN_ENV_VAR} must be at least 32 characters")
    parsed = urlparse(public_url)
    if parsed.scheme != "https" and parsed.hostname not in LOOPBACK_HOSTS:
        raise ConfigError(f"{PUBLIC_URL_ENV_VAR} must be an https URL")
    return OwnerAuth(public_url, secret.encode(), password, static_token)


def build_app(auth: OwnerAuth) -> Any:
    """The Starlette app: /mcp behind OAuth or the bearer token, plus the sign-in routes."""
    from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions

    mcp_server = server.build_server(
        http=True,
        auth_server_provider=auth,
        auth=AuthSettings(
            issuer_url=auth.public_url,
            resource_server_url=auth.resource,
            client_registration_options=ClientRegistrationOptions(enabled=True),
        ),
    )
    add_routes(mcp_server, auth)
    # Stateless: every request stands alone, so any instance can answer it after a restart.
    return mcp_server.streamable_http_app(
        streamable_http_path=MCP_PATH, stateless_http=True, json_response=True, host="0.0.0.0"
    )


def main(host: str, port: int) -> None:
    import uvicorn

    uvicorn.run(build_app(auth_from_environment()), host=host, port=port, proxy_headers=True)
